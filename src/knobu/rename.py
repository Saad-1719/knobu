"""Plan local file renames without changes, then apply the exact reviewed plan."""

import ctypes
import os
import re
import stat
import uuid
from collections import Counter
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Rules:
    find: str = ""
    replace: str = ""
    regex: bool = False
    match_case: bool = False
    case: str = "keep"
    number: bool = False
    start: int = 1
    digits: int = 3
    include_extension: bool = False

    def names(self, paths):
        pattern = None
        if self.find:
            pattern = re.compile(self.find if self.regex else re.escape(self.find),
                                 0 if self.match_case else re.IGNORECASE)
        for index, path in enumerate(paths, self.start):
            suffix = "" if self.include_extension else path.suffix
            name = path.name.removesuffix(suffix)
            if pattern:
                replacement = self.replace if self.regex else lambda _: self.replace
                name = pattern.sub(replacement, name)
            if self.case != "keep":
                name = {"upper": str.upper, "lower": str.lower, "title": str.title}[self.case](name)
            if self.number:
                name += f"_{index:0{self.digits}d}"
            yield name + suffix if name else ""


@dataclass(frozen=True)
class Change:
    source: Path
    target: Path
    identity: tuple
    error: str = ""


def _identity(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"Choose a regular file instead of {path.name}")
    return info.st_dev, info.st_ino, info.st_ctime_ns


def preview(paths: list[Path], rules: Rules) -> list[Change]:
    """Keep unchanged rows visible and mark every conflicting destination."""
    if len(set(paths)) != len(paths):
        raise ValueError("The same file was selected twice")
    names = list(rules.names(paths))
    sources = set(paths)
    targets = [p.parent / name if name not in ("", ".", "..") and "/" not in name
               and "\0" not in name else None for p, name in zip(paths, names)]
    counts = Counter(targets)
    rows = []
    for path, target in zip(paths, targets):
        error = ""
        identity = ()
        try:
            identity = _identity(path)
            if target is None:
                error = "Invalid file name"
            elif counts[target] > 1:
                error = "Duplicate name"
            elif target not in sources and os.path.lexists(target):
                error = "Already exists"
            elif len(os.fsencode(target.name)) > os.pathconf(path.parent, "PC_NAME_MAX"):
                error = "Name too long"
        except (OSError, ValueError) as exc:
            error = str(exc)
        rows.append(Change(path, target or path, identity, error))
    return rows


# Linux renameat2 with RENAME_NOREPLACE protects against a destination appearing
# between preview and execution, including during rollback and undo.
_rename = ctypes.CDLL(None, use_errno=True).renameat2
_rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
_rename.restype = ctypes.c_int


def _move(source, target, identity):
    if _identity(source)[:2] != identity[:2]:
        raise ValueError(f"{source} was replaced")
    if _rename(-100, os.fsencode(source), -100, os.fsencode(target), 1):
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err), str(target))


def apply(rows: list[Change]) -> list[Change]:
    """Stage within each directory to allow swaps. Return the inverse plan for undo."""
    if any(row.error for row in rows):
        raise ValueError("Resolve the conflicts before renaming")
    changes = [r for r in rows if r.source != r.target]
    sources = {r.source for r in changes}
    for row in changes:
        if row.source.parent != row.target.parent or row.target.name in ("", ".", ".."):
            raise ValueError("Files must stay in the same folder")
        if _identity(row.source) != row.identity:
            raise ValueError(f"{row.source} changed since preview")
        if row.target not in sources and os.path.lexists(row.target):
            raise ValueError(f"{row.target} already exists")

    journal = []
    staged = []
    try:
        for row in changes:
            temp = row.source.with_name(f".knobu-{uuid.uuid4().hex}")
            _move(row.source, temp, row.identity)
            journal.append((temp, row.source, row.identity))
            staged.append((temp, row))
        for temp, row in staged:
            _move(temp, row.target, row.identity)
            journal.append((row.target, temp, row.identity))
        inverse = []
        for row in changes:
            identity = _identity(row.target)
            if identity[:2] != row.identity[:2]:
                raise ValueError(f"{row.target} was replaced during rename")
            inverse.append(Change(row.target, row.source, identity))
        return inverse
    except (OSError, ValueError) as exc:
        failures = []
        for current, original, identity in reversed(journal):
            try:
                _move(current, original, identity)
            except (OSError, ValueError) as rollback:
                failures.append(f"{current} → {original} ({rollback})")
        if failures:
            raise ValueError("Couldn’t restore all files. Check these paths:\n" +
                             "\n".join(failures)) from exc
        raise
