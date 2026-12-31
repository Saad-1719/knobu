"""Update status and controls. Network requests never block GTK."""

import threading
from http.client import HTTPException

from gi.repository import Adw, GLib, Gtk

from knobu import __version__, updates
from knobu.ui.widgets import switch_row


def dashboard_banner(parent: Gtk.Widget) -> Adw.Banner:
    banner = Adw.Banner(button_label="View release", use_markup=False)
    timer = 0
    tag = None

    def refresh():
        nonlocal tag
        tag = updates.available()
        if tag:
            banner.set_title(f"Knobu {tag} is available")
        banner.set_revealed(bool(tag))
        return GLib.SOURCE_CONTINUE

    def start(_widget):
        nonlocal timer
        refresh()
        timer = GLib.timeout_add_seconds(10, refresh)

    def stop(_widget):
        nonlocal timer
        if timer:
            GLib.source_remove(timer)
            timer = 0

    def open_release(_banner):
        if tag:
            Gtk.UriLauncher.new(updates.release_url(tag)).launch(parent.get_root(), None, None)

    parent.connect("map", start)
    parent.connect("unmap", stop)
    banner.connect("button-clicked", open_release)
    return banner


def preferences(store) -> Adw.PreferencesGroup:
    group = Adw.PreferencesGroup(title="Updates")
    group.add(switch_row(store, "updates", "automatic", "Check for updates automatically",
                         "The background service checks GitHub daily and notifies you of new releases."))
    status = Adw.ActionRow(title=f"Installed version {__version__}", use_markup=False)
    button = Gtk.Button(label="Check for updates", valign=Gtk.Align.CENTER, css_classes=["pill"])
    status.add_suffix(button)
    status.set_activatable_widget(button)
    group.add(status)
    link = Adw.ActionRow(title="Release notes and download", activatable=True)
    link.add_suffix(Gtk.Image(icon_name="adw-external-link-symbolic"))
    group.add(link)
    tag = updates.available()

    def show_result(result):
        nonlocal tag
        tag = result
        link.set_visible(bool(tag))
        if tag:
            status.set_subtitle(f"Knobu {tag} is available")
        button.set_sensitive(True)
        return GLib.SOURCE_REMOVE

    def finished(result):
        if result is None:
            status.set_subtitle("Couldn’t check GitHub. Try again later.")
            button.set_sensitive(True)
        elif updates.newer(result):
            show_result(result)
        else:
            show_result(None)
            status.set_subtitle("Knobu is up to date")
        return GLib.SOURCE_REMOVE

    def worker():
        try:
            result = updates.check()
        except (OSError, ValueError, HTTPException):
            result = None
        GLib.idle_add(finished, result)

    def check(_button):
        button.set_sensitive(False)
        status.set_subtitle("Checking GitHub…")
        threading.Thread(target=worker, daemon=True).start()

    def open_release(_row):
        if tag:
            Gtk.UriLauncher.new(updates.release_url(tag)).launch(group.get_root(), None, None)

    show_result(tag)
    link.connect("activated", open_release)
    button.connect("clicked", check)
    return group
