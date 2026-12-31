import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from knobu import rename
from knobu.rename import Change, Rules, apply, preview


class RenameTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.a = self.root / "IMG One.JPG"
        self.b = self.root / "IMG Two.JPG"
        self.a.write_text("first")
        self.b.write_text("second")

    def test_preview_and_undo(self):
        rows = preview([self.b, self.a], Rules("img ", "Trip ", case="lower", number=True,
                                              start=8, digits=2))
        self.assertEqual([r.target.name for r in rows], ["trip two_08.JPG", "trip one_09.JPG"])
        self.assertEqual(set(self.root.iterdir()), {self.a, self.b})
        undo = apply(rows)
        self.assertEqual(rows[0].target.read_text(), "second")
        apply(undo)
        self.assertEqual(self.a.read_text(), "first")
        self.assertEqual(self.b.read_text(), "second")
        self.assertEqual(set(self.root.iterdir()), {self.a, self.b})

    def test_regex_and_extension(self):
        rows = preview([self.a], Rules(r"IMG (.*)", r"\1 photo", regex=True))
        self.assertEqual(rows[0].target.name, "One photo.JPG")
        rows = preview([self.a], Rules(case="lower", include_extension=True))
        self.assertEqual(rows[0].target.name, "img one.jpg")
        self.assertEqual(preview([self.a], Rules("img", "X", match_case=True))[0].target, self.a)
        self.assertEqual(preview([self.a], Rules("IMG", r"\1"))[0].target.name, r"\1 One.JPG")

    def test_conflicting_or_invalid_targets(self):
        for name in ("", ".", "..", "../escape", "a/b", "A" * 256, "bad\0name"):
            with self.subTest(name=name):
                rows = preview([self.a], Rules(self.a.name, name, include_extension=True))
                self.assertTrue(rows[0].error)
                with self.assertRaises(ValueError):
                    apply(rows)
        rows = preview([self.a, self.b], Rules("^IMG .*", "same", regex=True))
        self.assertTrue(all(r.error for r in rows))
        self.assertTrue(preview([self.a], Rules("One", "Two"))[0].error)
        self.assertTrue(all(r.error for r in preview([self.a, self.b], Rules("One", "Two"))))

    def test_files_only_and_broken_symlinks(self):
        link = self.root / "IMG Other.JPG"
        link.symlink_to("missing")
        self.assertTrue(preview([self.root], Rules())[0].error)
        self.assertTrue(preview([link], Rules())[0].error)
        self.assertTrue(preview([self.a], Rules("One", "Other"))[0].error)

    def test_swaps_and_undo(self):
        a, b = preview([self.a, self.b], Rules())
        undo = apply([Change(self.a, self.b, a.identity), Change(self.b, self.a, b.identity)])
        self.assertEqual(self.a.read_text(), "second")
        self.assertEqual(self.b.read_text(), "first")
        apply(undo)
        self.assertEqual(self.a.read_text(), "first")

    def test_changed_source(self):
        rows = preview([self.a, self.b], Rules(case="upper"))
        self.b.write_text("modified")
        with self.assertRaises(ValueError):
            apply(rows)
        self.assertTrue(self.a.exists())
        self.assertEqual(self.b.read_text(), "modified")

    def test_undo_protects_new_file(self):
        undo = apply(preview([self.a], Rules(case="upper")))
        self.a.write_text("other")
        with self.assertRaises(ValueError):
            apply(undo)
        self.assertEqual(self.a.read_text(), "other")
        self.assertEqual(undo[0].source.read_text(), "first")

    def test_destination_created_during_batch_rolls_back(self):
        rows = preview([self.a, self.b], Rules(case="lower"))
        move = rename._move

        def race(src, dst, identity):
            if dst == rows[1].target:
                dst.write_text("someone else")
            move(src, dst, identity)

        with patch.object(rename, "_move", race), self.assertRaises(FileExistsError):
            apply(rows)
        self.assertEqual(rows[1].target.read_text(), "someone else")
        self.assertEqual(self.a.read_text(), "first")
        self.assertEqual(self.b.read_text(), "second")
        self.assertEqual(set(self.root.iterdir()), {self.a, self.b, rows[1].target})
