# Copyright (C) 2020 pdfarranger contributors
#
# pdfarranger is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License along
# with this program; if not, write to the Free Software Foundation, Inc.,
# 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.

import platform
import configparser
import os
import sys
import gettext
import packaging.version as version
import pikepdf
from gi.repository import Gdk, Gtk, GObject, Gio, GLib

from .exporter import PrintSettingsWidget
from .core import dialog_run, margins, box_pack_start

_ = gettext.gettext

# See https://gitlab.gnome.org/GNOME/gtk/-/blob/3.24.23/gdk/keynames.txt for list of keys
_DEFAULT_ACCELS = [
    ('delete', 'Delete'),
    ('page-size', 's'),
    ('crop', 'c'),
    ('hide', 'h'),
    ('rotate(90)', '<Primary>Right'),
    ('rotate(-90)', '<Primary>Left'),
    ('save', '<Primary>s'),
    ('save-as', '<Primary><Shift>s'),
    ('export-selection(2)', '<Primary>e'),
    ('export-all', '<Primary><Shift>e'),
    ('print', '<Primary>p'),
    ('close', '<Primary>w'),
    ('quit', '<Primary>q'),
    ('new', '<Primary>n'),
    ('open', '<Primary>o'),
    ('import', '<Primary>i'),
    ('zoom-in', 'plus KP_Add <Primary>plus <Primary>KP_Add'),
    ('zoom-out', 'minus KP_Subtract <Primary>minus <Primary>KP_Subtract'),
    ('zoom-fit(0)', 'f'),
    ('zoom-fit(1)', 'm'),
    ('fullscreen', 'F11'),
    ('undo', '<Primary>z'),
    ('redo', '<Primary>y'),
    ('cut', '<Primary>x'),
    ('copy', '<Primary>c'),
    ('paste(0)', '<Primary>v'),
    ('paste(1)', '<Primary><Shift>v'),
    ('paste(4)', '<Primary><Shift>o'),
    ('paste(5)', '<Primary><Shift>u'),
    ('select(0)', '<Primary>a'),
    ('select(1)', '<Primary><Shift>a'),
    ('main-menu', 'F10'),
    ('metadata', '<Alt>Return'),
    ('context-menu', '<Shift>F10 Menu'),
    ('find', '<Primary>f'),
    ('find_prev', '<Shift>F3'),
    ('find_next', 'F3'),
]


LANGUAGE_NAMES = {
    'ar': 'العربية',
    'ca': 'Català',
    'ca@valencia': 'Català (València)',
    'cs': 'Čeština',
    'da': 'Dansk',
    'de': 'Deutsch',
    'el': 'Ελληνικά',
    'en': 'English',
    'es': 'Español',
    'eu': 'Euskara',
    'fi': 'Suomi',
    'fr': 'Français',
    'he': 'עברית',
    'hr': 'Hrvatski',
    'hu': 'Magyar',
    'id': 'Bahasa Indonesia',
    'is': 'Íslenska',
    'it': 'Italiano',
    'ja': '日本語',
    'ka': 'ქართული',
    'ko': '한국어',
    'nl': 'Nederlands',
    'oc': 'Occitan',
    'pl_PL': 'Polski',
    'pt_BR': 'Português (Brasil)',
    'pt_PT': 'Português (Portugal)',
    'ru': 'Русский',
    'sl': 'Slovenščina',
    'sv': 'Svenska',
    'tr': 'Türkçe',
    'uk': 'Українська',
    'vi': 'Tiếng Việt',
    'zh_CN': '简体中文',
    'zh_TW': '繁體中文',
}


class PaperSize(GObject.Object):
    """One row of the paper size table"""
    __gtype_name__ = "PdfArrangerPaperSize"

    name = GObject.Property(type=str, default="")
    width = GObject.Property(type=float, default=0.0)
    height = GObject.Property(type=float, default=0.0)

    def __init__(self, name="", width=0.0, height=0.0):
        super().__init__()
        self.name = name
        self.width = width
        self.height = height


def parse_paper_size_line(line):
    """
    Parse one line "name, width, height" into a (name, width, height) tuple.
    Separators: tab, ';', ',' or whitespace (then the last two tokens are the numbers).
    Return None for empty/comment lines, raise ValueError for invalid lines.
    """
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    for sep in ("\t", ";", ","):
        if sep in line:
            parts = [p.strip() for p in line.split(sep)]
            break
    else:
        tokens = line.split()
        parts = [" ".join(tokens[:-2])] + tokens[-2:] if len(tokens) >= 3 else tokens
    if len(parts) < 3 or not parts[0]:
        raise ValueError(line)
    return parts[0], float(parts[1]), float(parts[2])


def parse_paper_size_text(text):
    """Parse many lines. Return (list of tuples, number of invalid lines)."""
    rows, invalid = [], 0
    for i, line in enumerate(text.splitlines()):
        try:
            row = parse_paper_size_line(line)
        except ValueError:
            # silently skip a header line such as "name,width,height"
            if not (i == 0 and "name" in line.lower()):
                invalid += 1
            continue
        if row is not None:
            rows.append(row)
    return rows, invalid


class PaperSizesWidget(Gtk.Box):
    """Editable table of paper sizes (name, width, height)"""

    def __init__(self, sizes):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, **margins(3))
        self.store = Gio.ListStore(item_type=PaperSize)
        for name, width, height in sizes:
            self.store.append(PaperSize(name, width, height))
        self.selection = Gtk.MultiSelection(model=self.store)

        view = Gtk.ColumnView(model=self.selection)
        view.set_show_row_separators(True)
        view.set_show_column_separators(True)
        col_name = Gtk.ColumnViewColumn(title=_("Name"), factory=self._factory("name", False))
        col_name.set_expand(True)
        view.append_column(col_name)
        col_width = Gtk.ColumnViewColumn(title=_("Width"), factory=self._factory("width", True))
        col_width.set_fixed_width(140)
        col_width.set_expand(True)
        view.append_column(col_width)
        col_height = Gtk.ColumnViewColumn(title=_("Height"), factory=self._factory("height", True))
        col_height.set_fixed_width(140)
        col_height.set_expand(True)
        view.append_column(col_height)

        scrolled = Gtk.ScrolledWindow(min_content_height=150, vexpand=True)
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_child(view)
        self.append(scrolled)

        buttons = Gtk.Box(spacing=6)
        for label, tooltip, handler in [
            (_("Add"), None, self._on_add),
            (_("Remove"), _("Remove the selected rows"), self._on_remove),
            (_("Paste lines"),
             _("Add rows from the clipboard, one per line: name, width, height"),
             self._on_paste),
            (_("Import…"),
             _("Add rows from a text/CSV file, one per line: name, width, height"),
             self._on_import),
        ]:
            button = Gtk.Button(label=label)
            if tooltip:
                button.set_tooltip_text(tooltip)
            button.connect("clicked", handler)
            buttons.append(button)
        self.append(buttons)

        self.status = Gtk.Label(xalign=0)
        self.status.add_css_class("dim-label")
        self.append(self.status)

    @staticmethod
    def _factory(prop, numeric):
        factory = Gtk.SignalListItemFactory()

        def setup(_factory, item):
            if numeric:
                adj = Gtk.Adjustment(lower=0, upper=100000, step_increment=1,
                                     page_increment=10)
                widget = Gtk.SpinButton(adjustment=adj, digits=1, numeric=True)
                widget.set_width_chars(5)
            else:
                widget = Gtk.Entry(hexpand=True)
            item.set_child(widget)

        def bind(_factory, item):
            widget = item.get_child()
            widget.binding = item.get_item().bind_property(
                prop, widget, "value" if numeric else "text",
                GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE)

        def unbind(_factory, item):
            widget = item.get_child()
            if getattr(widget, "binding", None) is not None:
                widget.binding.unbind()
                widget.binding = None

        factory.connect("setup", setup)
        factory.connect("bind", bind)
        factory.connect("unbind", unbind)
        return factory

    def add_text(self, text):
        rows, invalid = parse_paper_size_text(text)
        self.store.splice(self.store.get_n_items(), 0,
                          [PaperSize(*row) for row in rows])
        msg = _("Added {} rows").format(len(rows))
        if invalid:
            msg += ", " + _("skipped {} invalid lines").format(invalid)
        self.status.set_text(msg)

    def _on_add(self, _button):
        self.store.append(PaperSize(_("New size"), 210, 297))

    def _on_remove(self, _button):
        for i in reversed(range(self.store.get_n_items())):
            if self.selection.is_selected(i):
                self.store.remove(i)

    def _on_paste(self, _button):
        def done(clipboard, result):
            try:
                text = clipboard.read_text_finish(result)
            except GLib.Error:
                text = None
            if text:
                self.add_text(text)
            else:
                self.status.set_text(_("The clipboard contains no text"))

        self.get_clipboard().read_text_async(None, done)

    def _on_import(self, _button):
        filters = Gio.ListStore(item_type=Gtk.FileFilter)
        f = Gtk.FileFilter(name=_("Text/CSV files"))
        for pattern in ("*.csv", "*.txt", "*.tsv"):
            f.add_pattern(pattern)
        filters.append(f)
        f = Gtk.FileFilter(name=_("All files"))
        f.add_pattern("*")
        filters.append(f)
        dialog = Gtk.FileDialog(title=_("Import paper sizes"), filters=filters, modal=True)

        def done(dialog, result):
            try:
                gfile = dialog.open_finish(result)
            except GLib.Error:
                return  # cancelled
            ok, data, _etag = gfile.load_contents(None)
            if ok:
                self.add_text(data.decode("utf-8", errors="replace"))

        dialog.open(self.get_root(), None, done)

    def get_sizes(self):
        """Return the table as a list of (name, width, height), empty names dropped."""
        return [(s.name.strip(), s.width, s.height) for s in self.store if s.name.strip()]


class Config(object):
    """Wrap a ConfigParser object for PDFArranger"""

    @staticmethod
    def __get_action_list(m, r):
        for i in range(m.get_n_items()):
            it = m.iterate_item_attributes(i)
            target, action = None, None
            while it.next():
                if it.get_name() == 'target':
                    target = it.get_value()
                elif it.get_name() == 'action':
                    action = it.get_value()
            if action is not None:
                action = action.get_string()[4:]
                if target is not None:
                    action += "({})".format(target)
                r.append(action)
            it = m.iterate_item_links(i)
            while it.next():
                Config.__get_action_list(it.get_value(), r)
        return r

    @staticmethod
    def _config_file(domain):
        """Return the location of the configuration file"""
        if os.name == 'nt' and getattr(sys, 'frozen', False):
            p = os.path.dirname(sys.executable)
            config_ini = os.path.join(p, 'config.ini')
            if os.path.isfile(config_ini):
                return config_ini
        home = os.path.expanduser("~")
        if platform.system() == 'Darwin':
            p = os.path.join(home, 'Library', 'Preferences')
        elif 'APPDATA' in os.environ:
            p = os.getenv('APPDATA')
        elif 'XDG_CONFIG_HOME' in os.environ:
            p = os.getenv('XDG_CONFIG_HOME')
        else:
            p = os.path.join(home, '.config')
        p = os.path.join(p, domain)
        os.makedirs(p, exist_ok=True)
        return os.path.join(p, 'config.ini')

    def __init__(self, domain):
        self.domain = domain
        self.data = configparser.ConfigParser()
        self.data.add_section('window')
        self.data.read(Config._config_file(domain))
        if 'preferences' not in self.data:
            self.data.add_section('preferences')
        preferences = self.data['preferences']
        if 'save-window-geometry' not in preferences:
            preferences['save-window-geometry'] = 'true'
        if 'print-settings' not in self.data:
            self.data.add_section('print-settings')
        if 'image-export' not in self.data:
            self.data.add_section('image-export')
        if 'accelerators' not in self.data:
            self.data.add_section('accelerators')
        a = self.data['accelerators']
        if 'enable_custom' not in a:
            a['enable_custom'] = 'false'
        enable_custom = a.getboolean('enable_custom')
        for k, v in _DEFAULT_ACCELS:
            if not enable_custom or k not in a:
                a[k] = v
        self.remove_old_accelerators(a)
        self.popup_menu_accels = [
            Gtk.accelerator_parse(x)[1:] for x in a["context-menu"].split()
        ]
        self.has_pikepdf8 = version.parse(pikepdf.__version__) >= version.Version("8.0")

    def remove_old_accelerators(self, a):
        """Remove accelerators which are no longer used"""
        key = 'zoom-fit'
        if key in a:
            del a[key]

    def is_popup_key_event(self, keyevent):
        for key, mods in self.popup_menu_accels:
            # `& mods` lets us ignore all other modifiers (e.g. numlock)
            if keyevent.state & mods == mods and keyevent.keyval == key:
                return True
        return False

    def save_window_geometry(self):
        return self.data.getboolean('preferences', 'save-window-geometry', fallback=True)

    def window_size(self, display):
        monitors = display.get_monitors()
        if monitors.get_n_items() > 0:
            ds = monitors.get_item(0).get_geometry()
        else:
            ds = Gdk.Rectangle()
            ds.width, ds.height = 1400, 650
        return self.data.getint('window', 'width', fallback=int(min(700, ds.width / 2))), \
            self.data.getint('window', 'height', fallback=int(min(600, ds.height - 50)))

    def set_window_size(self, size):
        self.data.set('window', 'width', str(size[0]))
        self.data.set('window', 'height', str(size[1]))

    def maximized(self):
        return self.data.getboolean('window', 'maximized', fallback=False)

    def set_maximized(self, maximized):
        self.data.set('window', 'maximized', str(maximized))

    def zoom_level(self):
        return self.data.getint('preferences', 'zoom-level', fallback=0)

    def set_zoom_level(self, level):
        self.data.set('preferences', 'zoom-level', str(level))

    def content_loss_warning(self):
        return self.data.getboolean('preferences', 'content-loss-warning', fallback=True)

    def set_content_loss_warning(self, enabled):
        self.data.set('preferences', 'content-loss-warning', str(enabled))

    def show_save_warnings(self):
        return self.data.getboolean('preferences', 'show-save-warnings', fallback=True)

    def set_show_save_warnings(self, enabled):
        self.data.set('preferences', 'show-save-warnings', str(enabled))

    def language(self):
        return self.data.get('preferences', 'language', fallback="")

    def set_language(self, language):
        self.data.set('preferences', 'language', language)

    def theme(self):
        return self.data.get('preferences', 'theme', fallback="")

    def set_theme(self, theme):
        self.data.set('preferences', 'theme', theme)

    def start_with_empty(self):
        return (self.data.getboolean('preferences', 'start-with-empty', fallback=False)
                if self.has_pikepdf8 else True)

    def set_start_with_empty(self, start_with_empty):
        if not self.has_pikepdf8:
            start_with_empty = True
        self.data.set('preferences', 'start-with-empty', str(start_with_empty))

    def scale_mode(self):
        return self.data.get('print-settings', 'scale-mode', fallback="PRINTABLE")

    def set_scale_mode(self, mode):
        self.data.set('print-settings', 'scale-mode', mode)

    def auto_rotate(self):
        return self.data.getboolean('print-settings', 'auto-rotate', fallback=False)

    def set_auto_rotate(self, enabled):
        self.data.set('print-settings', 'auto-rotate', str(enabled))

    def image_ppi(self):
        return self.data.getint('image-export', 'image-ppi', fallback=150)

    def set_image_ppi(self, ppi):
        self.data.set('image-export', 'image-ppi', str(ppi))

    def optimize(self):
        return self.data.getboolean('image-export', 'optimize', fallback=False)

    def set_optimize(self, optimize):
        self.data.set('image-export', 'optimize', str(optimize))

    def greyscale(self):
        return self.data.getboolean('image-export', 'greyscale', fallback=False)

    def set_greyscale(self, greyscale):
        self.data.set('image-export', 'greyscale', str(greyscale))

    def _image_export_widgets(self):
        """Build the Image Export option widgets.

        :return: A tuple (grid, ppi_spin_button, optimize_check_button,
                 greyscale_check_button)
        """
        grid = Gtk.Grid(row_spacing=6, column_spacing=12, **margins(3))
        label = Gtk.Label(label=_("Pixels/inch:"))
        grid.attach(label, 0, 1, 1, 1)
        sb_image_ppi = Gtk.SpinButton.new_with_range(1, 1200, 1)
        sb_image_ppi.props.width_chars = 8
        sb_image_ppi.set_value(self.image_ppi())
        grid.attach(sb_image_ppi, 1, 1, 1, 1)
        cb_optimize = Gtk.CheckButton(label=_("Optimize"))
        cb_optimize.set_active(self.optimize())
        grid.attach(cb_optimize, 0, 2, 1, 1)
        cb_greyscale = Gtk.CheckButton(label=_("Greyscale"))
        cb_greyscale.set_active(self.greyscale())
        grid.attach(cb_greyscale, 1, 2, 1, 1)
        return grid, sb_image_ppi, cb_optimize, cb_greyscale

    def image_export_dialog(self, parent):
        """Ask for the image export options and store them in the configuration.

        :return: True if the user confirmed the dialog, False otherwise.
        """
        d = Gtk.Dialog(title=_("Image Export"),
                       transient_for=parent,
                       modal=True,
                       )
        d.add_buttons(
            _("_Cancel"), Gtk.ResponseType.CANCEL,
            _("_OK"), Gtk.ResponseType.OK,
        )
        d.set_resizable(False)
        vbox = d.get_content_area()
        grid, sb_image_ppi, cb_optimize, cb_greyscale = self._image_export_widgets()
        box_pack_start(vbox, grid, False, False, 8)
        result = dialog_run(d)
        confirmed = result == Gtk.ResponseType.OK
        if confirmed:
            self.set_image_ppi(sb_image_ppi.get_value_as_int())
            self.set_optimize(cb_optimize.get_active())
            self.set_greyscale(cb_greyscale.get_active())
        d.destroy()
        return confirmed

    def paper_sizes(self):
        """Return the user paper sizes as a list of (name, width, height)."""
        text = self.data.get('preferences', 'paper-sizes', fallback="")
        return parse_paper_size_text(text)[0]

    def set_paper_sizes(self, sizes):
        # Stored as a multi-line value, one "name; width; height" per line
        lines = ["{}; {:g}; {:g}".format(n.replace(";", ","), w, h) for n, w, h in sizes]
        self.data.set('preferences', 'paper-sizes', "\n".join(lines))

    def save(self):
        conffile = Config._config_file(self.domain)
        os.makedirs(os.path.dirname(conffile), exist_ok=True)
        with open(conffile, 'w') as f:
            self.data.write(f)

    def set_actions(self, builder):
        """
        Set the list of actions to which shortcuts may be associated.

        :param builder: A Gtk.Builder from which to get actions
        """
        actions = []
        for m in builder.get_objects():
            self.__get_action_list(m, actions)
        actions = set(actions)
        accels_section = self.data['accelerators']
        for a in actions:
            if a not in accels_section:
                accels_section[a] = ""
        # Have accelerators sorted in the .ini file (cosmetic)
        sortedaccels = [(k, v) for k, v in accels_section.items() if k != 'enable_custom']
        sortedaccels = sorted(sortedaccels)
        enable_custom = accels_section['enable_custom']
        accels_section.clear()
        accels_section['enable_custom'] = enable_custom
        accels_section.update(sortedaccels)

    def get_accels(self):
        """Return the accelerators for each actions."""
        return [
            (k, v.split())
            for k, v in self.data["accelerators"].items()
            if k != "enable_custom"
        ]

    def preferences_dialog(self, parent, adw_available):
        """A dialog for some application preferences."""
        d = Gtk.Dialog(title=_("Preferences"),
                       transient_for=parent,
                       modal=True,
                       )
        d.add_buttons(
            _("_Cancel"), Gtk.ResponseType.CANCEL,
            _("_OK"), Gtk.ResponseType.OK,
        )
        d.set_resizable(False)
        vbox = d.get_content_area()
        hbox = Gtk.Box(spacing=6, **margins(3))
        frame = Gtk.Frame(label=_("Language"), **margins(3))
        combo = Gtk.ComboBoxText(**margins(3))
        label = Gtk.Label(label=_("(Requires restart)"))
        box_pack_start(hbox, combo, False, False, 8)
        box_pack_start(hbox, label, False, False, 8)
        frame.set_child(hbox)
        box_pack_start(vbox, frame, False, False, 8)
        hbox2 = Gtk.Box(spacing=6, **margins(3))
        frame2 = Gtk.Frame(label=_("Theme"), **margins(3))
        combo2 = Gtk.ComboBoxText(**margins(3))
        label2 = Gtk.Label(label="" if adw_available else _("(Libadwaita missing)"))
        box_pack_start(hbox2, combo2, False, False, 8)
        box_pack_start(hbox2, label2, False, False, 8)
        frame2.set_child(hbox2)
        box_pack_start(vbox, frame2, False, False, 8)
        frame3 = Gtk.Frame(label=_("Printing"), **margins(3))
        psettings = PrintSettingsWidget(self.scale_mode(), self.auto_rotate())
        frame3.set_child(psettings)
        box_pack_start(vbox, frame3, False, False, 8)
        if self.has_pikepdf8:
            frame4 = Gtk.Frame(label=_("Saving/exporting to single file"), **margins(3))
            cb_retain = Gtk.CheckButton(
                label=_("Preserve document information from the first file opened"),
                **margins(3))
            cb_retain.set_tooltip_text("\n".join([
                _("When checked: use document properties from the first file opened."),
                _("When unchecked: merge bookmarks from all documents.")
            ]))
            cb_retain.set_active(not self.start_with_empty())
            frame4.set_child(cb_retain)
            box_pack_start(vbox, frame4, False, False, 8)
        else:
            # prevent CodeQL false positive "uninitialized local variable"
            cb_retain = None
        frame5 = Gtk.Frame(label=_("Image Export"), **margins(3))
        grid5, sb_image_ppi, cb_optimize, cb_greyscale = self._image_export_widgets()
        frame5.set_child(grid5)
        box_pack_start(vbox, frame5, False, False, 8)
        frame6 = Gtk.Frame(label=_("Paper sizes"), **margins(3))
        paper_sizes = PaperSizesWidget(self.paper_sizes())
        frame6.set_child(paper_sizes)
        box_pack_start(vbox, frame6, True, True, 8)
        t = _("For more options see:")
        frame7 = Gtk.Frame(label=t, **margins(3))
        frame7.add_css_class("flat")
        label7 = Gtk.Label(label=self._config_file(self.domain), selectable=True, **margins(3))
        frame7.set_child(label7)
        box_pack_start(vbox, frame7, False, False, 8)

        combo.append('', _("System setting"))
        languages = sorted(LANGUAGE_NAMES.items(), key=lambda item: item[1])
        for key, value in languages:
            combo.append(key, value + " [" + key + "]")
        key = self.language()
        if key in LANGUAGE_NAMES.keys():
            combo.set_active_id(key)
        else:
            combo.set_active_id('')
        themes = [_("System setting"), "light", "dark"]
        for the in themes:
            combo2.append(None, the)
        theme = self.theme()
        if theme in themes:
            combo2.set_active(themes.index(theme))
        else:
            combo2.set_active(0)
        combo2.set_sensitive(adw_available)

        result = dialog_run(d)
        if result == Gtk.ResponseType.OK:
            self.set_language(combo.get_active_id())
            num2 = combo2.get_active()
            theme = themes[num2] if num2 != 0 else ""
            self.set_theme(theme)
            if self.has_pikepdf8:
                self.set_start_with_empty(not cb_retain.get_active())
            self.set_scale_mode(psettings.get_scale_mode())
            self.set_auto_rotate(psettings.get_auto_rotate())
            self.set_image_ppi(sb_image_ppi.get_value_as_int())
            self.set_optimize(cb_optimize.get_active())
            self.set_greyscale(cb_greyscale.get_active())
            self.set_paper_sizes(paper_sizes.get_sizes())
        d.destroy()
