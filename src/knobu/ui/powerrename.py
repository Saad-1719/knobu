"""Interactive batch rename tool. Only the Rename and Undo buttons change files."""

import re
import threading
from pathlib import Path

from gi.repository import Adw, Gdk, GLib, Gtk

from knobu import rename
from knobu.ui.tools import ToolApp


def show_guide(parent):
    guide = Adw.AlertDialog(
        heading="How to use Power Rename",
        body=("1. Add files\n"
              "The shortcut opens an empty window. Drag files from your file manager "
              "or click Add files. Your current selection isn’t imported automatically.\n\n"
              "2. Choose a change\n"
              "To turn Draft_101.txt into Trip_101.txt, enter Draft in Find and Trip in "
              "Replace with. Leave Include extension off to keep .txt.\n\n"
              "3. Check the preview\n"
              "The original name is on the left and the new name is on the right. "
              "Add numbers applies to every file in the order shown. Resolve any "
              "conflicts or remove a row with ×.\n\n"
              "4. Rename and undo\n"
              "Click Rename to apply the changes. Undo restores the last batch while "
              "this window stays open, provided the files haven’t changed."))
    guide.add_response("close", "Got it")
    guide.set_default_response("close")
    guide.present(parent)


class RenameWindow(Adw.ApplicationWindow):
    def __init__(self, app, paths):
        super().__init__(application=app, title="Power Rename", default_width=820, default_height=620)
        self.files = []
        self.plan = []
        self.history = []
        self.busy = False
        self.connect("close-request", lambda *_: self.busy)
        header = Adw.HeaderBar()
        add = Gtk.Button(label="Add files")
        add.connect("clicked", self.choose)
        header.pack_start(add)
        self.clear = Gtk.Button(label="Clear")
        self.clear.connect("clicked", lambda _: self.set_files([]))
        header.pack_start(self.clear)
        self.undo = Gtk.Button(label="Undo", sensitive=False, tooltip_text="Undo the last batch")
        self.undo.connect("clicked", lambda _: self.run_batch(True))
        header.pack_end(self.undo)
        help_button = Gtk.Button(label="How to use")
        help_button.connect("clicked", lambda _: show_guide(self))
        header.pack_end(help_button)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, margin_top=18,
                       margin_bottom=18, margin_start=20, margin_end=20)
        self.view = Adw.ToolbarView(content=body)
        self.view.add_top_bar(header)
        self.overlay = Adw.ToastOverlay(child=self.view)
        self.set_content(self.overlay)
        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", self.drop)
        self.view.add_controller(drop)

        fields = Gtk.Box(spacing=10, homogeneous=True)
        self.find = Gtk.Entry(placeholder_text="Find", tooltip_text="Text or regular expression")
        self.replace = Gtk.Entry(placeholder_text="Replace with", tooltip_text="Leave empty to remove matches")
        for entry in (self.find, self.replace):
            fields.append(entry)
            entry.connect("changed", self.refresh)
        body.append(fields)

        options = Gtk.Box(spacing=14)
        self.regex = Gtk.CheckButton(label="Regular expression",
                                     tooltip_text=r"Use Python patterns and capture groups such as \1")
        self.match = Gtk.CheckButton(label="Match case")
        self.extension = Gtk.CheckButton(label="Include extension")
        for toggle in (self.regex, self.match, self.extension):
            options.append(toggle)
            toggle.connect("toggled", self.refresh)
        body.append(options)

        transforms = Gtk.Box(spacing=10)
        self.case = Gtk.DropDown.new_from_strings(["Keep case", "lowercase", "UPPERCASE", "Title Case"])
        self.case.connect("notify::selected", self.refresh)
        self.number = Gtk.CheckButton(label="Add numbers")
        self.number.connect("toggled", self.refresh)
        self.start = Gtk.SpinButton.new_with_range(0, 999999, 1)
        self.start.set_value(1)
        self.digits = Gtk.SpinButton.new_with_range(1, 9, 1)
        self.digits.set_value(3)
        for spin in (self.start, self.digits):
            spin.connect("value-changed", self.refresh)
        for widget in (self.case, self.number, Gtk.Label(label="Start"), self.start,
                       Gtk.Label(label="Digits"), self.digits):
            transforms.append(widget)
        body.append(transforms)

        body.append(Gtk.Label(label="Preview", xalign=0, css_classes=["heading"]))
        self.rows = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        self.rows.set_placeholder(Adw.StatusPage(title="Add files to preview changes",
                                  icon_name="document-edit-symbolic",
                                  description="Drop files here or choose Add files."))
        body.append(Gtk.ScrolledWindow(child=self.rows, vexpand=True, min_content_height=160,
                                       hscrollbar_policy=Gtk.PolicyType.NEVER))
        footer = Gtk.Box(spacing=12)
        self.status = Gtk.Label(xalign=0, wrap=True, hexpand=True)
        footer.append(self.status)
        self.submit = Gtk.Button(label="Rename", css_classes=["suggested-action", "pill"],
                                 valign=Gtk.Align.CENTER)
        self.submit.connect("clicked", lambda _: self.run_batch(False))
        footer.append(self.submit)
        body.append(footer)
        self.set_files(paths)

    def choose(self, _button):
        def selected(dialog, result):
            try:
                self.add_files(dialog.open_multiple_finish(result))
            except GLib.Error as err:
                if not err.matches(Gtk.dialog_error_quark(), Gtk.DialogError.DISMISSED):
                    self.toast(err.message)

        Gtk.FileDialog(title="Choose files").open_multiple(self, None, selected)

    def drop(self, _target, value, _x, _y):
        self.add_files(value.get_files())
        return True

    def add_files(self, files):
        paths = [f.get_path() for f in files]
        if None in paths:
            self.toast("Only local files can be renamed.")
        self.set_files(self.files + [p for p in paths if p])

    def set_files(self, paths):
        self.files = list(dict.fromkeys(Path(p).absolute() for p in paths))
        self.refresh()

    def refresh(self, *_args):
        self.submit.set_sensitive(False)
        self.clear.set_sensitive(bool(self.files))
        self.plan = []
        self.rows.remove_all()
        numbering = self.number.get_active()
        self.start.set_sensitive(numbering)
        self.digits.set_sensitive(numbering)
        rules = rename.Rules(find=self.find.get_text(), replace=self.replace.get_text(),
                             regex=self.regex.get_active(), match_case=self.match.get_active(),
                             case=("keep", "lower", "upper", "title")[self.case.get_selected()],
                             number=numbering, start=self.start.get_value_as_int(),
                             digits=self.digits.get_value_as_int(),
                             include_extension=self.extension.get_active())
        try:
            self.plan = rename.preview(self.files, rules)
        except (ValueError, re.error, IndexError, OverflowError) as err:
            self.status.set_text(str(err))
            return
        errors = count = 0
        for row in self.plan:
            errors += bool(row.error)
            count += row.source != row.target
            box = Gtk.Box(spacing=12, margin_top=8, margin_bottom=8, margin_start=12, margin_end=8)
            for index, path in enumerate((row.source, row.target)):
                if index:
                    box.append(Gtk.Image(icon_name="go-next-symbolic"))
                name = path.name.encode(errors="backslashreplace").decode()
                label = Gtk.Label(label=name, xalign=0, ellipsize=2, hexpand=True,
                                  width_chars=12, max_width_chars=24, tooltip_text=str(path).encode(errors="backslashreplace").decode())
                if index and row.source != row.target:
                    label.add_css_class("heading")
                box.append(label)
            if row.error:
                box.append(Gtk.Label(label=row.error, css_classes=["error"], ellipsize=3,
                                     max_width_chars=20, tooltip_text=row.error))
            remove = Gtk.Button(icon_name="window-close-symbolic", css_classes=["flat"],
                                tooltip_text="Remove from preview")
            remove.connect("clicked", lambda _, p=row.source: self.remove_file(p))
            box.append(remove)
            self.rows.append(box)
        if errors:
            message = "Resolve the highlighted conflicts before renaming."
        elif not self.files:
            message = "Files stay in their original folders."
        elif len(self.files) == 1:
            message = "1 file will change" if count else "No changes"
        else:
            message = f"{count} of {len(self.files)} files will change"
        self.status.set_text(message)
        self.submit.set_sensitive(bool(count and not errors))

    def remove_file(self, path):
        self.files.remove(path)
        self.refresh()

    def toast(self, message):
        self.overlay.add_toast(Adw.Toast(title=GLib.markup_escape_text(message)))

    def run_batch(self, undo):
        if self.busy:
            return
        plan = self.history if undo else self.plan
        self.busy = True
        self.view.set_sensitive(False)
        self.status.set_text("Restoring files…" if undo else "Renaming files…")

        def work():
            try:
                inverse = rename.apply(plan)
            except (OSError, ValueError) as exc:
                GLib.idle_add(finished, None, str(exc))
            else:
                GLib.idle_add(finished, inverse, None)

        def finished(inverse, error):
            self.busy = False
            self.view.set_sensitive(True)
            if error:
                self.refresh()
                dialog = Adw.MessageDialog(transient_for=self, heading="Couldn’t complete rename",
                                           body=error)
                dialog.add_response("close", "Close")
                dialog.present()
                return
            self.history = [] if undo else inverse
            self.undo.set_sensitive(bool(self.history))
            moved = {r.source: r.target for r in plan}
            self.files = [moved.get(p, p) for p in self.files]
            if not undo:
                self.find.set_text("")
                self.replace.set_text("")
                self.case.set_selected(0)
                self.number.set_active(False)
            self.refresh()
            self.toast("Restored original names" if undo else f"Renamed {len(inverse)} files")

        threading.Thread(target=work, daemon=False).start()


class PowerRenameApp(ToolApp):
    suffix = "PowerRename"

    def __init__(self, paths):
        super().__init__()
        self.paths = paths

    def do_activate(self):
        RenameWindow(self, self.paths).present()


def main(paths) -> int:
    return PowerRenameApp(paths).run([])
