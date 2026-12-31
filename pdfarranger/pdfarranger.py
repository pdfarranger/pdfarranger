# Copyright (C) 2008-2017 Konstantinos Poulios, 2018-2019 Jerome Robert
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

import os
import platform
import ctypes

if os.name == 'nt':
    try:
        ctypes.windll.kernel32.SetDefaultDllDirectories(0x1000)
    except AttributeError:
        # Windows too old KB2533623
        pass

import shutil  # for file operations like whole directory deletion
import sys  # for processing of command line args
import tempfile
import signal
import mimetypes
import multiprocessing
import locale  # for multilanguage support
import gettext
import gc
import subprocess
import pikepdf
import hashlib
from urllib.request import url2pathname
from functools import lru_cache
from math import log, pi

import cairo


sharedir = os.path.join(sys.prefix, 'share')
basedir = '.'
if getattr(sys, 'frozen', False):
    multiprocessing.freeze_support()
    basedir = os.path.dirname(sys.executable)
    sharedir = os.path.join(basedir, 'share')
elif sys.argv[0]:
    execdir = os.path.dirname(os.path.realpath(sys.argv[0]))
    basedir = os.path.dirname(execdir)
    sharedir = os.path.join(basedir, 'share')
    if not os.path.exists(sharedir):
        sharedir = basedir
localedir = os.path.join(sharedir, 'locale')
if not os.path.exists(localedir):
    # Assume we are in development mode
    localedir = os.path.join(basedir, 'build', 'mo')

try:
    locale.setlocale(locale.LC_ALL, '')
except locale.Error:
    pass  # Gtk already prints a warning

DOMAIN = 'pdfarranger'
ICON_ID = 'com.github.jeromerobert.' + DOMAIN

def get_libintl_path():
    if os.name == 'nt':
        return 'libintl-8'
    if platform.system() == 'Darwin':
        return 'libintl.8.dylib'
    return 'libintl.so.8'

if hasattr(locale, 'bindtextdomain'):
    # glibc
    locale.bindtextdomain(DOMAIN, localedir)
    # https://docs.gtk.org/glib/i18n.html
    locale.bind_textdomain_codeset(DOMAIN, 'UTF-8')
else:
    libintl = ctypes.cdll[get_libintl_path()]
    libintl.bindtextdomain(DOMAIN.encode(), localedir.encode(sys.getfilesystemencoding()))
    libintl.bind_textdomain_codeset(DOMAIN.encode(), 'UTF-8'.encode())
    del libintl

APPNAME = 'PDF Arranger'
VERSION = '1.14.0'
WEBSITE = 'https://github.com/pdfarranger/pdfarranger'

if os.name == 'nt':
    from winreg import HKEY_CURRENT_USER, QueryValueEx, OpenKey
    # Add support for dnd to other instance and insert file at drop location in Windows
    os.environ['GDK_WIN32_USE_EXPERIMENTAL_OLE2_DND'] = 'true'
    # Use the native Windows title bar and frame. GTK 4 emulates moving client side
    # decorated windows itself, so Aero Snap (dragging to a screen edge) does not work and
    # dragging a maximized window places it at a wrong position relative to the cursor.
    # GTK 4 defaults to client side decorations on Windows, so it must be disabled here.
    # See PdfArranger.__use_native_titlebar().
    os.environ['GTK_CSD'] = '0'

import gi

# check that we don't need GObject.threads_init()
gi.check_version('3.10.2')
gi.require_version('Gtk', '4.0')
from gi.repository import Gtk
try:
    gi.require_version('Adw', '1')
    from gi.repository import Adw
except ValueError:
    Adw = None

if Gtk.check_version(4, 6, 0):
    raise Exception('You do not have the required version of GTK installed. ' +
                    'Installed GTK version is ' +
                    '.'.join([str(Gtk.get_major_version()),
                              str(Gtk.get_minor_version()),
                              str(Gtk.get_micro_version())]) +
                    '. Required GTK version is 4.6 or higher.')

from gi.repository import Gdk
from gi.repository import GObject  # for using custom signals
from gi.repository import Gio  # for inquiring mime types information
from gi.repository import GLib
from gi.repository import Pango

from .config import Config
from .core import Dims, Sides, _img_to_pdf, IMG2PDF_VERSION, POPPLER_VERSION

PIKEPDF_VERSION = pikepdf.__version__
LIBQPDF_VERSION = pikepdf.__libqpdf_version__
GTK_VERSION = "{}.{}.{}".format(
    Gtk.get_major_version(), Gtk.get_minor_version(), Gtk.get_micro_version())
PYTHON_VERSION = "{}.{}.{}".format(
    sys.version_info.major, sys.version_info.minor, sys.version_info.micro)

def check_gtk_schema_exists():
    # subprocess.run() would slow down the start of the application, so we only check it on Darwin
    #   See https://github.com/pdfarranger/pdfarranger/pull/1045#issuecomment-1970287378
    if platform.system() != 'Darwin':
        return True
    try:
        schemas = subprocess.run(["gsettings", "list-recursively"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            check=True,
            text=True)
        return 'org.gtk.gtk4.Settings.ColorChooser' in schemas.stdout
    except FileNotFoundError as e:
        print(e)
        print('ERROR: gsettings failed. Please check GTK depencencies.')
        return False

if not check_gtk_schema_exists():
    print('ERROR: Found no schema files. You may need to set GSETTINGS_SCHEMA_DIR.', file=sys.stderr)

def _set_language_locale():
    lang = Config(DOMAIN).language()
    if os.name == 'nt':
        if not lang:
            winlang = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            lang = locale.windows_locale[winlang]
        os.environ['LANG'] = lang
    elif lang:
        if locale.getlocale(locale.LC_MESSAGES)[0] is None and lang != 'en':
            print('LC_MESSAGES = "C" or not valid. Translations may not work properly.')
        os.environ['LANGUAGE'] = lang


_set_language_locale()

gettext.bindtextdomain(DOMAIN, localedir)
gettext.textdomain(DOMAIN)
_ = gettext.gettext

from . import undo
from . import exporter
from . import metadata
from . import pageutils
from . import splitter
from .search import SearchBarWidget
from .iconview import CellRendererImage, IconviewCursor, IconviewDragSelect, IconviewPanView
from .iconview import IconView, ControllerEvent, widget_to_bin_coords
from .core import img2pdf_supported_img, PageAdder, PDFDocError, PDFRenderer
from .core import dialog_run, wait_async, margins, box_pack_start
if 'image/png' in img2pdf_supported_img and 'image/jpeg' in img2pdf_supported_img:
    from .image_exporter import ImageExporter
else:
    ImageExporter = None
GObject.type_register(CellRendererImage)


def _install_workaround_bug29():
    """ Install a workaround for https://gitlab.gnome.org/GNOME/pygobject/issues/29 """
    try:
        gi.check_version('3.29.2')
    except ValueError:
        def func(self, entries):
            # simplified version of https://gitlab.gnome.org/GNOME/pygobject/commit/d0b219c
            for d in entries:
                param_type = None if len(d) < 3 else GLib.VariantType.new(d[2])
                action = Gio.SimpleAction(name=d[0], parameter_type=param_type)
                action.connect("activate", d[1], None)
                self.add_action(action)

        Gtk.ApplicationWindow.add_action_entries = func


_install_workaround_bug29()


def malloc_trim():
    """Release free memory from the heap."""
    if os.name == 'nt':
        return
    mtrim = malloc_trim_available()
    if mtrim:
        mtrim()


@lru_cache()
def malloc_trim_available():
    try:
        ctypes.CDLL('libc.so.6').malloc_trim(0)
    except (FileNotFoundError, AttributeError, OSError):
        print('malloc_trim not available. Application may not release memory properly.')
        return None
    def mtrim():
        ctypes.CDLL('libc.so.6').malloc_trim(0)
    return mtrim


def get_file_path_from_uri(uri):
    """Extracts the path from an uri"""
    uri = uri[5:]  # remove 'file:'
    path = url2pathname(uri)  # escape special chars
    path = path.strip('\r\n\x00\x2F')  # remove \r\n and NULL and \
    if os.name == 'posix':
        path = '/' + path
    return path


@staticmethod
def is_ctrl_pressed():
    """Read if control key is pressed on Windows"""
    VK_CONTROL = 0x11
    return bool(ctypes.windll.user32.GetAsyncKeyState(VK_CONTROL) & 0x8000)


def _win32_surface_handle(surface):
    """Return the HWND of a Gdk.Surface on Windows.

    There is no GdkWin32 typelib, so gdk_win32_surface_get_handle() is called with ctypes.
    """
    capsule_get_pointer = ctypes.pythonapi.PyCapsule_GetPointer
    capsule_get_pointer.restype = ctypes.c_void_p
    capsule_get_pointer.argtypes = [ctypes.py_object, ctypes.c_char_p]
    surface_ptr = capsule_get_pointer(surface.__gpointer__, None)
    get_handle = ctypes.CDLL('libgtk-4-1.dll').gdk_win32_surface_get_handle
    get_handle.restype = ctypes.c_void_p
    get_handle.argtypes = [ctypes.c_void_p]
    return get_handle(surface_ptr)


class PdfArranger(Gtk.Application):
    # Drag and drop mime type for pages coming from a pdfarranger instance
    MODEL_ROW_EXTERN = 'application/x-pdfarranger-pages'
    # Drag and drop mime type for files coming from a non-pdfarranger application
    TEXT_URI_LIST = 'text/uri-list'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, application_id="com.github.jeromerobert.pdfarranger",
                         flags=Gio.ApplicationFlags.NON_UNIQUE |
                            Gio.ApplicationFlags.HANDLES_COMMAND_LINE,
                         **kwargs)

        GLib.set_application_name(APPNAME)
        GLib.set_prgname('com.github.jeromerobert.pdfarranger')

        # Create the temporary directory
        self.tmp_dir = tempfile.mkdtemp(DOMAIN)
        os.chmod(self.tmp_dir, 0o700)

        # Defining instance attributes

        # The None values will be set later in do_activate
        self.config = Config(DOMAIN)
        self.uiXML = None
        self.window = None
        self.sw = None
        self.model = None
        self.undomanager = None
        self.iconview = None
        self.iconview_accessible_description = None
        self.cellthmb = None
        self.status_bar = None
        self.popup = None
        self.is_unsaved = False
        self.zoom_level = None
        self.zoom_level_old = 0
        self.zoom_level_limits = [-10, 80]
        self.zoom_scale = None
        self.zoom_fit = False
        self.fit_one_page = True
        self.render_id = None
        self.id_scroll_to_sel = None
        self.target_is_intern = True

        self.export_directory = os.path.expanduser('~')
        self.import_directory = None
        self.nfile = 0
        self.iv_auto_scroll_timer = None
        self.pdfqueue = []
        self.metadata = {}
        self.pressed_button = None
        self.click_path = None
        self.scroll_path = None
        self.rendering_thread = None
        self.export_process = None
        self.post_action = None
        self.save_file = None
        self.export_file = None
        self.drag_path = None
        self.drag_pos = Gtk.IconViewDropPosition.DROP_RIGHT
        self.window_width_old = 0
        self.alt_scroll_delta = 0
        self.drag_icon_path = None
        self.set_iv_visible_id = None
        self.vadj_percent = None
        self.disable_quit = False
        multiprocessing.set_start_method('spawn')
        self.quit_flag = multiprocessing.Event()
        self.layer_pos = 0.5, 0.5
        self.password = None
        self.password_toggle = None
        self.drag_indices = None
        self.focus_before_popup = None

        # Clipboard for cut copy paste (set in do_activate)
        self.clipboard = None

        self.add_arguments()

    def add_arguments(self):
        self.set_option_context_summary(_(
           "PDF Arranger is a small python-gtk application, which helps the "
           "user to merge or split pdf documents and rotate, crop and rearrange "
           "their pages using an interactive and intuitive graphical interface. "
           "It is a frontend for pikepdf."
        ))

        self.add_main_option(
            "version",
            ord("v"),
            GLib.OptionFlags.NONE,
            GLib.OptionArg.NONE,
            _("Print the version of PDF Arranger and exit"),
            None,
        )
        self.add_main_option(
            GLib.OPTION_REMAINING,
            0,
            GLib.OptionFlags.NONE,
            GLib.OptionArg.STRING_ARRAY,
            _("File(s) to open"),
            "[FILES]",
        )

    @staticmethod
    def __resource_path(path):
        """ Return the path of a resource file """
        # TODO: May be we could use Application.set_resource_base_path and
        # get_menu_by_id in place of that
        # Trying different possible locations
        f = os.path.join(basedir, 'share', DOMAIN, path)
        if not os.path.exists(f):
            f = os.path.join(basedir, 'data', path)
        if not os.path.exists(f):
            f = '/usr/share/{}/{}'.format(DOMAIN, path)
        if not os.path.exists(f):
            f = '/usr/local/share/{}/{}'.format(DOMAIN, path)
        return f

    def set_color_scheme(self):
        if Adw:
            win_dark = False
            if os.name == 'nt':
                # Read from Registry whether Windows use dark theme
                try:
                    key = OpenKey(
                        HKEY_CURRENT_USER,
                        "Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize"
                        )
                    win_dark = QueryValueEx(key, "AppsUseLightTheme")[0] == 0
                except FileNotFoundError:
                    # Use light
                    pass
            try:
                scheme = Adw.ColorScheme.PREFER_LIGHT
                if os.name == 'nt' and win_dark:
                    scheme = Adw.ColorScheme.PREFER_DARK
                theme = self.config.theme()
                if theme == 'dark':
                    scheme = Adw.ColorScheme.FORCE_DARK
                elif theme == 'light':
                    scheme = Adw.ColorScheme.FORCE_LIGHT
                Adw.StyleManager.get_default().set_color_scheme(scheme)
            except AttributeError:
                pass

    def __create_main_window(self):
        """Create the Gtk.ApplicationWindow"""
        if Adw:
            Adw.init()
            self.set_color_scheme()
        b = Gtk.Builder()
        b.set_translation_domain(DOMAIN)
        b.add_from_file(self.__resource_path(DOMAIN + ".ui"))
        self.uiXML = b
        self.window = self.uiXML.get_object("main_window")
        self.window.set_default_icon_name(ICON_ID)
        self.header_bar = b.get_object("header_bar")
        if os.name == 'nt':
            self.__use_native_titlebar(b)
        return b

    def __use_native_titlebar(self, b):
        """Replace the header bar by a toolbar below the native Windows title bar.

        A Gtk.Window with a titlebar widget always uses client side decorations, so the
        buttons of the header bar are moved to a plain toolbar at the top of the window.
        A plain box is used because Gtk.HeaderBar contains a Gtk.WindowHandle which would
        move the window with the GTK emulation again.
        """
        header_bar = self.header_bar
        start_box = b.get_object("header_start_box")
        # Gtk.HeaderBar.pack_end() packs from right to left
        end_widgets = [b.get_object(name) for name in
                       ("header_rotate_box", "header_zoom_box", "main_menu_button")]
        for w in [start_box] + end_widgets:
            header_bar.remove(w)
        self.window.set_titlebar(None)

        toolbar = Gtk.CenterBox(**margins(0))
        toolbar.add_css_class("toolbar")
        toolbar.set_start_widget(start_box)
        end_box = Gtk.Box(spacing=6)
        for w in end_widgets:
            end_box.append(w)
        toolbar.set_end_widget(end_box)
        b.get_object("main_box").prepend(toolbar)
        self.header_bar = toolbar

        self.window.connect("realize", self.__update_native_titlebar_theme)
        self.window.connect("realize", self.__filter_false_unmaximize)
        b.get_object("main_menu_button").connect("notify::popover", self.__filter_false_menu_move)
        if Adw:
            Adw.StyleManager.get_default().connect(
                "notify::dark", self.__update_native_titlebar_theme)

    def __filter_false_unmaximize(self, window):
        """Prevent window from unmaximizing on tooltip/redraws (Windows only)."""
        flags = 0x0003  # SWP_NOSIZE | SWP_NOMOVE
        user32 = ctypes.windll.user32
        self.__hook_win32_wndproc(
            window, flags, lambda h: window.is_maximized() and user32.IsZoomed(h))

    def __filter_false_menu_move(self, menu_button, _pspec):
        """Prevent main menu popover from jumping/flickering on hover (Windows only)."""
        flags = 0x0002  # SWP_NOMOVE
        popover = menu_button.get_popover()
        if popover:
            popover.connect(
                "realize", lambda p: self.__hook_win32_wndproc(p, flags, lambda _: p.get_mapped()))

    def __hook_win32_wndproc(self, widget, flags, condition):
        """Filter WM_WINDOWPOSCHANGING on Windows to prevent false moves/resizes."""
        try:
            hwnd = _win32_surface_handle(widget.get_surface())
            user32 = ctypes.windll.user32
            args = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
            WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, *args)
            user32.CallWindowProcW.argtypes = [ctypes.c_void_p, *args]
            user32.CallWindowProcW.restype = ctypes.c_ssize_t
            user32.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, WNDPROC]
            user32.SetWindowLongPtrW.restype = ctypes.c_void_p
            flags_offset = ctypes.sizeof(ctypes.c_void_p) * 2 + ctypes.sizeof(ctypes.c_int) * 4

            def wnd_proc(h, msg, wp, lp):
                if msg == 0x0046 and condition(h):  # 0x0046 = WM_WINDOWPOSCHANGING
                    ctypes.c_uint.from_address(lp + flags_offset).value |= flags
                return user32.CallWindowProcW(old_proc, h, msg, wp, lp)

            widget._win32_wndproc = WNDPROC(wnd_proc)
            old_proc = user32.SetWindowLongPtrW(hwnd, -4, widget._win32_wndproc)  # -4 = GWL_WNDPROC
        except (OSError, AttributeError, TypeError):
            # Only a workaround; fall back silently if the native handle is unavailable.
            pass

    def __maximize_native(self, window):
        """Maximize the window with the Windows API (Windows only).

        Gtk.Window.maximize() makes GTK keep a maximized layout for the window. With the
        native title bar, GTK then enforces the size of the work area on the client area,
        which excludes the title bar, at each relayout of the window (shown tooltip, text
        typed in an entry, ...). The window gets too high and Windows un-maximizes it.
        Without that layout GTK only follows the state set by Windows.
        """
        window.disconnect_by_func(self.__maximize_native)
        SW_MAXIMIZE = 3
        ctypes.windll.user32.ShowWindow(
            ctypes.c_void_p(_win32_surface_handle(window.get_surface())), SW_MAXIMIZE)

    def __update_native_titlebar_theme(self, *_args):
        """Use a dark native title bar on Windows when the dark theme is active"""
        if not Adw or not self.window.get_realized():
            return
        try:
            hwnd = _win32_surface_handle(self.window.get_surface())
            dark = ctypes.c_int(int(Adw.StyleManager.get_default().get_dark()))
            # DWMWA_USE_IMMERSIVE_DARK_MODE is 20 since Windows 10 20H1 and 19 before
            for attribute in (20, 19):
                r = ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    ctypes.c_void_p(hwnd), attribute, ctypes.byref(dark), ctypes.sizeof(dark))
                if r == 0:
                    break
        except (OSError, AttributeError, TypeError):
            # The dark title bar is only cosmetic. If the GTK DLL, its symbol or
            # dwmapi.dll can not be loaded (or the surface has no __gpointer__),
            # keep the default light title bar instead of failing.
            pass

    def __create_menus(self):
        b = Gtk.Builder()
        b.set_translation_domain(DOMAIN)
        b.add_from_file(self.__resource_path("menu.ui"))
        self.config.set_actions(b)
        # Nested submenus open on hover like with GTK 3. The default sliding submenus open
        # on click and their slide animation is slow when there are many pages.
        self.popup = Gtk.PopoverMenu.new_from_model_full(b.get_object("popup_menu"),
                                                         Gtk.PopoverMenuFlags.NESTED)
        self.popup.set_parent(self.iconview)
        self.popup.set_has_arrow(False)
        self.popup.set_halign(Gtk.Align.START)
        self.popup.connect('closed', self.popover_closed)
        main_menu = self.uiXML.get_object("main_menu_button")
        main_menu.set_popover(Gtk.PopoverMenu.new_from_model_full(b.get_object("main_menu"),
                                                                  Gtk.PopoverMenuFlags.NESTED))
        main_menu.get_popover().connect('closed', self.popover_closed)
        self.window.connect('notify::focus-widget', self.focus_widget_changed)

    def __in_menu(self, widget):
        """True if widget is a popover menu or the main menu button (or inside them)"""
        main_menu = self.uiXML.get_object("main_menu_button")
        return widget.get_ancestor(Gtk.Popover) is not None or widget.is_ancestor(main_menu) or widget == main_menu

    def focus_widget_changed(self, window, _pspec):
        """Remember the last focused widget outside of the menus"""
        focus = window.get_focus()
        if focus is not None and not self.__in_menu(focus):
            self.focus_before_popup = focus
        elif focus is not None and not focus.get_mapped():
            # GTK 4.22 may focus an item of a hidden menu (after the sliding of a submenu),
            # it would get the key presses
            GObject.idle_add(self.restore_focus, False)

    def restore_focus(self, menu_closed=True):
        """Give the focus back to the widget which had it before a menu was shown"""
        focus = self.window.get_focus()
        in_closed_menu = menu_closed and self.__in_menu(focus) if focus is not None else False
        if focus is None or in_closed_menu or not focus.get_mapped():
            previous = self.focus_before_popup
            if previous is not None and previous.get_mapped():
                previous.grab_focus()
            else:
                self.iconview.grab_focus()
        return False

    def popover_closed(self, _popover):
        """Give back the focus which GTK 4 leaves in the menu (GTK 3 did it itself)"""
        # When GTK has finished to hide the popover
        GObject.idle_add(self.restore_focus)

    def popup_menu(self, x, y):
        """Show the context menu at x, y (iconview widget coordinates)"""
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        self.popup.set_pointing_to(rect)
        self.popup.popup()

    def __create_actions(self):
        # Both Gtk.ApplicationWindow and Gtk.Application are Gio.ActionMap. Some action are window
        # related some other are application related. As pdfarrager is a single window app does not
        # matter that much.
        self.actions = [
            ('rotate', self.rotate_page_action, 'i'),
            ('delete', self.on_action_delete),
            ('duplicate', self.duplicate),
            ('page-size', self.page_size_dialog),
            ('crop', self.crop_dialog),
            ('hide', self.hide_dialog),
            ('crop-white-borders', self.crop_white_borders),
            ('export-selection', self.choose_export_selection_pdf_name, 'i'),
            ('export-all', self.on_action_export_all),
            ('reverse-order', self.reverse_order),
            ('swap-odd-even', self.swap_odd_even),
            ('save', self.on_action_save),
            ('save-as', self.on_action_save_as),
            ('new', self.on_action_new),
            ('open', self.on_action_open),
            ('import', self.on_action_import),
            ('zoom-in', self.on_action_zoom_in),
            ('zoom-out', self.on_action_zoom_out),
            ('zoom-fit', self.on_action_zoom_fit, 'i'),
            ('fullscreen', self.on_action_fullscreen),
            ('close', self.on_action_close),
            ('quit', self.on_quit),
            ('undo', self.undomanager.undo),
            ('redo', self.undomanager.redo),
            ('split', self.split_pages),
            ('merge', self.merge_pages),
            ('metadata', self.edit_metadata),
            ('cut', self.on_action_cut),
            ('copy', self.on_action_copy),
            ('explode-images', self.on_action_explode_into_images),
            ('extract', self.on_action_extract, 'i'),
            ('paste', self.on_action_paste, 'i'),
            ('select', self.on_action_select, 'i'),
            ('select-same-file', self.on_action_select, 'i'),
            ('select-same-format', self.on_action_select, 'i'),
            ('about', self.about_dialog),
            ("insert-blank-page", self.insert_blank_page),
            ("generate-booklet", self.generate_booklet),
            ("split-booklet", self.split_booklet),
            ("preferences", self.on_action_preferences),
            ("print", self.on_action_print),
            ("find", self.searchbar_widget.find),
            ("find_prev", self.searchbar_widget.find_prev),
            ("find_next", self.searchbar_widget.find_next),
            ("find_all", self.searchbar_widget.find_all)
        ]
        self.window.add_action_entries(self.actions)

        password_toggle = Gio.SimpleAction.new_stateful("password-setup", None, GLib.Variant.new_boolean(False))
        password_toggle.connect("change-state", self.password_setup)
        self.window.add_action(password_toggle)

        self.main_menu = self.uiXML.get_object("main_menu_button")
        main_menu_action = Gio.SimpleAction.new("main-menu", None)
        main_menu_action.connect("activate", lambda *_args: self.main_menu.popup())
        self.window.add_action(main_menu_action)
        for a, k in self.config.get_accels():
            self.set_accels_for_action("win." + a, [k] if isinstance(k, str) else k)
        # Disable actions
        self.iv_selection_changed()
        self.window_focus_in_out_event()
        self.undomanager.set_actions(self.window.lookup_action('undo'),
                                     self.window.lookup_action('redo'))
        self.searchbar_widget.enable_actions()

    def insert_blank_page(self, _action, _option, _unknown):
        size = None
        selection = self.iconview.get_selected_items()
        selection.sort()
        model = self.iconview.get_model()
        if len(selection) > 0:
            size = model[selection[-1]][0].size_in_mm()
        page_size = pageutils.BlankPageDialog(size, self.window).run_get()
        if page_size is not None:
            adder = PageAdder(self)
            if len(selection) > 0:
                adder.move(Gtk.TreeRowReference.new(model, selection[-1]), False)
            file, _ = exporter.get_blank_doc(adder, self.pdfqueue, self.tmp_dir, page_size)
            if file is None:
                return
            adder.addpages(file)
            adder.commit(select_added=False, add_to_undomanager=True)

    def generate_booklet(self, _action, _option, _unknown):
        selection = self.iconview.get_selected_items()
        _sizes, max_size, equal_size = self.get_size_info(selection)

        # Need uniform page size.
        if not equal_size:
            msg = _('All pages must have the same size.')
            self.error_message_dialog(msg)
            return
        self.undomanager.commit("generate booklet")

        data = self.copy_pages(add_hash=False, deserialize=True)
        self.clear_selected(add_to_undomanager=False)
        self.iconview.unselect_all()

        adder = PageAdder(self)
        blank_page_count = 0 if len(data) % 4 == 0 else 4 - len(data) % 4
        npages = len(data) + blank_page_count
        nbooklet = npages // 2
        ndpage = selection[-1].get_indices()[0]
        before = ndpage < len(self.model)
        ref = Gtk.TreeRowReference.new(self.model, selection[-1]) if before else None
        w, h = max_size
        a = adder, self.pdfqueue, self.tmp_dir, (w * 2, h), nbooklet
        file = exporter.get_blank_doc(*a)[0]
        adder.move(ref, before)
        adder.addpages(file)
        adder.commit(select_added=True, add_to_undomanager=False)
        self.update_iconview_geometry()
        self.update_max_zoom_level()

        for i in range(nbooklet):
            even = i % 2 == 0
            first_id = -i - 1 if even else i
            second_id = i if even else -i - 1
            if first_id < 0:
                first_id += npages
            if second_id < 0:
                second_id += npages
            destination = self.model[ndpage + i].path
            if first_id < len(data):
                self.paste_as_layer([data[first_id]], destination, 'OVERLAY', (0, 0.5))
            if second_id < len(data):
                self.paste_as_layer([data[second_id]], destination, 'OVERLAY', (1, 0.5))

    def split_booklet(self, _action, _option, _unknown):
        """ Split selected pages as a booklet (unimposition) """

        # The user requested that we unimpose some pages.
        # The imposition process took linear pages and reordered 4 of them per sheet for printing, so that the sheet may be folded into a book/booklet.
        # Here we're doing the opposite process, turning a booklet into a linear document... like so:
        #
        # .---.                                        .---.
        # | 1 |                                        | 1 |
        # '---'                                        '---'
        # .---.                                        .---.
        # | 2 |               .-------.                | 2 |
        # '---'  IMPOSITION   | 4 | 1 |  UNIMPOSITION  '---'
        # .---.  --------->   '-------'  ----------->  .---.
        # | 3 |               .-------.                | 3 |
        # '---'               | 2 | 3 |                '---'
        # .---.               '-------'                .---.
        # | 4 |                                        | 4 |
        # '---'                                        '---'
        #
        # Usually, the entire document will be unimposed. But maybe the user has reasons to unimpose only parts of the document, and anyway this function intends
        # to operate on selection, so any contiguous selection of pages will be supported.

        # selection is a list of 1-tuples, not in order
        selection = self.iconview.get_selected_items()
        selected_page_numbers = sorted_selection_indices(selection)

        if not is_selection_contiguous(selected_page_numbers):
            msg = _('The page selection is not contiguous. Cannot unimpose.')
            self.error_message_dialog(msg)
            return

        model = self.iconview.get_model()
        ref_list = [Gtk.TreeRowReference.new(model, path)
                    for path in selection]
        pages = [model.get_value(model.get_iter(ref.get_path()), 0)
                 for ref in ref_list]

        # Need uniform page size.
        if not is_same_page_size(pages):
            msg = _('All pages must have the same size.')
            self.error_message_dialog(msg)
            return

        # Simulate split window
        horizontal = [[1, 100]]
        vertical = [[1, 50], [2, 50]]

        leftcrops, topcrops = splitter._crops(vertical), splitter._crops(horizontal)

        self.set_unsaved(True)
        self.undomanager.commit("split booklet")
        with self.render_lock():
            # Determine the pages for unimposition... so for example if we have have pages 1 2 3 containing 1 3-2 4 content
            # we only want to unimpose those selected middle pages with offset=1 and halves=2 for the number of halves
            # produced from the selection, so we end up with 1 2 3 4 at the end of the process
            offset = selected_page_numbers[0]
            halves = len(selected_page_numbers) * 2

            # Keep track of how many larger pages have been split and unimposed (for later reordering)
            count = 0
            # Keep track of the split and unimposed pages in their final order
            half_pages = [ None for x in range(0, halves) ]

            # Iterate over each selected page
            for ref in ref_list:
                iterator = model.get_iter(ref.get_path())
                page = model.get_value(iterator, 0)
                page.resample = -1

                # page.split crops page to the left part, and returns a list containing only an entry: the right page
                # That's assuming the "unimpose" checkbox in the Splitter dialog does not allow anything else than 2 columns / 1 row
                splits = page.split(leftcrops, topcrops)
                assert len(splits) == 1
                rpage = splits[0]
                rpage.resample = -1

                # GtkListView expects entries of [Page, Description] type
                lpageentry = [ page, page.description ]
                rpageentry = [ rpage, rpage.description ]

                # That's the core algorithm for unimposing. We could account for the offset now,
                # but who's got brain cells left for that?
                if count % 2 == 0:
                    half_pages[halves - count - 1] = lpageentry
                    half_pages[count] = rpageentry
                else:
                    half_pages[count] = lpageentry
                    half_pages[halves - count - 1] = rpageentry
                count += 1

                # A careful eye will notice that because of Python's implicit clones, we now hold 3 Page objects instead of 2.
                # One is still in the GtkListView model, and 2 are in split_pages list. Let's remove the left split page left in the model.
                model.remove(iterator)

            # Append the new half pages at the end of the document
            for p in half_pages:
                model.append(p)

            # Now our `halves` half pages have been appended in the correct (unimposed order) at the end of the document, so we need
            # to move them right after `offset - 1`.

            # Note that the final_page_number is not the initial number of pages + halves, but the initial number of pages + halves/2!
            final_page_number = len(self.model)

            # Let's create a mapping to reorder the pages... Gtk.ListStore.reorder expects a new->old index mapping
            reorder_pages = [ None for x in range(0, final_page_number) ]

            # When we encounter one of the new halves, we need to know it's position relative to the offset.
            half_count = 0

            for x in range(0, final_page_number):
                if x < offset:
                    # The first pages, before the split selection, are left in place
                    reorder_pages[x] = x
                elif x < (final_page_number - halves):
                    # The last pages, after the split selection, must be moved forward by `halves` pages to make space
                    reorder_pages[x + halves] = x
                else:
                    # Now the page we just splitted are placed in order, starting at `offset` index
                    reorder_pages[half_count + offset] = x
                    half_count += 1

            # Perform the final reorder
            self.model.reorder(reorder_pages)

        self.update_iconview_geometry()
        self.iv_selection_changed()
        self.update_max_zoom_level()
        GObject.idle_add(self.render)

    def on_action_preferences(self, _action, _option, _unknown):
        adw_available = True if Adw else False
        self.config.preferences_dialog(self.window, adw_available)
        self.set_color_scheme()

    def on_action_print(self, _action, _option, _unknown):
        exporter.PrintOperation(self).run()

    @staticmethod
    def __create_filters(file_type_list):
        filter_list = []
        f_supported = Gtk.FileFilter()
        f_supported.set_name(_('All supported files'))
        filter_list.append(f_supported)
        if 'pdf' in file_type_list:
            f_pdf = Gtk.FileFilter()
            f_pdf.set_name(_('PDF files'))
            for f in [f_pdf, f_supported]:
                f.add_pattern('*.pdf')
                if os.name != 'nt':
                    f.add_mime_type('application/pdf')
            filter_list.append(f_pdf)
        if 'png' in file_type_list:
            f_png = Gtk.FileFilter()
            f_png.set_name(_('PNG images'))
            for f in [f_png, f_supported]:
                f.add_pattern('*.png')
                if os.name != 'nt':
                    f.add_mime_type('image/png')
            filter_list.append(f_png)
        if 'jpeg' in file_type_list:
            f_jpeg = Gtk.FileFilter()
            f_jpeg.set_name(_('JPEG images'))
            for f in [f_jpeg, f_supported]:
                f.add_pattern('*.jpeg')
                f.add_pattern('*.jpg')
                if os.name != 'nt':
                    f.add_mime_type('image/jpeg')
            filter_list.append(f_jpeg)
        if 'all' in file_type_list:
            f = Gtk.FileFilter()
            f.set_name(_('All files'))
            f.add_pattern('*')
            filter_list.append(f)
        if 'img2pdf' in file_type_list:
            f_img = Gtk.FileFilter()
            f_img.set_name(_('Supported image files'))
            for f in [f_img, f_supported]:
                for mime in img2pdf_supported_img:
                    if os.name != 'nt':
                        f.add_mime_type(mime)
                    for extension in mimetypes.guess_all_extensions(mime, strict=False):
                        f.add_pattern('*' + extension)
            filter_list.append(f_img)
        return filter_list

    def set_title(self, title, subtitle = None):
        self.window.set_title(title)
        self.uiXML.get_object('title_label').set_label(title)
        self.uiXML.get_object('subtitle_label').set_label(subtitle or '')
        self.uiXML.get_object('subtitle_label').set_visible(bool(subtitle))

    def do_activate(self):
        """ https://lazka.github.io/pgi-docs/Gio-2.0/classes/Application.html#Gio.Application.do_activate """
        # TODO: huge method that should be split

        iconsdir = os.path.join(sharedir, 'icons')
        if not os.path.exists(iconsdir):
            iconsdir = os.path.join(sharedir, 'data', 'icons')
        display = Gdk.Display.get_default()
        Gtk.IconTheme.get_for_display(display).add_search_path(iconsdir)
        self.clipboard = display.get_clipboard()
        self.__create_main_window()
        self.set_title(APPNAME)
        self.window.set_application(self)
        if self.config.maximized():
            if os.name == 'nt':
                self.window.connect('map', self.__maximize_native)
            else:
                self.window.maximize()
        self.window.set_default_size(*self.config.window_size(display))
        self.window.connect('close-request', self.on_quit)
        self.window.connect('notify::is-active', self.window_focus_in_out_event)
        self.clipboard.connect('changed', self.window_focus_in_out_event)
        self.window.connect('notify::default-width', self.window_configure_event)
        # The default size of a GTK 4 window does not change when it is maximized, made
        # fullscreen or tiled, so watch the state of its surface too
        self.window.connect('realize', self.window_realize_event)
        key_controller = Gtk.EventControllerKey()
        key_controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        key_controller.connect('key-pressed', self.window_key_press_event)
        self.window.add_controller(key_controller)

        if hasattr(GLib, "unix_signal_add"):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, self.close_application)

        # Create a scrolled window to hold the thumbnails-container
        self.sw = self.uiXML.get_object('scrolledwindow')
        scroll_controller = Gtk.EventControllerScroll.new(
            Gtk.EventControllerScrollFlags.BOTH_AXES)
        scroll_controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        scroll_controller.connect('scroll', self.sw_scroll_event)
        self.sw.add_controller(scroll_controller)

        # Create ListStore model and IconView
        self.model = Gtk.ListStore(GObject.TYPE_PYOBJECT, str)
        self.undomanager = undo.Manager(self)
        self.zoom_set(self.config.zoom_level())

        self.iconview = IconView(self.model, self.iv_size_allocate)
        self.iconview.clear()
        self.iconview.set_item_width(-1)

        self.cellthmb = CellRendererImage()
        self.cellthmb.set_padding(3, 3)
        self.cellthmb.set_alignment(0.5, 0.5)
        self.iconview.pack_start(self.cellthmb, False)
        self.iconview.set_cell_data_func(self.cellthmb, self.set_cellrenderer_data, None)
        self.iconview.set_text_column(1)
        cell_text_renderer = self.iconview.get_cells()[1]
        cell_text_renderer.props.ellipsize = Pango.EllipsizeMode.MIDDLE

        self.iconview.set_selection_mode(Gtk.SelectionMode.MULTIPLE)
        click_gesture = Gtk.GestureClick(button=0)
        click_gesture.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        click_gesture.connect('pressed', self.iv_button_pressed)
        click_gesture.connect('released', self.iv_button_released)
        click_gesture.connect('cancel', self.iv_button_cancel)
        self.iconview.add_controller(click_gesture)
        drag_source = Gtk.DragSource(actions=Gdk.DragAction.COPY | Gdk.DragAction.MOVE)
        drag_source.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        drag_source.connect('prepare', self.iv_drag_prepare)
        drag_source.connect('drag-begin', self.iv_drag_begin)
        drag_source.connect('drag-end', self.iv_drag_end)
        if os.name == 'nt':
            drag_source.connect('drag-cancel', self.iv_drag_cancel_nt)
        self.drag_cancelled = False
        self.iconview.add_controller(drag_source)
        drag_source.group(click_gesture)
        # Accept nothing, only to let the iconview draw the drop location set with
        # set_drag_dest_item(). Drops are handled by drop_target.
        self.iconview.enable_model_drag_dest(Gdk.ContentFormats.new([]), Gdk.DragAction.COPY)
        drop_target = Gtk.DropTargetAsync.new(
            Gdk.ContentFormats.new([self.MODEL_ROW_EXTERN, self.TEXT_URI_LIST]),
            Gdk.DragAction.COPY | Gdk.DragAction.MOVE)
        drop_target.connect('drag-motion', self.iv_dnd_motion)
        drop_target.connect('drag-leave', self.iv_dnd_leave_end)
        drop_target.connect('drop', self.iv_dnd_drop)
        self.iconview.add_controller(drop_target)
        motion_controller = Gtk.EventControllerMotion()
        # Also get the motion events of the button presses claimed by click_gesture
        motion_controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        motion_controller.connect('motion', self.iv_motion)
        self.iconview.add_controller(motion_controller)
        key_controller = Gtk.EventControllerKey()
        key_controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        key_controller.connect('key-pressed', self.iv_key_press_event)
        self.iconview.add_controller(key_controller)
        self.iconview.connect('realize', self.set_text_renderer_cell_height)

        self.sw.set_child(self.iconview)

        # Status bar to the left
        self.status_bar = self.uiXML.get_object('statusbar')

        # Status bar to the right
        self.status_bar2 = self.uiXML.get_object('statusbar2')

        # Vertical scrollbar
        vscrollbar = self.sw.get_vscrollbar()
        vscrollbar.props.adjustment.connect('value_changed', self.vscrollbar_value_changed)
        vscrollbar.props.adjustment.step_increment = 75

        searchbar = self.uiXML.get_object('searchbar')
        args = (self.window, self.iconview, self.pdfqueue,
                self.show_find_results, self.clear_find_results)
        self.searchbar_widget = SearchBarWidget(*args)
        self.searchbar_widget.set_hexpand(True)
        searchbar.append(self.searchbar_widget)

        self.window.present()

        # Set iconview background and cursor look and hide overshoot gradient
        style_provider = Gtk.CssProvider()
        css_data = """
        iconview {
            background-color: transparent;
        }
        iconview.cell:hover {
            background-color: alpha(@theme_selected_bg_color, 0.3);
        }
        iconview.cell:selected {
            background-color: @theme_selected_bg_color;
        }
        iconview.cell:drop(active) {
            /* The drop highlight of the theme would be drawn around every cell */
            box-shadow: none;
            outline-style: none;
        }
        iconview.cell {
            outline-color: alpha(currentColor, 0.8);
            outline-style: dashed;
            outline-offset: -2px;
            outline-width: 2px;
        }
        scrolledwindow overshoot {
            background: none;
        }
        """
        if hasattr(style_provider, 'load_from_string'):
            style_provider.load_from_string(css_data)
        else:
            # GTK < 4.12 takes only the data as bytes
            style_provider.load_from_data(css_data.encode())
        Gtk.StyleContext.add_provider_for_display(
            display,
            style_provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        GObject.type_register(PDFRenderer)
        GObject.signal_new('update_thumbnail', PDFRenderer, GObject.SignalFlags.RUN_FIRST, None,
                           [GObject.TYPE_PYOBJECT, GObject.TYPE_PYOBJECT, GObject.TYPE_PYOBJECT,
                            GObject.TYPE_PYOBJECT, GObject.TYPE_BOOLEAN])
        self.set_unsaved(False)
        self.__create_actions()
        self.__create_menus()

        self.set_password(None)

        self.iv_cursor = IconviewCursor(self)
        self.iv_drag_select = IconviewDragSelect(self)
        self.iv_pan_view = IconviewPanView(self)

        if self.config.content_loss_warning():
            self.content_loss_warning()

    @staticmethod
    def get_os_version():
        """get the OS version"""
        os_type = platform.system()
        if os_type == 'Linux':
            return platform.freedesktop_os_release()["PRETTY_NAME"]
        elif os_type == 'Windows':
            realease, version = platform.win32_ver()[0:2]
            return realease + ' ' + version
        elif os_type == 'Darwin':  # macOS
            return str(platform.mac_ver())
        return str(platform.version())

    @staticmethod
    def get_platform():
        """get the platform"""
        os_type = platform.system()
        try:
            if os_type == 'Linux':
                return platform.freedesktop_os_release()["PRETTY_NAME"]
            elif os_type == 'Windows':
                return platform.platform()
            elif os_type == 'Darwin':
                return platform.platform()
        except Exception:
            # Ignore possible exception(s)
            return 'Unknown (error)'
        return 'Unknown'

    def do_command_line(self, command_line):
        options = command_line.get_options_dict()

        # Print PDF Arranger version and exit
        if options.contains("version"):
            print(APPNAME + "-" + VERSION)
            print("pikepdf-" + PIKEPDF_VERSION)
            print("libqpdf-" + LIBQPDF_VERSION)
            print("img2pdf-" + IMG2PDF_VERSION)
            print("Poppler-" + POPPLER_VERSION)
            print("Gtk-" + GTK_VERSION)
            print("Python-" + PYTHON_VERSION)
            print("OS-" + platform.platform())
            print("OS_Version-" + self.get_os_version())
            return 0

        self.activate()

        if options.lookup_value(GLib.OPTION_REMAINING):
            files = [Gio.File.new_for_commandline_arg(i)
                    for i in options.lookup_value(GLib.OPTION_REMAINING)]

            GObject.idle_add(self.add_files, files)

        return 0

    def add_files(self, files):
        """Add files passed as command line arguments."""
        a = PageAdder(self)
        for f in files:
            added = a.addpages(f.get_path())
            if not added:
                break

        a.commit(select_added=False, add_to_undomanager=True)
        self.set_password_from_input_files()

    @staticmethod
    def set_text_renderer_cell_height(iconview):
        """Update text renderer cell height on style update.

        Having a fixed height will improve speed.
        Cell height is: "number of rows" * "text height" + 2 * padding
        At start cell will have the height of 1 row + paddings.
        """
        cell_text_renderer = iconview.get_cells()[1]
        cell_text_renderer.set_fixed_size(-1, -1)
        paddy = cell_text_renderer.get_padding()[1]
        natural_height = cell_text_renderer.get_preferred_height(iconview)[1]
        text = cell_text_renderer.props.text
        height = 2 * (natural_height - paddy) if text is None else natural_height
        cell_text_renderer.set_fixed_size(-1, height)

    @staticmethod
    def set_cellrenderer_data(_column, cell, model, it, _data=None):
        cell.set_page(model.get_value(it, 0))

    def render(self):
        self.render_id = None
        if not self.sw.is_sensitive():
            return
        alive = self.quit_rendering()
        if alive:
            self.silent_render()
            return
        self.visible_range = self.get_visible_range2()
        columns_nr = self.iconview.get_columns()
        self.rendering_thread = PDFRenderer(self.model, self.pdfqueue,
                                            self.visible_range , columns_nr)
        self.rendering_thread.connect('update_thumbnail', self.update_thumbnail)
        self.rendering_thread.start()
        ctxt_id = self.status_bar2.get_context_id("rendering")
        self.status_bar2.push(ctxt_id, _('Rendering…'))

    def quit_rendering(self):
        """Quit rendering."""
        if self.rendering_thread is None:
            return False
        self.rendering_thread.quit = True
        # If thread is busy with page.render(cr) it might take some time for thread to quit.
        # Therefore set a timeout here so app continues to stay responsive.
        self.rendering_thread.join(timeout=0.15)
        return self.rendering_thread.is_alive()

    def silent_render(self):
        """Render when silent i.e. when no call for last 149ms.

        Improves app responsiveness by not calling render too frequently.
        """
        if self.render_id:
            GObject.source_remove(self.render_id)
        self.render_id = GObject.timeout_add(149, self.render)

    def render_lock(self):
        """Acquire/release a lock (before any add/delete/reorder)."""
        class __RenderLock:
            def __init__(self, app):
                self.app = app

            def _th(self):
                return self.app.rendering_thread

            def __enter__(self):
                if self._th():
                    self._th().model_lock.acquire()

            def __exit__(self, _exc_type, _exc_value, _traceback):
                if self._th() and self._th().model_lock.locked():
                    self._th().model_lock.release()
        return __RenderLock(self)

    def vscrollbar_value_changed(self, _vadjustment):
        """Render when vertical scrollbar value has changed."""
        self.silent_render()

    def window_realize_event(self, window):
        window.get_surface().connect('notify::state', self.window_configure_event)

    def window_configure_event(self, _window, _param=None):
        """Handle window size changes."""
        surface = self.window.get_surface()
        state = 0
        if isinstance(surface, Gdk.Toplevel):
            mask = (Gdk.ToplevelState.MAXIMIZED | Gdk.ToplevelState.FULLSCREEN |
                    Gdk.ToplevelState.TILED)
            state = int(surface.get_state() & mask)
        width = (self.window.get_default_size()[0], state)
        if self.window_width_old not in [0, width] and len(self.model) > 0:
            if self.set_iv_visible_id:
                GObject.source_remove(self.set_iv_visible_id)
            self.set_iv_visible_id = GObject.timeout_add(500, self.set_iconview_visible)
            self.iconview.set_visible(False)
        self.window_width_old = width
        if len(self.model) > 1: # Don't trigger extra render after first page is inserted
            self.silent_render()

    def set_iconview_visible(self):
        self.set_iv_visible_id = None
        if len(self.iconview.get_selected_items()) == 0:
            self.vadj_percent_handler(store=True)
        self.update_iconview_geometry()
        self.scroll_to_selection()
        self.sw.set_visible(False)
        self.sw.set_visible(True)
        GObject.idle_add(self.iconview.set_visible, True)
        self.iconview.grab_focus()
        self.silent_render()

    def set_save_file(self, file):
        if file != self.save_file:
            self.save_file = file
            self.set_unsaved(True)

    def set_unsaved(self, flag):
        self.is_unsaved = flag
        GObject.idle_add(self.retitle)

    def retitle(self):
        subtitle = None
        if self.save_file:
            subtitle, title = os.path.split(self.save_file)
        else:
            title = _('untitled')
        if self.is_unsaved:
            title += '*'

        all_files = set(os.path.splitext(doc.basename)[0] for doc in self.pdfqueue)
        all_files.discard('')
        if len(all_files) > 0:
            title += ' [' + ', '.join(sorted(all_files)) + ']'

        title += ' – ' + APPNAME
        self.set_title(title, subtitle)
        return False

    def update_thumbnail(self, _obj, ref, thumbnail, zoom, scale, is_preview):
        """Update thumbnail emitted from rendering thread."""
        if ref is None:
            # Rendering ended
            ctxt_id = self.status_bar2.get_context_id("rendering")
            self.status_bar2.remove_all(ctxt_id)
            malloc_trim()
            return
        path = ref.get_path()
        if path is None:
            # Page no longer exist
            return
        if (self.visible_range[0] <= path.get_indices()[0] <= self.visible_range[1] and
                zoom != self.zoom_scale):
            # Thumbnail is in the visible range but is not rendered for current zoom level
            self.silent_render()
            return
        page = self.model[path][0]
        if page.scale != scale:
            # Page scale was changed while page was rendered -> trash & rerender
            self.silent_render()
            return
        page.thumbnail = thumbnail
        page.resample = 1 / zoom
        if is_preview:
            page.preview = thumbnail
        self.redraw_cell(path)

    def redraw_cell(self, path):
        """Trigger a cell redraw by toggling selection."""
        if self.iconview.path_is_selected(path):
            self.iconview.unselect_path(path)
            self.iconview.select_path(path)
        else:
            self.iconview.select_path(path)
            self.iconview.unselect_path(path)

    def get_visible_range2(self, fraction=0.5):
        """Get range of items visible in window.

        A item is considered visible if more than fraction of item is visible.
        """
        vr = self.iconview.get_visible_range()
        if vr is None:
            return -1, -1
        first_ind = vr[0].get_indices()[0]
        last_ind = vr[1].get_indices()[0]
        if first_ind == last_ind:
            return first_ind, last_ind
        first_cell = self.iconview.get_cell_rect(vr[0])[1]
        last_cell = self.iconview.get_cell_rect(vr[1])[1]
        sw_height = self.sw.get_allocated_height()
        if first_cell.y + first_cell.height * (1 - fraction) < 0:
            columns_nr = self.iconview.get_columns()
            first_ind = min(first_ind + columns_nr, len(self.model) - 1)
        if last_cell.y + last_cell.height * fraction > sw_height:
            last_item_col = self.iconview.get_item_column(vr[1])
            last_ind = max(last_ind - last_item_col - 1, 0)
        return min(first_ind, last_ind), max(first_ind, last_ind)

    def hide_horizontal_scrollbar(self):
        """Hide horizontal scrollbar when not needed."""
        sw_hadj = self.sw.get_hadjustment()
        hscrollbar = self.sw.get_hscrollbar()
        hscrollbar.set_visible(sw_hadj.get_upper() > self.sw.get_allocated_width())

    def update_iconview_geometry(self):
        """Set iconview cell size, margins, number of columns and spacing."""
        if len(self.model) > 0:
            item_width = max(row[0].width_in_pixel() for row in self.model)
            item_padding = self.iconview.get_item_padding()
            cellthmb_xpad, cellthmb_ypad = self.cellthmb.get_padding()
            border_and_shadow = 7  # 2*th1+th2 set in iconview.py
            # cell width min limit 50 is set in gtkiconview.c
            cell_width = max(item_width + 2 * cellthmb_xpad + border_and_shadow, 50)
            cell_height = -1
            if self.zoom_fit:
                item_height = max(row[0].height_in_pixel() for row in self.model)
                cell_height = item_height + 2 * cellthmb_ypad + border_and_shadow
            self.cellthmb.set_fixed_size(cell_width, cell_height)
            padded_cell_width = cell_width + 2 * item_padding
            min_col_spacing = 5
            min_margin = 11
            iw_width = self.sw.get_allocation().width
            # 2 * min_margin + col_num * padded_cell_width
            #  + min_col_spacing * (col_num+1) = iw_width
            col_num = (iw_width - 2 * min_margin - min_col_spacing) //\
                      (padded_cell_width + min_col_spacing)
            if self.zoom_fit and self.fit_one_page:
                col_num = 1
            spacing = (iw_width - col_num * padded_cell_width - 2 * min_margin) // (col_num + 1)
            margin = (iw_width - col_num * (padded_cell_width + spacing) + spacing) // 2
            if col_num == 0:
                col_num = 1
                margin = 6
            self.iconview.set_columns(col_num)
            self.iconview.set_column_spacing(spacing)
            self.iconview.set_margin(margin)

    def vadj_percent_handler(self, store=False, restore=False):
        """Store, restore or return vertical adjustment percent value."""
        sw_vadj = self.sw.get_vadjustment()
        lower_limit = sw_vadj.get_lower()
        upper_limit = sw_vadj.get_upper()
        page_size = sw_vadj.get_page_size()
        sw_vpos = sw_vadj.get_value()
        vadj_range = max(1, upper_limit - lower_limit - page_size)
        vadj_percent = (sw_vpos - lower_limit) / vadj_range
        if not store and not restore:
            return vadj_percent
        if store and self.vadj_percent is None:
            self.vadj_percent = vadj_percent
        if restore and self.vadj_percent is not None:
            sw_vadj.set_value(self.vadj_percent * vadj_range + lower_limit)
            self.vadj_percent = None
        return None

    def iv_size_allocate(self, _iconview, _width, _height):
        self.hide_horizontal_scrollbar()
        self.set_adjustment_limits()
        if self.vadj_percent is not None and not self.zoom_fit:
            self.vadj_percent_handler(restore=True)
        if self.scroll_path:
            GObject.idle_add(self.scroll_to_path2, self.scroll_path)
            self.scroll_path = None

    def set_adjustment_limits(self):
        hadjustment = self.sw.get_hadjustment()
        vadjustment = self.sw.get_vadjustment()
        if len(self.model) == 0:
            # Hide scrollbars https://gitlab.gnome.org/GNOME/gtk/-/issues/4370 ?
            hadjustment.set_lower(0)
            hadjustment.set_upper(0)
            vadjustment.set_lower(0)
            vadjustment.set_upper(0)
        else:
            # Remove margins at top and bottom of iconview
            lower_limit = self.iconview.get_margin() - 6
            upper_limit = vadjustment.get_upper() - lower_limit
            vadjustment.set_lower(lower_limit)
            vadjustment.set_upper(upper_limit)
            if vadjustment.get_value() < lower_limit:
                vadjustment.set_value(lower_limit)

    def confirm_dialog(self, msg, action):
        """A dialog for confirmation of an action."""
        d = Gtk.MessageDialog(transient_for=self.window, message_type=Gtk.MessageType.WARNING,
                              buttons=Gtk.ButtonsType.NONE, text=msg)
        d.add_buttons(action, 1, _('_Cancel'), 2)
        response = dialog_run(d)
        d.destroy()
        return response == 1

    def save_changes_dialog(self, msg):
        """A dialog which ask if changes should be saved."""
        d = Gtk.MessageDialog(transient_for=self.window, message_type=Gtk.MessageType.WARNING,
                              buttons=Gtk.ButtonsType.NONE, text=msg, secondary_use_markup=True,
                              secondary_text=_("Your changes will be lost if you don’t save them."))
        d.add_buttons(_('Do_n’t Save'), 1, _('_Cancel'), 2, _('_Save'), 3)
        response = dialog_run(d)
        d.destroy()
        return response

    def on_action_close(self, _action, _param, _unknown):
        """Close all files and restore initial state."""
        if self.is_unsaved:
            if len(self.model) == 0:
                msg = _('Discard changes and close?')
                confirm = self.confirm_dialog(msg, action=_('_Close'))
                if not confirm:
                    return
            else:
                if self.save_file:
                    msg = _('Save changes to “{}” before closing?')
                    msg = msg.format(os.path.basename(self.save_file))
                else:
                    msg = _('Save changes before closing?')
                response = self.save_changes_dialog(msg)
                if response == 3:
                    self.post_action = 'CLEAR_DATA'
                    self.save_or_choose()
                    return
                elif response != 1:
                    return
        self.clear_data()

    def clear_data(self):
        self.iconview.unselect_all()
        with self.render_lock():
            self.model.clear()
        self.pdfqueue.clear()
        self.metadata = {}
        self.undomanager.clear()
        self.set_save_file(None)
        self.export_file = None
        self.set_unsaved(False)
        self.update_statusbar()
        self.set_password(None)
        malloc_trim()

    def on_quit(self, _action, _param=None, _unknown=None):
        if self.disable_quit:
            return Gdk.EVENT_STOP
        elif self.is_unsaved:
            if len(self.model) == 0:
                msg = _('Discard changes and quit?')
                confirm = self.confirm_dialog(msg, action=_('_Quit'))
                if not confirm:
                    return Gdk.EVENT_STOP
            else:
                if self.save_file:
                    msg = _('Save changes to “{}” before quitting?')
                    msg = msg.format(os.path.basename(self.save_file))
                else:
                    msg = _('Save changes before quitting?')
                response = self.save_changes_dialog(msg)
                if response == 3:
                    self.post_action = 'CLOSE_APPLICATION'
                    self.save_or_choose()
                    return Gdk.EVENT_STOP
                elif response != 1:
                    return Gdk.EVENT_STOP
        self.close_application()
        return Gdk.EVENT_STOP

    def close_application(self, _widget=None, _event=None, _data=None):
        """Termination"""
        self.quit_flag.set()
        if self.rendering_thread:
            self.rendering_thread.quit = True
            self.rendering_thread.join()
            self.rendering_thread.pdfqueue = []

        if self.export_process:
            self.export_process.join(timeout=2)
            if self.export_process.is_alive():
                self.export_process.terminate()
                self.export_process.join()

        # Prevent gtk errors when closing with everything selected
        self.iconview.unselect_all()
        self.iconview.get_model().clear()

        # Release Poppler.Document instances to unlock all temporary files
        self.pdfqueue.clear()
        gc.collect()
        if self.config.save_window_geometry():
            self.config.set_window_size(self.window.get_default_size())
            self.config.set_maximized(self.window.is_maximized())
            self.config.set_zoom_level(round(self.zoom_level))
        self.config.save()
        if os.path.isdir(self.tmp_dir):
            shutil.rmtree(self.tmp_dir)
        self.quit()

    @staticmethod
    def get_cnt_filename(f, need_cnt=False):
        """Get a filename where the value at end is incremented by 1."""
        shortname, ext = os.path.splitext(f)
        cnt = ""
        for char in reversed(shortname):
            if char.isdigit():
                cnt = char + cnt
            else:
                break
        if cnt != "":
            name_part = shortname[:-len(cnt)]
            cnt_part = str(int(cnt) + 1).zfill(len(cnt))
            f = name_part + cnt_part + ext
        elif need_cnt:
            f = shortname + "-002" + ext
        return f

    def _export_chooser(self, title, page_count):
        """Only multi-file PDF exports need a page group size."""
        if page_count <= 1:
            chooser = Gtk.FileChooserNative.new(title=title, parent=self.window,
                                                action=Gtk.FileChooserAction.SAVE,
                                                accept_label=_("_Save"), cancel_label=_("_Cancel"))
            return chooser, None

        # Native file pickers and portals do not all support extra widgets.
        chooser = Gtk.FileChooserDialog(title=title, transient_for=self.window, modal=True,
                                        action=Gtk.FileChooserAction.SAVE)
        chooser.add_buttons(_("_Cancel"), Gtk.ResponseType.CANCEL, _("_Save"), Gtk.ResponseType.ACCEPT)
        chooser.set_default_response(Gtk.ResponseType.ACCEPT)
        group_size = Gtk.SpinButton.new_with_range(1, page_count, 1)
        group_size.set_activates_default(True)
        label = Gtk.Label.new_with_mnemonic(_("_Pages per file"))
        label.set_mnemonic_widget(group_size)
        box = Gtk.Box(spacing=6, margin_start=12, margin_end=12, margin_bottom=6)
        box.append(label)
        box.append(group_size)
        chooser.get_content_area().append(box)
        return chooser, group_size

    def choose_export_pdf_name(self, exportmode):
        """Handles choosing a name for exporting """
        title = _('Save As…') if exportmode == 'ALL_TO_SINGLE' else _('Export…')

        page_count = 0
        if exportmode == 'ALL_TO_MULTIPLE':
            page_count = len(self.model)
        elif exportmode == 'SELECTED_TO_MULTIPLE':
            page_count = len(self.iconview.get_selected_items())
        chooser, group_size = self._export_chooser(title, page_count)
        if len(self.pdfqueue) > 0:
            f = self.save_file or self.pdfqueue[0].filename
            f_dir, basename = os.path.split(f)
            tempdir = f_dir.startswith(tempfile.gettempdir()) and f_dir.endswith(DOMAIN)
            if exportmode == 'ALL_TO_SINGLE':
                if f.endswith(".pdf") and not tempdir:
                    chooser.set_current_folder(Gio.File.new_for_path(f_dir))
                    chooser.set_current_name(basename)
            else:
                shortname, _ext = os.path.splitext(basename)
                if self.export_file is None and tempdir:
                    shortname = ""
                f = self.export_file or shortname + "-000"
                if exportmode == 'SELECTED_TO_PNG':
                    ext = '.png'
                elif exportmode == 'SELECTED_TO_JPG':
                    ext = '.jpg'
                else:
                    ext = '.pdf'
                f += ext
                f = self.get_cnt_filename(f)
                chooser.set_current_name(f)  # Set name to new file
                chooser.set_current_folder(Gio.File.new_for_path(self.export_directory))
        if exportmode == 'SELECTED_TO_PNG':
            filter_list = self.__create_filters(['png', 'all'])
        elif exportmode == 'SELECTED_TO_JPG':
            filter_list = self.__create_filters(['jpeg', 'all'])
        else:
            filter_list = self.__create_filters(['pdf', 'all'])
        for f in filter_list[1:]:
            chooser.add_filter(f)

        response = dialog_run(chooser)
        selected = chooser.get_file()
        file_out = selected.get_path() if selected else None
        pages_per_file = None
        if group_size is not None and response == Gtk.ResponseType.ACCEPT:
            group_size.update()
            pages_per_file = group_size.get_value_as_int()
        chooser.destroy()
        if response == Gtk.ResponseType.ACCEPT and file_out:
            root, ext = os.path.splitext(file_out)
            if exportmode == 'SELECTED_TO_PNG' and ext.lower() != '.png':
                file_out += '.png'
            elif exportmode == 'SELECTED_TO_JPG' and ext.lower() not in ['.jpg', '.jpeg']:
                file_out += '.jpg'
            elif exportmode not in ['SELECTED_TO_PNG', 'SELECTED_TO_JPG'] and ext.lower() != '.pdf':
                file_out += '.pdf'
            files_out = [file_out]
            count = 1
            if pages_per_file is not None:
                count = exporter.output_file_count(page_count, pages_per_file)
            elif exportmode in ['SELECTED_TO_PNG', 'SELECTED_TO_JPG']:
                count = len(self.iconview.get_selected_items())
            for i in range(1, count):
                files_out.append(self.get_cnt_filename(files_out[-1], need_cnt=True))
                if os.path.exists(files_out[i]):
                    msg = (_('A file named "%s" already exists. Do you want to replace it?')
                           % os.path.split(files_out[i])[1])
                    if not self.confirm_dialog(msg, _("Replace")):
                        return
            self.save(exportmode, files_out, pages_per_file)
        else:
            self.post_action = None

    def open_dialog(self, title):
        chooser = Gtk.FileChooserNative.new(title=title,
                                        parent=self.window,
                                        action=Gtk.FileChooserAction.OPEN,
                                        accept_label=_("_Open"),
                                        cancel_label=_("_Cancel"))
        if self.import_directory is not None:
            chooser.set_current_folder(Gio.File.new_for_path(self.import_directory))
        chooser.set_select_multiple(True)
        file_type_list = ['all', 'pdf']
        if len(img2pdf_supported_img) > 0:
            file_type_list = ['all', 'img2pdf', 'pdf']
        filter_list = self.__create_filters(file_type_list)
        for f in filter_list:
            chooser.add_filter(f)

        return dialog_run(chooser), chooser

    @staticmethod
    def get_chooser_filenames(chooser):
        """Return the paths of the files selected in a file chooser"""
        return [f.get_path() for f in chooser.get_files()]

    def on_action_new(self, _action=None, _param=None, _unknown=None, filenames=None):
        """Start a new instance."""
        filenames = filenames or []
        if os.name == 'nt':
            args = [str(sys.executable)]
            for filename in filenames:
                args.append(filename)
            if sys.executable.find('python3.exe') != -1:
                args.insert(1, '-mpdfarranger')
            subprocess.Popen(args)
        else:
            app_info = self.desktop_app_info()
            if app_info is not None:
                launch_context = Gdk.Display.get_default().get_app_launch_context()
                launch_files = [Gio.File.new_for_path(filename) for filename in filenames]
                app_info.launch(launch_files, launch_context)
            else:
                args = [str(sys.executable), '-mpdfarranger']
                for filename in filenames:
                    args.append(filename)
                subprocess.Popen(args)

    def desktop_app_info(self):
        """Return the installed desktop entry of PDF Arranger if it starts this program.
        When PDF Arranger runs from a source tree or a virtual environment the desktop entry
        may start another (installed) version, so a new instance must not be started with it.
        """
        try:
            app_info = Gio.DesktopAppInfo.new("%s.desktop" % self.get_application_id())
        except TypeError:  # no desktop entry
            return None
        executable = shutil.which(app_info.get_executable())
        if executable is None or os.path.realpath(executable) != os.path.realpath(sys.argv[0]):
            return None
        return app_info

    def on_action_open(self, _action, _param, _unknown):
        """Open new file(s)."""
        response, chooser = self.open_dialog(_('Open…'))

        if response == Gtk.ResponseType.ACCEPT:
            if len(self.pdfqueue) > 0 or len(self.metadata) > 0:
                self.on_action_new(filenames=self.get_chooser_filenames(chooser))
            else:
                adder = PageAdder(self)
                filenames = self.get_chooser_filenames(chooser)
                filenames = reversed(filenames) if os.name == 'nt' else filenames
                for filename in filenames:
                    added = adder.addpages(filename)
                    if not added:
                        break
                adder.commit(select_added=False, add_to_undomanager=True)
                if self.password is None:
                    self.set_password_from_input_files()

        chooser.destroy()

    def on_action_save(self, _action, _param, _unknown):
        self.save_or_choose()

    def save_or_choose(self):
        """Saves to the previously exported file or shows the export dialog if
        there was none."""
        savemode = 'ALL_TO_SINGLE'
        if self.save_file:
            self.save(savemode, [self.save_file])
        else:
            self.choose_export_pdf_name(savemode)

    def on_action_save_as(self, _action, _param, _unknown):
        self.choose_export_pdf_name('ALL_TO_SINGLE')

    def save(self, exportmode, files_out, pages_per_file=None):
        """Saves to the specified file."""
        if exportmode in ['ALL_TO_SINGLE', 'ALL_TO_MULTIPLE']:
            pages = [row[0].duplicate(incl_thumbnail=False) for row in self.model]
        else:
            selection = reversed(self.iconview.get_selected_items())
            pages = [self.model[row][0].duplicate(incl_thumbnail=False) for row in selection]

        self.apply_hide_margins_on_pages(pages)

        if exportmode == 'ALL_TO_SINGLE':
            self.set_save_file(files_out[0])
        else:
            last = os.path.split(files_out[-1])[1]
            self.export_file = os.path.splitext(last)[0]
        self.export_directory = os.path.split(files_out[0])[0]

        files = [(pdf.copyname, pdf.password) for pdf in self.pdfqueue]
        export_msg = multiprocessing.Queue()
        args = files, pages, self.metadata, files_out, self.config
        if exportmode in [
            'SELECTED_TO_PNG', 'SELECTED_TO_JPG', 'SELECTED_TO_PDF_PNG', 'SELECTED_TO_PDF_JPG'
            ]:
            self.export_process = ImageExporter(*args, self.pdfqueue, exportmode, export_msg, export_password=self.password)
        else:
            args = *args, self.quit_flag
            kwargs = dict(export_msg=export_msg, output_password=self.password, pages_per_file=pages_per_file)
            self.export_process = multiprocessing.Process(target=exporter.export_process,
                                                          args=args, kwargs=kwargs)
        self.export_process.start()
        GObject.timeout_add(300, self.export_finished, exportmode, export_msg)
        self.set_export_state(True)

    def save_warning_dialog(self, msg):
        d = Gtk.MessageDialog(
            message_type=Gtk.MessageType.WARNING,
            transient_for=self.window,
            text=_("Saving produced some warnings"),
            secondary_text=_("Despite the warnings the document(s) should have no visible issues."),
            buttons=Gtk.ButtonsType.OK
            )
        sw = Gtk.ScrolledWindow(propagate_natural_height=True, max_content_height=150,
                                **margins(6))
        label = Gtk.Label(label=msg, wrap=True, xalign=0.0, selectable=True, **margins(6))
        sw.set_child(label)
        box_pack_start(d.get_content_area(), sw, False, False, 0)
        cb = Gtk.CheckButton(label=_("Don't show warnings when saving again."), **margins(6))
        box_pack_start(d.get_content_area(), cb, False, False, 0)
        dialog_run(d)
        self.config.set_show_save_warnings(not cb.get_active())
        d.destroy()

    def export_finished(self, exportmode, export_msg):
        """Check if export finished. Show any messages. Run any post action."""
        if self.export_process.is_alive():
            return True  # continue polling
        self.set_export_state(False)
        msg_type = None
        if not export_msg.empty():
            msg, msg_type = export_msg.get()
        if self.export_process.exitcode != 0:
            sf = _("Saving failed") + f" (Exit code: {self.export_process.exitcode})"
            msg = sf + "\n\n" + msg if msg_type == Gtk.MessageType.ERROR else sf
            msg_type = Gtk.MessageType.ERROR
        if exportmode == 'ALL_TO_SINGLE' and msg_type != Gtk.MessageType.ERROR:
            self.set_unsaved(False)
        if msg_type == Gtk.MessageType.ERROR:
            self.error_message_dialog(msg)
        elif msg_type == Gtk.MessageType.WARNING and self.config.show_save_warnings():
            self.save_warning_dialog(msg)
        if not self.is_unsaved:
            if self.post_action == 'CLEAR_DATA':
                self.clear_data()
            elif self.post_action == 'CLOSE_APPLICATION':
                self.close_application()
        self.post_action = None
        return False  # cancel timer

    def set_export_state(self, enable, message=_("Saving…")):
        """Enable/disable app export state.

        When enabled app is moveable, resizable and closeable but does not respond to other input.
        """
        if self.quit_flag.is_set():
            return
        self.sw.set_sensitive(not enable)
        self.main_menu.set_sensitive(not enable)
        self.disable_quit = enable
        for a in self.actions:
            self.window.lookup_action(a[0]).set_enabled(not enable)
        ctxt_id = self.status_bar2.get_context_id("saving")
        if enable:
            self.status_bar2.push(ctxt_id, message)
            cursor = 'wait'
            self.quit_rendering()
        else:
            self.status_bar2.remove_all(ctxt_id)
            cursor = 'default'
            self.window_focus_in_out_event()
            self.iv_selection_changed()
            self.silent_render()
            self.iconview.grab_focus()
        self.iconview.set_cursor_from_name(cursor)

    def choose_export_selection_pdf_name(self, _action, mode, _unknown):
        exportmodes = {0: 'ALL_TO_SINGLE',
                       1: 'ALL_TO_MULTIPLE',
                       2: 'SELECTED_TO_SINGLE',
                       3: 'SELECTED_TO_MULTIPLE',
                       4: 'SELECTED_TO_PNG',
                       5: 'SELECTED_TO_JPG',
                       6: 'SELECTED_TO_PDF_PNG',
                       7: 'SELECTED_TO_PDF_JPG'}
        exportmode = exportmodes[mode.get_int32()]
        if ImageExporter is None and mode.get_int32() in [4, 5, 6, 7]:
            msg = _("Img2pdf support missing.")
            self.error_message_dialog(msg)
            return
        self.choose_export_pdf_name(exportmode)

    def on_action_export_all(self, _action, _param, _unknown):
        self.choose_export_pdf_name('ALL_TO_MULTIPLE')

    def on_action_import(self, _action, _param, _unknown):
        """Import doc"""
        response, chooser = self.open_dialog(_('Import…'))

        if response == Gtk.ResponseType.ACCEPT:
            adder = PageAdder(self)
            filenames = self.get_chooser_filenames(chooser)
            filenames = reversed(filenames) if os.name == 'nt' else filenames
            load_password = (len(self.pdfqueue) == 0) and self.password is None
            for filename in filenames:
                added = adder.addpages(filename)
                if not added:
                    break
            adder.commit(select_added=False, add_to_undomanager=True)
            # Try to set a password from the input files if no pdf was already opened
            if load_password:
                self.set_password_from_input_files()
        chooser.destroy()

    def clear_selected(self, add_to_undomanager=True):
        """Removes the selected elements in the IconView"""
        if add_to_undomanager:
            self.undomanager.commit("Delete")
        model = self.iconview.get_model()
        selection = self.iconview.get_selected_items()
        selection.sort(reverse=True)
        self.set_unsaved(True)
        with self.render_lock():
            for path in selection:
                model.remove(model.get_iter(path))
        path = selection[-1]
        self.iconview.select_path(path)
        if not self.iconview.path_is_selected(path):
            if len(model) > 0:  # select the last row
                row = model[-1]
                path = row.path
                self.iconview.select_path(path)
        self.scroll_path = path
        self.update_iconview_geometry()
        self.iv_selection_changed()
        self.iconview.grab_focus()
        self.silent_render()
        self.update_max_zoom_level()
        malloc_trim()

    def scroll_to_path2(self, path):
        """scroll_to_path() with modifications.

        * Don't scroll to a oversized page that already is filling window
        * Scroll only vertically
        """
        cell = self.iconview.get_cell_rect(path)[1]
        if cell.y <= 0 and cell.y + cell.height >= self.sw.get_allocated_height():
            return
        sw_hadj = self.sw.get_hadjustment()
        sw_hpos = sw_hadj.get_value()
        self.iconview.scroll_to_path(path, False, 0, 0)
        sw_hadj.set_value(sw_hpos)

    def copy_pages(self, add_hash=True, deserialize=False):
        """Collect data from selected pages"""

        model = self.iconview.get_model()
        selection = self.iconview.get_selected_items()
        selection.sort(key=lambda x: x.get_indices()[0])

        data = []
        for path in selection:
            it = model.get_iter(path)
            data.append(model.get_value(it, 0).serialize())

        if data:
            if deserialize:
                return self.deserialize(data)
            data = '\n;\n'.join(data)
            if add_hash:
                h = hashlib.sha256(data.encode('utf-8')).hexdigest()
                data = h + '\n' + data
        return data

    def paste_pages(self, data, before, ref_to, select_added):
        """Paste pages to iconview"""

        pageadder = PageAdder(self)
        if ref_to:
            pageadder.move(ref_to, before)

        for d in data:
            added = pageadder.addpages(*d)
            if not added:
                break
        return pageadder.commit(select_added, add_to_undomanager=True)

    def paste_files(self, filepaths, before, ref_to):
        """Paste files to iconview."""
        pageadder = PageAdder(self)

        for filepath in filepaths:
            pageadder.move(ref_to, before)
            added = pageadder.addpages(filepath)
            if not added:
                break
        pageadder.commit(select_added=False, add_to_undomanager=True)

    def paste_pages_interleave(self, data, before, ref_to):
        """Paste pages or files interleved to iconview."""
        pageadder = PageAdder(self)
        model = self.iconview.get_model()
        scroll = len(model) > 0
        iter_to = None
        iref = ref_to.get_path().get_indices()[0] if ref_to else 0

        self.undomanager.commit("Paste")
        self.set_unsaved(True)

        for d in data:
            added = pageadder.addpages(*d)
            if not added:
                break

            pageadder.move(ref_to, before)
            pageadder.commit(select_added=False, add_to_undomanager=False)

            if ref_to:
                path = ref_to.get_path()
                iter_to = model.get_iter(path)
                iter_to = model.iter_next(iter_to)
                if not before:
                    iter_to = model.iter_next(iter_to)
            if iter_to:
                path = model.get_path(iter_to)
                ref_to = Gtk.TreeRowReference.new(model, path)
            else:
                ref_to = None

        if scroll:
            iscroll = iref if before else iref + 1
            scroll_path = Gtk.TreePath.new_from_indices([iscroll])
            self.iconview.scroll_to_path(scroll_path, False, 0, 0)

    def on_action_delete(self, _action, _parameter, _unknown):
        """Removes the selected elements in the IconView"""

        self.clear_selected()

    def on_action_cut(self, _action, _param, _unknown):
        """Cut selected pages to clipboard."""
        data = self.copy_pages()
        self.clipboard.set('pdfarranger-clipboard\n' + data)
        self.clear_selected()
        self.window.lookup_action("paste").set_enabled(True)

    def on_action_copy(self, _action, _param, _unknown):
        """Copy selected pages to clipboard."""
        data = self.copy_pages()
        self.clipboard.set('pdfarranger-clipboard\n' + data)
        self.window.lookup_action("paste").set_enabled(True)

    def on_action_paste(self, _action, mode, _unknown):
        """Paste pages, file paths or an image from clipboard."""
        data, data_is_filepaths = self.read_from_clipboard()
        if not data:
            return

        load_password = (len(self.pdfqueue) == 0) and self.password is None

        pastemodes = {0: 'AFTER', 1: 'BEFORE', 2: 'ODD', 3: 'EVEN', 4: 'OVERLAY', 5: 'UNDERLAY'}
        pastemode = pastemodes[mode.get_int32()]

        ref_to, before = self.set_paste_location(pastemode)

        if pastemode in ['AFTER', 'BEFORE']:
            if data_is_filepaths:
                self.paste_files(data, before, ref_to)
            else:
                self.paste_pages(data, before, ref_to, select_added=False)
        elif pastemode in ['ODD', 'EVEN']:
            if data_is_filepaths:
                # Generate data to send to paste_pages_interleave
                filepaths = []
                try:
                    for filepath in data:
                        filemime = mimetypes.guess_type(filepath, strict=False)[0]
                        if not filemime:
                            raise PDFDocError(filepath + ':\n' + _('Unknown file format'))
                        if filemime == 'application/pdf':
                            num_pages = exporter.num_pages(filepath)
                            if num_pages is None:
                                raise PDFDocError(filepath + ':\n' + _('PDF document is damaged'))
                            for page in range(1, num_pages + 1):
                                filepaths.append((filepath, page))
                        elif filemime.split('/')[0] == 'image':
                            filepaths.append((filepath, 1))
                        else:
                            raise PDFDocError(filepath + ':\n' + _('File is neither pdf nor image'))
                except PDFDocError as e:
                    print(e.message, file=sys.stderr)
                    self.error_message_dialog(e.message)
                    return
                data = filepaths
            self.paste_pages_interleave(data, before, ref_to)
            self.update_iconview_geometry()
            GObject.idle_add(self.retitle)
            self.iv_selection_changed()
            self.update_max_zoom_level()
            self.silent_render()
        elif pastemode in ['OVERLAY', 'UNDERLAY'] and not data_is_filepaths:
            selection = self.iconview.get_selected_items()
            self.paste_as_layer_dialog(data, selection, laypos=pastemode)
        # Try to set a password from the input files if no pdf was already opened
        if load_password:
            self.set_password_from_input_files()

    def convert_page_data_to_layerpage_lists(self, data, laypos):
        """Convert page data to lists of LayerPage objects

        data is copy-pasted pages in deserialized form.
        returns an array of LayerPage objects:
        [
          [page + layers from first page as LayerPages]
          ...
          [page + layers from last page as LayerPages]
        ]
        """
        lpage_lists = []
        pageadder = PageAdder(self)
        for filename, npage, _description, angle, scale, crop, hide, layerdata in data:
            d = [[filename, npage, angle, scale, laypos, crop, Sides()]] + layerdata
            lpage_list = pageadder.get_layerpages(d)
            if lpage_list is None:
                # OSError in PageAdder.get_pdfdoc()
                return None
            self.apply_hide_margins_on_layerpages(lpage_list, hide)
            lpage_lists.append(lpage_list)
        return lpage_lists

    def paste_as_layer_dialog(self, data, destination, laypos):
        lpage_lists = self.convert_page_data_to_layerpage_lists(data, laypos)
        if lpage_lists is None or len(destination) == 0:
            return
        dpage = self.model[destination[-1]][0]
        lpage_list = lpage_lists[0]
        a = self.window, dpage, lpage_list, self.model, self.pdfqueue, laypos, self.layer_pos
        result = pageutils.PastePageLayerDialog(*a).get_offset_and_rescale()
        if result is None:
            # Dialog canceled
            return
        offset_xy, rescale = result
        self.layer_pos = offset_xy
        self.undomanager.commit("Add Layer")
        self.set_unsaved(True)
        self.paste_as_layer(data, destination, laypos, offset_xy, rescale)

    def paste_as_layer(self, data, destination, laypos, offset_xy, rescale=1):
        lpage_lists = self.convert_page_data_to_layerpage_lists(data, laypos)
        if lpage_lists is None:
            return

        off_x, off_y = offset_xy  # Fraction of the page size difference at left & top
        for num, row in enumerate(reversed(destination)):
            dpage = self.model[row][0]
            layerpage_list = lpage_lists[num % len(lpage_lists)]

            # The "main" pasted page
            lp0 = layerpage_list[0].duplicate()
            lp0.scale *= rescale
            dwidth, dheight = dpage.size[0] * dpage.scale, dpage.size[1] * dpage.scale
            scalex = (dpage.width_in_points() - lp0.width_in_points()) / dwidth
            scaley = (dpage.height_in_points() - lp0.height_in_points()) / dheight
            left = dpage.crop.left + off_x * scalex
            top = dpage.crop.top + off_y * scaley
            lp0.offset = Sides(left=left,
                               right=1 - left - lp0.width_in_points() / dwidth,
                               top=top,
                               bottom=1 - top - lp0.height_in_points() / dheight)
            if self.pdfqueue[lp0.nfile - 1].blank_size is None:
                # Add "main" pasted page if it is not blank
                dpage.layerpages.append(lp0)

            # Add layers from the pasted page
            nfirst = len(dpage.layerpages) - 1
            scalex = (lp0.size[0] * lp0.scale) / (dpage.size[0] * dpage.scale)
            scaley = (lp0.size[1] * lp0.scale) / (dpage.size[1] * dpage.scale)
            sm1 = Sides(scalex, scalex, scaley, scaley)
            for lp in layerpage_list[1:]:
                lp = lp.duplicate()
                lp.scale *= rescale
                scalex = (lp0.size[0] * lp0.scale) / (lp.size[0] * lp.scale)
                scaley = (lp0.size[1] * lp0.scale) / (lp.size[1] * lp.scale)
                sm2 = Sides(scalex, scalex, scaley, scaley)
                # Crop layer area outside of the old parent mediabox
                outside = Sides(*(max(0, lp0.crop[i] - lp.offset[i]) for i in range(4)))
                lp.crop += outside * sm2
                lp.offset += outside

                # Recalculate the offset relative to the new destination page
                lp.offset = lp0.offset + (lp.offset - lp0.crop) * sm1
                if lp.crop.left + lp.crop.right > 1 or lp.crop.top + lp.crop.bottom > 1:
                    # The layer is outside of the visible area
                    continue
                # Mark as OVERLAY or UNDERLAY and add the layer at right place in stack
                if lp.laypos != laypos:
                    lp.laypos = laypos
                    dpage.layerpages.insert(nfirst, lp)
                else:
                    dpage.layerpages.append(lp)

            dpage.resample = -1
        self.silent_render()

    def is_paste_layer_available(self, selection):
        return len(selection) > 0

    def read_from_clipboard(self):
        """Read and pre-process data from clipboard.

        If an image is found it is stored as a temporary png file.
        If id "pdfarranger-clipboard" is found pages is expected to be in clipboard, else file paths.
        """
        if len(img2pdf_supported_img) > 0 and self.clipboard_has(Gdk.Texture):
            data_is_filepaths = True
            image = wait_async(lambda c, cb: self.clipboard.read_texture_async(c, cb),
                               lambda c, r: c.read_texture_finish(r))
            if image is None:
                data = ''
            else:
                fd, filename = tempfile.mkstemp(suffix=".png", dir=self.tmp_dir)
                os.close(fd)
                image.save_to_png(filename)
                data = [filename]
        else:
            data = wait_async(lambda c, cb: self.clipboard.read_text_async(c, cb),
                              lambda c, r: c.read_text_finish(r))
            if not data:
                data = ''

            data_is_filepaths = False
            if data.startswith('pdfarranger-clipboard\n'):
                data = data.replace('pdfarranger-clipboard\n', '', 1)
                try:
                    copy_hash = data[:data.index('\n')]
                except ValueError:
                    copy_hash = None
                else:
                    data = data.replace(copy_hash + '\n', '', 1)
                    paste_hash = hashlib.sha256(data.encode('utf-8')).hexdigest()
                if copy_hash is not None and copy_hash == paste_hash:
                    data = self.deserialize(data.split('\n;\n'))
                    if not all(os.path.isfile(d[0]) for d in data):
                        data = []
                else:
                    data = []
                if len(data) == 0:
                    message = _("Pasted data not valid. Aborting paste.")
                    self.error_message_dialog(message)
            else:
                data_is_filepaths = True
                if os.name == 'posix' and data.startswith('x-special/nautilus-clipboard\ncopy'):
                    data = data.replace('x-special/nautilus-clipboard\ncopy', '', 1)
                rows = data.split('\n')
                rows = filter(None, rows)
                data = []
                for row in rows:
                    if os.name == 'posix' and row.startswith('file:///'):  # Dolphin, Nautilus
                        row = get_file_path_from_uri(row)
                    elif os.name == 'nt' and row.startswith('"') and row.endswith('"'):
                        row = row[1:-1]
                    if os.path.isfile(row):
                        data.append(row)
                    else:
                        data = []
                        break

        return data, data_is_filepaths

    def clipboard_has(self, gtype):
        """Check if the clipboard content can be provided as gtype"""
        formats = self.clipboard.get_formats().union_deserialize_gtypes()
        gtype = getattr(gtype, '__gtype__', gtype)
        return any(t.is_a(gtype) for t in formats.get_gtypes())

    @staticmethod
    def deserialize(data):
        """Deserialize data from copy & paste or drag & drop operation."""
        d = []
        while data:
            tmp = data.pop(0).split('///')
            filename = tmp[0]
            npage = int(tmp[1])
            if len(tmp) < 3:  # Only when paste files interleaved
                d.append((filename, npage))
            else:
                description = tmp[2]
                angle = int(tmp[3])
                scale = float(tmp[4])
                crop = [float(side) for side in tmp[5:9]]
                hide = [float(side) for side in tmp[9:13]]
                layerdata = []
                i = 13
                while i < len(tmp):  # If page has overlay/underlay
                    lfilename = tmp[i]
                    lnpage = int(tmp[i + 1])
                    langle = int(tmp[i + 2])
                    lscale = float(tmp[i + 3])
                    laypos = tmp[i + 4]
                    lcrop = [float(side) for side in tmp[i + 5:i + 9]]
                    loffset = [float(offs) for offs in tmp[i + 9:i + 13]]
                    layerdata.append([lfilename, lnpage, langle, lscale, laypos, lcrop, loffset])
                    i += 13
                d.append((filename, npage, description, angle, scale, crop, hide, layerdata))
        return d

    def set_paste_location(self, pastemode):
        """Sets reference where pages should be pasted and if before or after that."""
        model = self.iconview.get_model()

        selection = self.iconview.get_selected_items()
        selection.sort(key=lambda x: x.get_indices()[0])
        if len(model) == 0:
            before = True
            ref_to = None
        elif pastemode == 'AFTER':
            last_row = model[-1]
            before = False
            if len(selection) == 0 or selection[-1] == last_row.path:
                ref_to = None
            else:
                ref_to = Gtk.TreeRowReference.new(model, selection[-1])
        else:
            if pastemode == 'EVEN':
                before = False
            else:  # BEFORE or ODD
                before = True
            if len(selection) == 0:
                ref_to = Gtk.TreeRowReference.new(model, Gtk.TreePath(0))
            else:
                ref_to = Gtk.TreeRowReference.new(model, selection[0])
        return ref_to, before

    def get_nimages_in_page(self, page):
        """Return number of images in page, including in overlays/underlays."""
        nimages = 0
        page_list = [page] + [lp for lp in page.layerpages]
        for p in page_list:
            poppler_page = self.pdfqueue[p.nfile - 1].get_page(p.npage - 1)
            imaps = poppler_page.get_image_mapping()
            nimages += len(imaps)
        return nimages

    def get_images_in_page(self, page):
        """Return list of all images in page, including in overlays/underlays."""
        images = []
        page_list = [page] + [lp for lp in page.layerpages]
        for p in page_list:
            poppler_page = self.pdfqueue[p.nfile - 1].get_page(p.npage - 1)
            imaps = poppler_page.get_image_mapping()
            for imap in imaps:
                image = poppler_page.get_image(imap.image_id)
                if image is not None:
                    w, h = image.get_width(), image.get_height()
                    # img2pdf.py: dpi = 96, pt = 1/72″, min pt = 3, max pt = 14400
                    # -> (96 / 72) * 14400 = 19200
                    # -> (96 / 72) * 3 = 4
                    if 19200 >= w >= 4 and 19200 >= h >= 4:
                        images.append(image)
        return images

    def get_text_in_page(self, page):
        """Return all text in page, including in overlays/underlays."""
        text = ""
        page_list = [page] + [lp for lp in page.layerpages]
        for p in page_list:
            poppler_page = self.pdfqueue[p.nfile - 1].get_page(p.npage - 1)
            text += poppler_page.get_text() + "\n"
        return text[:-1]

    def on_action_extract(self, _action, option, _unknown):
        """Copy image or text in selected page to clipboard."""
        s = self.iconview.get_selected_items()
        page = self.model[s[-1]][0]
        if option.get_int32() == 0:  # Image
            nimages = self.get_nimages_in_page(page)
            if nimages == 0:
                return
            if nimages > 1:
                d = Gtk.MessageDialog(
                    transient_for=self.window,
                    text=_('The page has several images. Use "Explode into Images" first."'),
                    buttons=Gtk.ButtonsType.OK
                    )
                dialog_run(d)
                d.destroy()
                return
            im = self.get_images_in_page(page)
            if len(im) == 0:
                return
            pixbuf = Gdk.pixbuf_get_from_surface(im[0], 0, 0, im[0].get_width(), im[0].get_height())
            if pixbuf is not None:
                self.clipboard.set(Gdk.Texture.new_for_pixbuf(pixbuf))
        elif option.get_int32() == 1:  # Text
            text = self.get_text_in_page(page)
            self.clipboard.set(text)

    @staticmethod
    def process_pending_events():
        context = GLib.MainContext.default()
        while context.pending():
            context.iteration(False)

    def on_action_explode_into_images(self, _action, _param, _unknown):
        """Add all images in selected pages as new pages."""
        if len(img2pdf_supported_img) == 0:
            msg = _("Img2pdf missing.")
            self.error_message_dialog(msg)
            return
        self.set_export_state(True, _("Exploding into images…"))
        self.process_pending_events()
        s = self.iconview.get_selected_items()
        imgbufs = []
        for row in reversed(s):
            page = self.model[row][0]
            images = self.get_images_in_page(page)
            for im in images:
                pixbuf = Gdk.pixbuf_get_from_surface(im, 0, 0, im.get_width(), im.get_height())
                success, imgbuf = pixbuf.save_to_bufferv('png')
                if success:
                    imgbufs.append(imgbuf)
        if len(imgbufs) > 0:
            pdf_file_name = _img_to_pdf(imgbufs, self.tmp_dir)
            ref_to, before = self.set_paste_location(pastemode='AFTER')
            self.paste_files([pdf_file_name], before, ref_to)
        self.set_export_state(False)

    def on_action_select(self, _action, option, _unknown):
        """Selects items according to selected option."""
        selectoptions = {0: 'ALL', 1: 'DESELECT', 2: 'ODD', 3: 'EVEN',
                         4: 'SAME_FILE', 5: 'SAME_FORMAT', 6:'INVERT', 7:'RANGE'}
        selectoption = selectoptions[option.get_int32()]
        model = self.iconview.get_model()
        if selectoption == 'ALL':
            self.iconview.select_all()
        elif selectoption == 'DESELECT':
            self.iconview.unselect_all()
        elif selectoption == 'ODD':
            for page_number, row in enumerate(model, start=1):
                if page_number % 2:
                    self.iconview.select_path(row.path)
                else:
                    self.iconview.unselect_path(row.path)
        elif selectoption == 'EVEN':
            for page_number, row in enumerate(model, start=1):
                if page_number % 2:
                    self.iconview.unselect_path(row.path)
                else:
                    self.iconview.select_path(row.path)
        elif selectoption == 'SAME_FILE':
            selection = self.iconview.get_selected_items()
            copynames = set(model[row][0].copyname for row in selection)
            for page_number, row in enumerate(model):
                if model[page_number][0].copyname in copynames:
                    self.iconview.select_path(row.path)
        elif selectoption == 'SAME_FORMAT':
            selection = self.iconview.get_selected_items()
            formats = set(model[row][0].size_in_points() for row in selection)
            # Chop digits to detect same page format on rotated cropped pages
            formats = [(round(w, 8), round(h, 8)) for (w, h) in formats]
            for row in model:
                page = model[row.path][0]
                w, h = page.size_in_points()
                if (round(w, 8), round(h, 8)) in formats:
                    self.iconview.select_path(row.path)
        elif selectoption == 'INVERT':
            for row in model:
                if self.iconview.path_is_selected(row.path):
                    self.iconview.unselect_path(row.path)
                else:
                    self.iconview.select_path(row.path)
        elif selectoption == 'RANGE':
            self.range_select_dialog()
        self.iv_selection_changed()

    def iv_drag_prepare(self, _drag_source, x, y):
        """Provide the selected pages as content of a drag and drop operation."""
        path = self.iconview.get_path_at_pos(*widget_to_bin_coords(self.iconview, x, y))
        if path is None or not self.iconview.path_is_selected(path):
            return None
        self.target_is_intern = False
        selection = self.iconview.get_selected_items()
        selection.sort(key=lambda x: x.get_indices()[0])
        self.drag_indices = [str(path[0]) for path in selection]
        self.drag_icon_path = path
        data = self.copy_pages(add_hash=False)
        return Gdk.ContentProvider.new_for_bytes(self.MODEL_ROW_EXTERN,
                                                 GLib.Bytes.new(data.encode()))

    def iv_drag_begin(self, drag_source, _drag):
        """A drag and drop operation started."""
        self.pressed_button = None
        icon = self.create_drag_icon(self.drag_icon_path, len(self.drag_indices or []))
        if icon is not None:
            # Below right of the pointer so that the drag cursor is not hidden
            drag_source.set_icon(icon, icon.get_intrinsic_width() // 2, icon.get_intrinsic_height() // 2)

    def create_drag_icon(self, path, count, size=48):
        """A small thumbnail of the dragged page, with a second sheet behind it when several
        pages are dragged. The GTK 3 version used the gtk-dnd and gtk-dnd-multiple icons, GTK 4
        has no such icons and shows a generic file icon from the icon theme (if any)."""
        page = self.model[path][0] if path is not None else None
        if page is None or page.thumbnail is None:
            return None
        tw, th = page.thumbnail.get_width(), page.thumbnail.get_height()
        scale = size / max(tw, th)
        w, h = (th, tw) if page.angle in (90, 270) else (tw, th)
        w, h = max(1, round(w * scale)), max(1, round(h * scale))
        offset = 5 if count > 1 else 0
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, w + offset + 2, h + offset + 2)
        cr = cairo.Context(surface)
        cr.set_line_width(1)
        if offset:
            # The sheet behind
            cr.rectangle(offset + .5, .5, w + 1, h + 1)
            cr.set_source_rgb(1, 1, 1)
            cr.fill_preserve()
            cr.set_source_rgb(.3, .3, .3)
            cr.stroke()
        cr.rectangle(.5, offset + .5, w + 1, h + 1)
        cr.set_source_rgb(1, 1, 1)
        cr.fill()
        cr.save()
        cr.translate(1 + w / 2, offset + 1 + h / 2)
        cr.rotate(page.angle * pi / 180)
        cr.scale(scale, scale)
        cr.set_source_surface(page.thumbnail, -tw / 2, -th / 2)
        cr.paint()
        cr.restore()
        cr.rectangle(.5, offset + .5, w + 1, h + 1)
        cr.set_source_rgb(0, 0, 0)
        cr.stroke()
        surface.flush()
        if sys.byteorder == 'little':
            memory_format = Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED
        else:
            memory_format = Gdk.MemoryFormat.A8R8G8B8_PREMULTIPLIED
        return Gdk.MemoryTexture.new(surface.get_width(), surface.get_height(), memory_format,
                                     GLib.Bytes.new(bytes(surface.get_data())),
                                     surface.get_stride())

    def iv_drag_cancel_nt(self, _drag_source, _drag, _reason):
        """A drag and drop operation was cancelled (Windows only).

        On Windows GTK animates the drag icon back to where the drag started when a drag
        is cancelled, but never hides it afterwards. This happens for example when the
        button is released just after the drag icon appeared. The icon then stays on the
        screen. Report the cancel as handled, so that GTK hides the icon at once.
        """
        self.drag_cancelled = True
        return True

    def iv_drag_end(self, _drag_source, _drag, delete_data):
        """A drag and drop operation ended."""
        self.iv_dnd_leave_end()
        # A cancel reported as handled by iv_drag_cancel_nt() can have delete_data set
        if delete_data and not self.drag_cancelled:
            self.iv_dnd_data_delete()
        self.drag_cancelled = False
        self.drag_indices = None

    @staticmethod
    def _is_noop_move(data, ref_to, before):
        """Check if a move would not change page order."""
        indices = sorted(int(p) for p in data)
        target_idx = ref_to.get_path().get_indices()[0]
        insert_pos = target_idx if before else target_idx + 1
        continuous = len(indices) == indices[-1] - indices[0] + 1
        return continuous and indices[0] <= insert_pos <= indices[-1] + 1

    def iv_dnd_drop(self, _drop_target, drop, _x, _y):
        """Handles a drop in the iconview"""
        self.iv_dnd_leave_end()
        formats = drop.get_formats()
        if formats.contain_mime_type(self.MODEL_ROW_EXTERN):
            if drop.get_drag() is not None and self.drag_indices is not None:
                # Pages from this pdfarranger instance
                self.target_is_intern = True
                action = self.iv_dnd_received_data('MODEL_ROW_INTERN', self.drag_indices,
                                                   drop.get_actions())
                drop.finish(action)
            else:
                drop.read_async([self.MODEL_ROW_EXTERN], GLib.PRIORITY_DEFAULT, None,
                                self.iv_dnd_read_ready)
        else:
            drop.read_value_async(Gdk.FileList, GLib.PRIORITY_DEFAULT, None,
                                  self.sw_dnd_read_ready)
        return True

    def iv_dnd_read_ready(self, drop, result):
        """Pages from an other pdfarranger instance can be read"""
        try:
            stream = drop.read_finish(result)[0]
        except GLib.Error:
            drop.finish(0)
            return
        output = Gio.MemoryOutputStream.new_resizable()
        flags = Gio.OutputStreamSpliceFlags.CLOSE_SOURCE | Gio.OutputStreamSpliceFlags.CLOSE_TARGET
        output.splice_async(stream, flags, GLib.PRIORITY_DEFAULT, None,
                            self.iv_dnd_splice_ready, drop)

    def iv_dnd_splice_ready(self, output, result, drop):
        try:
            output.splice_finish(result)
            data = output.steal_as_bytes().get_data().decode().split('\n;\n')
        except GLib.Error:
            drop.finish(0)
            return
        action = self.iv_dnd_received_data('MODEL_ROW_EXTERN', data, drop.get_actions())
        drop.finish(action)

    def iv_dnd_received_data(self, target, data, actions):
        """Handles received data by drag and drop in iconview

        Return the drag and drop action which was performed.
        """
        model = self.iconview.get_model()
        if not data:
            return 0
        load_password = (len(self.pdfqueue) == 0) and self.password is None
        if self.drag_path and len(model) > 0:
            ref_to = Gtk.TreeRowReference.new(model, self.drag_path)
        else:
            ref_to = None
        if self.iconview.get_direction() == Gtk.TextDirection.LTR:
            before = self.drag_pos == Gtk.IconViewDropPosition.DROP_LEFT
        else:
            before = self.drag_pos == Gtk.IconViewDropPosition.DROP_RIGHT
        move = self.drag_action_is_move(actions)
        action = Gdk.DragAction.MOVE if move else Gdk.DragAction.COPY
        if target == 'MODEL_ROW_INTERN':
            if move and ref_to and self._is_noop_move(data, ref_to, before):
                return action
            self.undomanager.commit("Move" if move else "Copy")
            self.set_unsaved(True)
            data.sort(key=int, reverse=not before)
            ref_from_list = [Gtk.TreeRowReference.new(model, Gtk.TreePath(int(p)))
                             for p in data]
            iter_to = self.model.get_iter(ref_to.get_path())
            with self.render_lock():
                for ref_from in ref_from_list:
                    iterator = model.get_iter(ref_from.get_path())
                    page = model.get_value(iterator, 0).duplicate()
                    if before:
                        it = model.insert_before(iter_to, [page, page.description])
                    else:
                        it = model.insert_after(iter_to, [page, page.description])
                    path = model.get_path(it)
                    self.iconview.select_path(path)
                if move:
                    for ref_from in ref_from_list:
                        model.remove(model.get_iter(ref_from.get_path()))
            self.iv_selection_changed()
            GObject.idle_add(self.render)

        elif target == 'MODEL_ROW_EXTERN':
            data = self.deserialize(data)
            changed = self.paste_pages(data, before, ref_to, select_added=True)
            if not changed:
                action = Gdk.DragAction.COPY

        if load_password:
            self.set_password_from_input_files()
        return action

    def iv_dnd_data_delete(self):
        """Delete pages from a pdfarranger instance after they have
        been moved to another instance."""
        if self.target_is_intern:
            return
        selection = self.iconview.get_selected_items()
        self.undomanager.commit("Move")
        self.set_unsaved(True)
        model = self.iconview.get_model()
        ref_del_list = [Gtk.TreeRowReference.new(model, path) for path in selection]
        with self.render_lock():
            for ref_del in ref_del_list:
                path = ref_del.get_path()
                model.remove(model.get_iter(path))
        self.iv_selection_changed()
        self.update_iconview_geometry()
        GObject.idle_add(self.render)
        malloc_trim()

    @staticmethod
    def drag_action_is_move(actions):
        """Select move or copy dragAction"""
        drag_move_posix = os.name == 'posix' and actions & Gdk.DragAction.MOVE
        drag_move_nt = os.name == 'nt' and not is_ctrl_pressed()
        return bool(drag_move_posix or drag_move_nt)

    def iv_dnd_motion(self, _drop_target, drop, x, y):
        """Handles drag motion: autoscroll, select move or copy, select drag cursor location."""
        iconview = self.iconview
        # Block dnd when a modal dialog is open
        for w in Gtk.Window.list_toplevels():
            if w.get_visible() and isinstance(w, Gtk.Dialog):
                return 0

        x, y = widget_to_bin_coords(iconview, x, y)

        # Auto-scroll when drag up/down
        self.iv_autoscroll(x, y, autoscroll_area=40)

        # Select move or copy dragAction
        if self.drag_action_is_move(drop.get_actions()):
            action = Gdk.DragAction.MOVE
        elif drop.get_display().__gtype__.name == 'GdkWaylandDisplay':
            # On Wayland the compositor picks the action from the modifier keys and from
            # the action preferred here. get_actions() only holds the action picked last,
            # so once Ctrl selected copy, preferring copy here would keep it after Ctrl is
            # released. Always prefer move and let the compositor switch to copy on Ctrl.
            # The drop handler reads the action the compositor finally picked.
            action = Gdk.DragAction.MOVE
        else:
            action = Gdk.DragAction.COPY

        # By default 5 drag & drop positions are possible: into, left, right, above and below.
        # We override default behaviour and only allow drag & drop to left or right.
        # When drag location is a valid drop location the action is returned.
        model = iconview.get_model()
        if len(model) == 0:
            return action
        cell_width, _cell_height = self.cellthmb.get_fixed_size()
        row_distance = iconview.get_row_spacing() + 2 * iconview.get_item_padding()
        column_distance = iconview.get_column_spacing() + 2 * iconview.get_item_padding()
        search_positions = [('XY', x, y),
                            ('Right', x + column_distance / 2, y),
                            ('Left', x - column_distance / 2, y),
                            ('Below', x, y + row_distance / 2),
                            ('Above', x, y - row_distance / 2),
                            ('Left-Above', x - column_distance, y - row_distance),
                            ('Right-Far', x + cell_width, y),
                            ('Left-Far', x - cell_width, y),
                            ('Right-Below-Far', x + cell_width, y + row_distance),
                            ('Left-Below-Far', x - cell_width, y + row_distance),
                            ('Below-Far', x, y + row_distance)]
        for search_pos, x_s, y_s in search_positions:
            path = iconview.get_path_at_pos(x_s, y_s)
            if path:
                break
        if search_pos in ['XY', 'Right', 'Left', 'Below', 'Above']:
            self.drag_path = path
            if path == iconview.get_path_at_pos(x_s + cell_width * 0.6, y_s):
                self.drag_pos = Gtk.IconViewDropPosition.DROP_LEFT
            elif path == iconview.get_path_at_pos(x_s - cell_width * 0.6, y_s):
                self.drag_pos = Gtk.IconViewDropPosition.DROP_RIGHT
        elif search_pos == 'Left-Above' and iconview.get_drag_dest_item()[0]:
            return action
        elif not path or (path == model[-1].path and x_s < x):
            self.drag_path = model[-1].path
            if self.iconview.get_direction() == Gtk.TextDirection.LTR:
                self.drag_pos = Gtk.IconViewDropPosition.DROP_RIGHT
            else:
                self.drag_pos = Gtk.IconViewDropPosition.DROP_LEFT
        else:
            return 0
        iconview.set_drag_dest_item(self.drag_path, self.drag_pos)
        return action

    def iv_autoscroll(self, x, y, autoscroll_area):
        """Iconview auto-scrolling."""
        sw_vadj = self.sw.get_vadjustment()
        if y < sw_vadj.get_value() + autoscroll_area:
            if not self.iv_auto_scroll_timer:
                self.iv_auto_scroll_timer = GObject.timeout_add(150, self.iv_auto_scroll, 'UP')
        elif y > sw_vadj.get_page_size() + sw_vadj.get_value() - autoscroll_area:
            if not self.iv_auto_scroll_timer:
                self.iv_auto_scroll_timer = GObject.timeout_add(150, self.iv_auto_scroll, 'DOWN')
        elif self.iv_auto_scroll_timer:
            GObject.source_remove(self.iv_auto_scroll_timer)
            self.iv_auto_scroll_timer = None

    def iv_dnd_leave_end(self, *_args):
        """Ends the auto-scroll during DND"""

        self.iconview.set_drag_dest_item(None, Gtk.IconViewDropPosition.NO_DROP)
        if self.iv_auto_scroll_timer:
            GObject.source_remove(self.iv_auto_scroll_timer)
            self.iv_auto_scroll_timer = None

    def iv_auto_scroll(self, direction):
        """Timeout routine for auto-scroll"""
        sw_vadj = self.sw.get_vadjustment()
        step = sw_vadj.get_step_increment()
        step = -step if direction == "UP" else step
        sw_vadj.set_value(sw_vadj.get_value() + step)
        if not self.click_path:
            changed = self.iv_drag_select.motion(step=step)
            if changed:
                self.iv_selection_changed()
        return True  # call me again

    def iv_motion(self, controller, x, y):
        """Manages mouse movement on the iconview."""
        event = ControllerEvent(controller, *widget_to_bin_coords(self.iconview, x, y))
        # Pan the view when pressing mouse wheel and moving mouse
        if event.state & Gdk.ModifierType.BUTTON2_MASK:
            self.iv_pan_view.motion(event)

        # Drag-select when clicking between items and dragging mouse
        if event.state & Gdk.ModifierType.BUTTON1_MASK and self.iv_drag_select.click_location:
            self.iv_autoscroll(event.x, event.y, autoscroll_area=4)
            if not self.click_path:
                changed = self.iv_drag_select.motion(event)
                if changed:
                    self.iv_selection_changed()

    def iv_button_released(self, gesture, _n_press, x, y):
        """Manages mouse releases on the iconview"""
        event = ControllerEvent(gesture, *widget_to_bin_coords(self.iconview, x, y))
        iconview = self.iconview
        self.iv_drag_select.end()
        self.iv_pan_view.end()

        if self.pressed_button:
            # Button was pressed and released on a previously selected item
            # without causing a drag and drop.
            path = iconview.get_path_at_pos(event.x, event.y)
            if not path:
                return
            if event.state & Gdk.ModifierType.CONTROL_MASK:
                # Deselect the clicked item.
                iconview.unselect_path(path)
            else:
                # Deselect everything except the clicked item.
                iconview.unselect_all()
                iconview.select_path(path)
            self.iv_selection_changed()
        self.pressed_button = None

        # Stop drag-select autoscrolling when button is released
        if self.iv_auto_scroll_timer:
            GObject.source_remove(self.iv_auto_scroll_timer)
            self.iv_auto_scroll_timer = None

    def iv_button_cancel(self, _gesture, _sequence):
        """The click gesture was cancelled e.g. because a drag and drop started"""
        self.iv_drag_select.end()
        self.iv_pan_view.end()
        if self.iv_auto_scroll_timer:
            GObject.source_remove(self.iv_auto_scroll_timer)
            self.iv_auto_scroll_timer = None

    def iv_button_pressed(self, gesture, n_press, x, y):
        """Manages mouse clicks on the iconview"""
        event = ControllerEvent(gesture, *widget_to_bin_coords(self.iconview, x, y), n_press)
        if self.iv_button_press_event(self.iconview, event, x, y) == Gdk.EVENT_STOP:
            # Prevent the default iconview handling i.e. (de-)selection or rubberbanding
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)

    def iv_button_press_event(self, iconview, event, widget_x, widget_y):
        """Manages mouse clicks on the iconview"""
        GObject.timeout_add(0, self.iv_selection_changed)
        iconview.grab_focus()
        # Switch between zoom_fit and zoom_set on double-click
        if event.button == 1 and event.n_press == 2 and self.click_path:
            self.pressed_button = None
            multiple_pages = event.state & Gdk.ModifierType.SHIFT_MASK
            self.on_action_zoom_fit(option=int(multiple_pages))
            return Gdk.EVENT_STOP

        # Change to 'move' cursor when pressing mouse wheel
        if event.button == 2:
            self.iv_pan_view.click(event)
            return Gdk.EVENT_STOP

        self.click_path = iconview.get_path_at_pos(event.x, event.y)

        # On shift-click, select all items from cursor up to the shift-clicked item.
        # On shift-ctrl-click, add these items to the selection.
        # IconView's built-in multiple-selection mode performs rubber-band
        # (rectangular) selection, which is not what we want. We override
        # it by handling the shift-click here.
        if event.button == 1 and self.click_path and event.state & Gdk.ModifierType.SHIFT_MASK:
            cursor_path = iconview.get_cursor()[1]
            if not cursor_path:
                # No page was clicked yet: start from the first selected page
                selection = iconview.get_selected_items()
                cursor_path = min(selection) if selection else Gtk.TreePath(0)
            if not event.state & Gdk.ModifierType.CONTROL_MASK:
                iconview.unselect_all()
            i_cursor = cursor_path[0]
            i_click = self.click_path[0]
            for i in range(min(i_cursor, i_click), max(i_cursor, i_click) + 1):
                iconview.select_path(Gtk.TreePath.new_from_indices([i]))
            return Gdk.EVENT_STOP

        # Forget where cursor was when shift was pressed
        if event.button == 1 and not event.state & Gdk.ModifierType.SHIFT_MASK:
            self.iv_cursor.sel_start_page = None

        # Do not deselect when clicking an already selected item for drag and drop
        if event.button == 1:
            selection = iconview.get_selected_items()
            if self.click_path and self.click_path in selection:
                self.pressed_button = event
                if iconview.get_cursor()[1] != self.click_path:
                    self.iconview.set_cursor(self.click_path, None, False)
                return Gdk.EVENT_STOP  # prevent propagation i.e. (de-)selection

        # Display right click menu
        if event.button == 3 and not self.iv_auto_scroll_timer:
            self.iv_drag_select.end()
            self.iv_pan_view.end()
            if self.click_path:
                selection = iconview.get_selected_items()
                if self.click_path not in selection:
                    iconview.unselect_all()
                    iconview.select_path(self.click_path)
            else:
                iconview.unselect_all()
            self.popup_menu(widget_x, widget_y)
            return Gdk.EVENT_STOP

        # Go into drag-select mode if clicked between items
        if not self.click_path:
            if event.button == 1:
                self.iv_drag_select.click(event)
            if not event.state & (Gdk.ModifierType.SHIFT_MASK | Gdk.ModifierType.CONTROL_MASK):
                iconview.unselect_all()
            # Prevent iconview rubberbanding
            return Gdk.EVENT_STOP
        return Gdk.EVENT_PROPAGATE

    def iv_key_press_event(self, controller, keyval, _keycode, _state):
        """Manages keyboard press events on the iconview."""
        iconview = self.iconview
        event = ControllerEvent(controller, keyval=keyval)
        if event.state & Gdk.ModifierType.BUTTON1_MASK:
            return Gdk.EVENT_STOP
        if event.keyval in [Gdk.KEY_Up, Gdk.KEY_Down, Gdk.KEY_Left, Gdk.KEY_Right,
                              Gdk.KEY_Home, Gdk.KEY_End, Gdk.KEY_Page_Up, Gdk.KEY_Page_Down,
                              Gdk.KEY_KP_Page_Up, Gdk.KEY_KP_Page_Down]:
            # Move cursor, select pages and scroll with navigation keys
            self.iv_cursor.handler(iconview, event)
            self.iv_selection_changed(move_cursor_event=True)
            return Gdk.EVENT_STOP
        if self.config.is_popup_key_event(event):
            self.popup_menu(*self.get_popup_position())
            return Gdk.EVENT_STOP
        return Gdk.EVENT_PROPAGATE

    def get_popup_position(self):
        """Position of the context menu when opened with the keyboard"""
        selection = self.iconview.get_selected_items()
        if len(selection) == 0:
            return self.iconview.get_width() / 2, self.iconview.get_height() / 2
        selection.sort(key=lambda x: x.get_indices()[0])
        rect = self.iconview.get_cell_rect(selection[-1])[1]
        return rect.x + rect.width / 2, rect.y + rect.height / 2

    def iv_selection_changed(self, move_cursor_event=False):
        selection = self.iconview.get_selected_items()
        ne = len(selection) > 0
        contiguous_min2 = self.reverse_order_available(selection)
        for a, e in [
            ("reverse-order", contiguous_min2),
            ("swap-odd-even", contiguous_min2),
            ("delete", ne),
            ("duplicate", ne),
            ("page-size", ne),
            ("crop", ne),
            ("hide", ne),
            ("rotate", ne),
            ("export-selection", ne),
            ("cut", ne),
            ("copy", ne),
            ("extract", len(selection) == 1),
            ("explode-images", ne),
            ("split", ne),
            ("merge", ne),
            ("select-same-file", ne),
            ("select-same-format", ne),
            ("crop-white-borders", ne),
            ("generate-booklet", ne),
            ("split-booklet", ne),
        ]:
            self.window.lookup_action(a).set_enabled(e)
        self.update_statusbar()
        if selection and not move_cursor_event:
            self.iv_cursor.cursor_is_visible = False

    def window_focus_in_out_event(self, _widget=None, _event=None):
        """Keyboard focus enter or leave window."""
        # Enable or disable paste actions based on clipboard content
        text = self.clipboard_has(GObject.TYPE_STRING)
        image = len(img2pdf_supported_img) > 0 and self.clipboard_has(Gdk.Texture)
        if self.window.lookup_action("paste"):  # Prevent error when closing with Alt+F4
            if self.sw.is_sensitive():
                self.window.lookup_action("paste").set_enabled(text or image)

    def sw_dnd_read_ready(self, drop, result):
        """Files dropped from an other application can be read"""
        try:
            files = drop.read_value_finish(result).get_files()
        except GLib.Error:
            drop.finish(0)
            return
        self.sw_dnd_received_data([f.get_path() for f in files if f.get_path()])
        drop.finish(Gdk.DragAction.COPY)

    def sw_dnd_received_data(self, filenames):
        """Handles received files by drag and drop"""
        if filenames:
            pageadder = PageAdder(self)
            load_password = (len(self.pdfqueue) == 0) and self.password is None
            model = self.iconview.get_model()
            ref_to = Gtk.TreeRowReference.new(model, self.drag_path) if len(model) > 0 else None
            if self.iconview.get_direction() == Gtk.TextDirection.LTR:
                before = self.drag_pos == Gtk.IconViewDropPosition.DROP_LEFT
            else:
                before = self.drag_pos == Gtk.IconViewDropPosition.DROP_RIGHT
            pageadder.move(ref_to, before)
            for filename in filenames:
                added = pageadder.addpages(filename)
                if not added:
                    break
            pageadder.commit(select_added=False, add_to_undomanager=True)
            # Try to set a password from the input files if no pdf was already opened
            if load_password:
                self.set_password_from_input_files()
            self.iv_selection_changed()

    def sw_scroll_event(self, controller, _dx, dy):
        """Manages mouse scroll events in scrolledwindow"""
        event = ControllerEvent(controller)
        if event.state & Gdk.ModifierType.SHIFT_MASK:
            # Scroll horizontally
            return Gdk.EVENT_PROPAGATE
        if dy == 0:
            return Gdk.EVENT_PROPAGATE
        if event.state & Gdk.ModifierType.CONTROL_MASK:
            # Zoom
            self.zoom_set(self.zoom_level - dy)
        elif event.state & Gdk.ModifierType.ALT_MASK:
            # High resolution wheels (and Wayland) send several events with a fraction of a
            # wheel step, so scroll one row per complete step and not per event
            if (self.alt_scroll_delta < 0) != (dy < 0):
                self.alt_scroll_delta = 0
            self.alt_scroll_delta += dy
            while abs(self.alt_scroll_delta) >= 1:
                up = self.alt_scroll_delta < 0
                self.alt_scroll_delta += 1 if up else -1
                self.scroll_iconview_one_row(up=up)
        else:
            # Scroll. Also drag-select if mouse button is pressed
            sw_vadj = self.sw.get_vadjustment()
            step = max(20, sw_vadj.get_step_increment()) * dy
            sw_vadj.set_value(sw_vadj.get_value() + step)
            if event.state & Gdk.ModifierType.BUTTON1_MASK:
                changed = self.iv_drag_select.motion(step=step)
                if changed:
                    self.iv_selection_changed()
        return Gdk.EVENT_STOP

    def scroll_iconview_one_row(self, up):
        """Scroll iconview one row up or down"""
        if len(self.model) == 0:
            return
        first, last = self.get_visible_range2(fraction=1)
        num = max(0, first - 1) if up else min(len(self.model) - 1, last + 1)
        path = self.model[num].path
        sw_vadj = self.sw.get_vadjustment()
        sw_vpos = sw_vadj.get_value()
        cell_rect = self.iconview.get_cell_rect(path)[1]
        cell_height = cell_rect.height
        cell_y = widget_to_bin_coords(self.iconview, cell_rect.x, cell_rect.y)[1]
        sw_height = self.sw.get_allocated_height()
        if up:
            sw_vpos = min(max(sw_vpos, cell_y + cell_height - sw_height), cell_y)
        else:
            sw_vpos = max(min(sw_vpos, cell_y), cell_y + cell_height - sw_height)
        sw_vadj.set_value(sw_vpos)

    def enable_zoom_buttons(self, out_enable, in_enable):
        if self.window.lookup_action("zoom-out"):
            self.window.lookup_action("zoom-out").set_enabled(out_enable)
            self.window.lookup_action("zoom-in").set_enabled(in_enable)

    def update_max_zoom_level(self):
        """Update upper zoom level limit so thumbnails are max 6000000 pixels."""
        if len(self.model) == 0:
            return
        max_pixels = 6000000  # 6000000 pixels * 4 byte/pixel -> 23Mb
        max_page_size = max(p.width_in_points() * p.height_in_points() for p, _ in self.model)
        max_zoom_scale = (max_pixels / max_page_size) ** .5
        self.zoom_level_limits[1] = min(int(log(max_zoom_scale / .2) / log(1.1)), 80)
        self.zoom_set(self.zoom_level)

    def zoom_set(self, level):
        """Sets the zoom level"""
        lower, upper = self.zoom_level_limits
        self.zoom_level = min(max(level, lower), upper)
        int_zoom_level = round(self.zoom_level)
        self.enable_zoom_buttons(int_zoom_level != lower, int_zoom_level != upper)
        zoom_scale = 0.2 * (1.1 ** int_zoom_level)
        if zoom_scale == self.zoom_scale:
            return
        self.zoom_scale = zoom_scale
        self.vadj_percent_handler(store=True)
        if self.id_scroll_to_sel:
            GObject.source_remove(self.id_scroll_to_sel)
        self.zoom_fit = False
        self.quit_rendering()  # For performance reasons
        for row in self.model:
            row[0].zoom = self.zoom_scale
        if len(self.model) > 0:
            self.update_iconview_geometry()
            self.model[0][0] = self.model[0][0]  # Let iconview refresh itself
            self.id_scroll_to_sel = GObject.timeout_add(400, self.scroll_to_selection, False)
            self.silent_render()

    def zoom_fit_path(self, path):
        """Zoom and scroll to path."""
        item_padding = self.iconview.get_item_padding()
        cell_image_renderer, cell_text_renderer = self.iconview.get_cells()
        image_padding = cell_image_renderer.get_padding()
        text_rect = self.iconview.get_cell_rect(path, cell_text_renderer)[1]
        text_rect_height = text_rect.height  # cell_text_renderer padding is included here
        border_and_shadow = 7  # 2*th1+th2 set in iconview.py
        cell_extraX = 2 * (item_padding + image_padding[0]) + border_and_shadow
        cell_extraY = 2 * (item_padding + image_padding[1]) + text_rect_height + border_and_shadow
        sw_width = self.sw.get_allocated_width()
        sw_height = self.sw.get_allocated_height()
        page_width = max(p.width_in_points() for p, _ in self.model)
        page_height = max(p.height_in_points() for p, _ in self.model)
        margins = 12  # leave 6 pixel at left and 6 pixel at right
        zoom_scaleX_new = max(1, (sw_width - cell_extraX - margins)) / page_width
        zoom_scaleY_new = max(1, (sw_height - cell_extraY)) / page_height
        zoom_scale = min(zoom_scaleY_new, zoom_scaleX_new)

        lower, upper = self.zoom_level_limits
        self.zoom_level = min(max(int(log(zoom_scale / .2) / log(1.1)), lower), upper)
        if self.zoom_level in [lower, upper]:
            zoom_scale = 0.2 * (1.1 ** self.zoom_level)
        self.zoom_scale = zoom_scale
        self.enable_zoom_buttons(self.zoom_level != lower, self.zoom_level != upper)
        for page, _ in self.model:
            page.zoom = self.zoom_scale
        self.model[0][0] = self.model[0][0]
        self.update_iconview_geometry()
        self.iconview.scroll_to_path_after_layout(path, True, 0.5, 0.5)

    def on_action_zoom_in(self, _action, _param, _unknown):
        self.zoom_set(self.zoom_level + 5)

    def on_action_zoom_out(self, _action, _param, _unknown):
        self.zoom_set(self.zoom_level - 5)

    def on_action_zoom_fit(self, _action=None, option=0, _unknown=None):
        """Switch between zoom_fit and zoom_set."""
        if len(self.model) == 0:
            return
        if self.zoom_fit:
            self.zoom_set(self.zoom_level_old)
        else:
            self.vadj_percent_handler(store=True)
            selection = self.iconview.get_selected_items()
            if len(selection) > 0:
                path = selection[-1]
            else:
                path = Gtk.TreePath.new_from_indices([self.get_visible_range2()[0]])
                self.iconview.select_path(path)
                self.iv_selection_changed()
            self.iconview.set_cursor(path, None, False)
            self.zoom_level_old = self.zoom_level
            self.zoom_fit = True
            self.fit_one_page = not bool(option)
            self.zoom_fit_path(path)

    def on_action_fullscreen(self, _action, _param, _unknown):
        """Toggle fullscreen mode."""
        header_bar = self.header_bar
        if header_bar.get_visible():
            self.window.fullscreen()
            header_bar.set_visible(False)
        else:
            self.window.unfullscreen()
            header_bar.set_visible(True)

    def scroll_to_selection(self, center=True):
        """Scroll iconview so that selection is in center of window."""
        self.id_scroll_to_sel = None
        selection = self.iconview.get_selected_items()
        if len(selection) > 0:
            path = selection[len(selection) // 2]
            self.iconview.scroll_to_path_after_layout(path, center, 0.5, 0.5)

    def rotate_page_action(self, _action, angle, _unknown):
        """Rotates the selected page in the IconView"""
        self.undomanager.commit("Rotate")
        angle = angle.get_int32()
        selection = self.iconview.get_selected_items()
        if self.rotate_page(selection, angle):
            self.set_unsaved(True)
            self.update_statusbar()

    def rotate_page(self, selection, angle):
        model = self.iconview.get_model()
        rotated = False
        page_width_old = max(p.width_in_points() for p, _ in self.model)
        page_height_old = max(p.height_in_points() for p, _ in self.model)
        for path in selection:
            treeiter = model.get_iter(path)
            p = model.get_value(treeiter, 0)
            if p.rotate(angle):
                rotated = True
                model.set_value(treeiter, 0, p)
        self.update_iconview_geometry()
        page_width_new = max(p.width_in_points() for p, _ in self.model)
        page_height_new = max(p.height_in_points() for p, _ in self.model)
        if page_width_old != page_width_new or page_height_old != page_height_new:
            self.scroll_to_selection()
        return rotated

    def split_pages(self, _action, _parameter, _unknown):
        """ Split selected pages """
        diag = splitter.Dialog(self.window)
        leftcrops, topcrops = diag.run_get()
        if leftcrops is None or topcrops is None:
            return
        model = self.iconview.get_model()
        self.set_unsaved(True)
        self.undomanager.commit("Split")
        # selection is a list of 1-tuples, not in order
        selection = self.iconview.get_selected_items()
        selection.sort(key=lambda x: x.get_indices()[0])
        ref_list = [Gtk.TreeRowReference.new(model, path)
                    for path in selection]
        with self.render_lock():
            # This is not an unimposition process, simply splitting pages in the order they appear
            for ref in ref_list:
                iterator = model.get_iter(ref.get_path())
                page = model.get_value(iterator, 0)
                page.resample = -1
                newpages = page.split(leftcrops, topcrops)
                # Here newpages only contains n-1 new pages when splitting into n pages,
                # because the upper-lefter-most page is still our good old `page` instance
                for p in newpages:
                    p.resample = -1
                    model.insert_after(iterator, [p, p.description])
                model.set_value(iterator, 0, page)
        self.update_iconview_geometry()
        self.iv_selection_changed()
        self.update_max_zoom_level()
        GObject.idle_add(self.render)

    def get_size_info(self, selection):
        sizes = [self.model[row][0].size_in_points() for row in reversed(selection)]
        max_width = max(s[0] for s in sizes)
        min_width = min(s[0] for s in sizes)
        max_height = max(s[1] for s in sizes)
        min_height = min(s[1] for s in sizes)
        equal = max_width - min_width < 1e-2 and max_height - min_height < 1e-2
        return sizes, (max_width, max_height), equal

    def merge_pages(self, _action, _parameter, _unknown):
        """Merge selected pages."""
        selection = self.iconview.get_selected_items()
        if not self.is_paste_layer_available(selection):
            return
        data = self.copy_pages(add_hash=False, deserialize=True)
        sizes, max_size, equal = self.get_size_info(selection)
        r = pageutils.MergePagesDialog(self.window, max_size, equal).run_get()
        if r is None:
            return
        cols, rows, add_order, size = r
        self.undomanager.commit("Merge")
        self.set_unsaved(True)
        self.clear_selected()
        self.iconview.unselect_all()

        ndpage = selection[-1].get_indices()[0]
        before = ndpage < len(self.model)
        ref = Gtk.TreeRowReference.new(self.model, selection[-1]) if before else None
        wdpage, hdpage = size[0] * cols, size[1] * rows
        ndpages = -(len(data) // -(cols * rows))
        adder = PageAdder(self)
        a = adder, self.pdfqueue, self.tmp_dir, (wdpage, hdpage), ndpages
        file, _ = exporter.get_blank_doc(*a)
        if file is None:
            return
        adder.move(ref, before)
        adder.addpages(file)
        adder.commit(select_added=True, add_to_undomanager=False)

        nlpage = 0
        while ndpage < len(self.model) and nlpage < len(data):
            for row, col in add_order:
                wlpage, hlpage = sizes[nlpage]
                wdiff, hdiff = wdpage - wlpage, hdpage - hlpage
                off_x = off_y = 0.5
                if wdiff != 0:
                    off_x = (col * wdpage / cols + 0.5 * wdpage / cols - wlpage / 2) / wdiff
                if hdiff != 0:
                    off_y = (row * hdpage / rows + 0.5 * hdpage / rows - hlpage / 2) / hdiff
                dest = self.model[ndpage].path
                self.paste_as_layer([data[nlpage]], dest, 'OVERLAY', (off_x, off_y))
                nlpage += 1
                if nlpage > len(data) - 1:
                    break
            ndpage += 1
        self.update_iconview_geometry()
        self.update_max_zoom_level()

    def edit_metadata(self, _action, _parameter, _unknown):
        files = [(pdf.copyname, pdf.password) for pdf in self.pdfqueue]
        if metadata.edit(self.metadata, files, self.window):
            self.set_unsaved(True)

    def page_size_dialog(self, _action, _parameter, _unknown):
        """Opens a dialog box to define page size."""
        selection = self.iconview.get_selected_items()
        diag = pageutils.ScaleDialog(self.iconview.get_model(), selection, self.window)
        result = diag.run_get()
        if result is None:
            return
        newscale, mode = result
        if mode == 'SCALE':
            self.undomanager.commit("Scale")
            if not pageutils.scale(self.model, selection, newscale):
                return
        elif mode == 'SCALE-ADD-MARG':
            self.undomanager.commit("Scale & add margins")
            pageutils.scale(self.model, selection, newscale)
            self.center_on_blank_page(selection, newscale)
        else:
            self.undomanager.commit("Crop & add margins")
            self.center_on_blank_page(selection, newscale)
        self.set_unsaved(True)
        self.update_statusbar()
        self.update_iconview_geometry()
        self.update_max_zoom_level()
        self.scroll_to_selection(center=False)
        GObject.idle_add(self.render)

    def range_select_dialog(self):
        """Opens a dialog box to range select"""
        model = self.iconview.get_model()
        diag = pageutils.RangeSelectDialog(self.window)
        range_selected = diag.run_get()
        # clean up the selection and split the ranges
        if range_selected is not None:
            result_list = []
            # split the string using commas
            comma_split = range_selected.split(',')
            for element in comma_split:
                element = element.strip()
                # check if the element has a dash
                # Consider multiple dashes? Might create problems?
                if '-' in element and element.count('-') == 1:
                    # split the range by the dash
                    range_split = element.split('-')
                    # convert the range to integers
                    # If the dash range is given without the first element (-3)
                    # then the range starts from the first page
                    if len(range_split) == 2 and range_split[0]:
                        range_start = int(range_split[0])
                        if range_start < 1:
                            range_start = 1
                    else:
                        # Set to 1 because the model is zero indexed
                        range_start = 1
                    # If the dash range is given without the last element (3-)
                    # then the range ends at the last page
                    if len(range_split) == 2 and range_split[1]:
                        range_end = int(range_split[1])
                        if range_end > len(model):
                            range_end = len(model)
                    else:
                        range_end = len(model)
                    # add the range to the result list
                    result_list += list(range(range_start, range_end+1))
                elif element.isdigit():
                    # add the number to the result list
                    # If it includes multiple dashes elif will not be executed
                    # Check if the element is in the range of all pages
                    if int(element) >=1 and int(element) <= len(model):
                        result_list.append(int(element))
            # Clean selection
            # TO-DO: Maybe an additive selection to the previous selection
            self.iconview.unselect_all()
            for page in result_list:
                # Because the model is zero indexed remove 1 from the page number
                row = model[page-1]
                self.iconview.select_path(row.path)
            self.update_statusbar()

    def center_on_blank_page(self, paths, size):
        """Add paths as overlay, centered on blank pages with 'size'"""
        adder = PageAdder(self)
        file, _ = exporter.get_blank_doc(adder, self.pdfqueue, self.tmp_dir, size)
        if file is None:
            return
        for path in reversed(paths):
            if self.model[path][0].size_in_points() == Dims(*size):
                continue
            ref = Gtk.TreeRowReference.new(self.model, path)
            adder.move(ref, before=False)
            adder.addpages(file)
            adder.commit(select_added=False, add_to_undomanager=False)
            data = self.deserialize([self.model[path][0].serialize()])
            with self.render_lock():
                self.model.remove(self.model.get_iter(path))
            self.paste_as_layer(data, path, 'OVERLAY', (0.5, 0.5))
            self.model[path][0].description = data[0][2]
            self.model[path][1] = data[0][2]
        for path in paths:
            self.iconview.select_path(path)
        self.iv_selection_changed()

    def crop_dialog(self, _action, _parameter, _unknown):
        """Opens a dialog box to define margins for page cropping."""
        s = self.iconview.get_selected_items()
        a = self.window, s, self.model, self.pdfqueue, self.is_unsaved, 'CROP', self.update_crop
        pageutils.CropHideDialog(*a)

    def update_crop(self, crops, selection, is_unsaved):
        self.undomanager.commit("Crop")
        self.crop(selection, crops)
        self.set_unsaved(is_unsaved)
        self.update_statusbar()
        self.update_iconview_geometry()
        self.update_max_zoom_level()
        GObject.idle_add(self.render)

    def hide_dialog(self, _action, _parameter, _unknown):
        """Opens a dialog box to define margins for page hiding."""
        s = self.iconview.get_selected_items()
        if not self.is_paste_layer_available(s):
            return
        a = self.window, s, self.model, self.pdfqueue, self.is_unsaved, 'HIDE', self.update_hide
        pageutils.CropHideDialog(*a)

    def update_hide(self, hide, selection, is_unsaved):
        """Step 1 in update hide. This make hiding work in iconview.

        Step 2 does the 'real' hiding. This is done with:
        apply_hide_margins_on_pages() (at export).
        apply_hide_margins_on_layerpages() (at at convert_page_data_to_layerpage_lists).
        """
        self.undomanager.commit("Hide")
        for num, row in enumerate(selection):
            page = self.model[row][0]
            page.hide = Sides(*hide[num])
            page.resample = -1
        self.set_unsaved(is_unsaved)
        self.update_statusbar()
        self.update_iconview_geometry()
        self.update_max_zoom_level()
        GObject.idle_add(self.render)

    def apply_hide_margins_on_pages(self, pages):
        """Step 2, does the "real" hiding of margins:

        * Add a full size blank page under the layer stack
        * Crop & offset the stack so that nothing is in the hidden margin area
        """
        pageadder = PageAdder(self)
        for p in pages:
            if all([p.hide[i] <= p.crop[i] for i in range(4)]):
                continue
            self.hide_layer_margins(p, p.layerpages, p.hide)
            filename, nfile = exporter.get_blank_doc(pageadder, self.pdfqueue, self.tmp_dir, p.size)
            if filename is None:
                return
            d = [[p.copyname, p.npage, p.angle, p.scale, 'OVERLAY', p.hide, p.hide]]
            lp = pageadder.get_layerpages(d)
            p.layerpages.insert(0, lp[0])
            p.nfile = nfile
            p.npage = 1
            p.copyname = filename
            p.hide = Sides()
            p.angle = 0

    def apply_hide_margins_on_layerpages(self, layerpages, hide):
        """Step 2, hide margins on a layer stack. (at convert_page_data_to_layerpage_lists())"""
        p = layerpages[0]
        if all([hide[i] <= p.crop[i] for i in range(4)]):
            return
        self.hide_layer_margins(p, layerpages[1:], hide)
        pageadder = PageAdder(self)
        filename, _nfile = exporter.get_blank_doc(pageadder, self.pdfqueue, self.tmp_dir, p.size)
        d = [[filename, 1, 0, p.scale, 'OVERLAY', p.crop, Sides()]]
        lp = pageadder.get_layerpages(d)
        p.crop = Sides(*hide)
        p.offset = Sides(*hide)
        layerpages.insert(0, lp[0])

    @staticmethod
    def hide_layer_margins(p, layerpages, hide):
        """Crop and offset layers that are in the hidden margin."""
        fully_hidden_layers = []
        for num, lp in enumerate(layerpages):
            scalex = (p.size.width * p.scale) / (lp.size.width * lp.scale)
            scaley = (p.size.height * p.scale) / (lp.size.height * lp.scale)
            sm = Sides(scalex, scalex, scaley, scaley)
            outside = Sides(*(max(0, hide[i] - lp.offset[i]) for i in range(4)))
            lp.crop += outside * sm
            lp.offset = Sides(*(max(lp.offset[i], hide[i]) for i in range(4)))
            if lp.crop.left + lp.crop.right >= 1 or lp.crop.top + lp.crop.bottom >= 1:
                fully_hidden_layers.append(num)
        for num in reversed(fully_hidden_layers):
            layerpages.pop(num)

    def crop_white_borders(self, _action, _parameter, _unknown):
        selection = self.iconview.get_selected_items()
        crop = pageutils.white_borders(self.iconview.get_model(), selection, self.pdfqueue)
        self.undomanager.commit("Crop white Borders")
        if self.crop(selection, crop):
            self.set_unsaved(True)
            self.update_statusbar()
        self.update_max_zoom_level()
        GObject.idle_add(self.render)

    def crop(self, selection, newcrop):
        changed = False
        model = self.iconview.get_model()
        for id_sel, path in enumerate(selection):
            pos = model.get_iter(path)
            page = model.get_value(pos, 0)
            if page.crop != Sides(*newcrop[id_sel]):
                page.crop = Sides(*newcrop[id_sel])
                page.find_rectangles = None
                page.resample = -1
                changed = True
            model.set_value(pos, 0, page)
        self.update_iconview_geometry()
        return changed

    def duplicate(self, _action, _parameter, _unknown):
        """Duplicates the selected elements"""

        self.set_unsaved(True)
        self.undomanager.commit("Duplicate")

        model = self.iconview.get_model()
        # selection is a list of 1-tuples, not in order
        selection = self.iconview.get_selected_items()
        selection.sort(key=lambda x: x.get_indices()[0])
        ref_list = [Gtk.TreeRowReference.new(model, path)
                    for path in selection]
        with self.render_lock():
            for ref in ref_list:
                iterator = model.get_iter(ref.get_path())
                page = model.get_value(iterator, 0).duplicate()
                model.insert_after(iterator, [page, page.description])
        self.iv_selection_changed()
        GObject.idle_add(self.render)


    @staticmethod
    def reverse_order_available(selection):
        """Determine whether the selection is suitable for the
           reverse-order and swap-odd-even commands: the selection must be a multiple and
           contiguous range of pages.
        """
        if len(selection) < 2:
            return False

        # selection is a list of 1-tuples, not in order
        indices = sorted([i[0] for i in selection])
        first = indices[0]
        last = indices[-1]
        contiguous = (len(indices) == last - first + 1)

        return contiguous

    def reverse_order(self, _action, _parameter, _unknown):
        """Reverses the selected elements in the IconView"""

        model = self.iconview.get_model()
        selection = self.iconview.get_selected_items()

        # selection is a list of 1-tuples, not in order
        indices = sorted([i[0] for i in selection])
        first = indices[0]
        last = indices[-1]

        self.set_unsaved(True)
        indices.reverse()
        new_order = list(range(first)) + indices + list(range(last + 1, len(model)))
        self.undomanager.commit("Reorder")
        with self.render_lock():
            model.reorder(new_order)
        GObject.idle_add(self.render)

    def swap_odd_even(self, _action, _parameter, _unknown):
        """Swaps odd and even elements in the IconView"""

        model = self.iconview.get_model()
        selection = self.iconview.get_selected_items()

        # selection is a list of 1-tuples, not in order
        indices = sorted([i[0] for i in selection])
        if len(indices) % 2 != 0:
            indices.pop()
        if len(indices) < 2:
            return
        first = indices[0]
        last = indices[-1]
        self.set_unsaved(True)
        for i in range(0, len(indices), 2):
            indices[i], indices[i + 1] = indices[i + 1], indices[i]
        new_order = list(range(first)) + indices + list(range(last + 1, len(model)))
        self.undomanager.commit("Swap odd/even")
        with self.render_lock():
            model.reorder(new_order)
        GObject.idle_add(self.render)

    def content_loss_warning(self):
        d = Gtk.Dialog(title=_("Note"),
            transient_for=self.window,
            modal=True,
            resizable=False
            )
        d.add_buttons(_("_OK"), Gtk.ResponseType.OK)
        m1 = _("Note the limitations:")
        m2 = _("Cropping/hiding does not remove any content from the PDF file, it only hides it.")
        m3 = _("Outlines and links can be preserved only in certain cases.")
        link = "https://github.com/pdfarranger/pdfarranger/wiki/User-Manual"
        section = "#preserving-of-outlines-and-links"
        markup = (m1 + "\n\n" + m2 + "\n\n" + m3 + " " + _("For more info see") +
                  " " + '<a href="' + link + section + '">' + _("User Manual") + "</a>")
        label = Gtk.Label(label=markup, use_markup=True, max_width_chars=50, wrap=True,
                          **margins(12))
        cb = Gtk.CheckButton(label=_("Do not show this dialog again."), **margins(12))
        box_pack_start(d.get_content_area(), label, False, False, 6)
        box_pack_start(d.get_content_area(), cb, False, False, 6)
        dialog_run(d)
        self.config.set_content_loss_warning(not cb.get_active())
        d.destroy()

    def about_dialog(self, _action, _parameter, _unknown):
        about_dialog = Gtk.AboutDialog()
        about_dialog.set_transient_for(self.window)
        about_dialog.set_modal(True)
        about_dialog.set_name(APPNAME)
        about_dialog.set_program_name(APPNAME)
        about_dialog.set_version(VERSION)
        about_dialog.set_comments(
            "".join(
                (
                    _("%s is a tool for rearranging and modifying PDF files.")
                    % APPNAME,
                    "\n \n",
                    _("Software versions:") + "\n" +
                    "pikepdf %s, libqpdf %s, img2pdf %s, Poppler %s, GTK %s, Python %s"
                    % (PIKEPDF_VERSION,
                       LIBQPDF_VERSION,
                       IMG2PDF_VERSION,
                       POPPLER_VERSION,
                       GTK_VERSION,
                       PYTHON_VERSION),
                    "\n \n",
                    _("Running on %s") % self.get_platform(),
                )
            )
        )
        about_dialog.set_authors(['Konstantinos Poulios'])
        about_dialog.add_credit_section(_('Maintainers and contributors'), [
            'https://github.com/pdfarranger/pdfarranger/graphs/contributors'])
        about_dialog.set_website(WEBSITE)
        about_dialog.set_website_label(WEBSITE)
        about_dialog.set_logo_icon_name(ICON_ID)
        about_dialog.set_license(_('GNU General Public License (GPL) Version 3.'))
        about_dialog.present()

    def update_statusbar(self):
        selection = self.iconview.get_selected_items()
        selected_pages = sorted([p.get_indices()[0] + 1 for p in selection])
        # Compact the representation of the selected page range
        jumps = [[l, r] for l, r in zip(selected_pages, selected_pages[1:])
                    if l + 1 < r]
        ranges = list(selected_pages[0:1] + sum(jumps, []) + selected_pages[-1:])
        display = []
        num_selected = 0
        for lo, hi in zip(ranges[::2], ranges[1::2]):
            range_str = '{}-{}'.format(lo,hi) if lo < hi else '{}'.format(lo)
            display.append(range_str)
            num_selected += hi-lo+1
        ctxt_id = self.status_bar.get_context_id("selected_pages")
        num_pages = len(self.model)
        msg = _("Selected pages: ") + ", ".join(display) + " / " + str(num_pages) + " (" + _("Selection count: ") + str(num_selected) + ")"
        if len(selection) == 1:
            model = self.iconview.get_model()
            pagesize = model[selection[0]][0].size_in_points()
            w, h = [x * 25.4 / 72 for x in pagesize]
            msg += f' | {_("Page Size:")} {w:.1f} {_("mm")} \u00D7 {h:.1f} {_("mm")}'
        self.status_bar.push(ctxt_id, msg)
        self.update_iconview_accessible_description(selection)

        for a in ["save", "save-as", "select", "export-all", "zoom-fit", "print", "find"]:
            self.window.lookup_action(a).set_enabled(num_pages > 0)

    def update_iconview_accessible_description(self, selection):
        """Describe the current page to assistive technologies.

        With GTK 3 each iconview item had its own accessible object and got the page
        description. The GTK 4 Gtk.IconView has no accessible objects for its items, so
        the page under the cursor (or else the first selected page) is described in the
        accessible description of the iconview itself.
        """
        path = self.iconview.get_cursor()[1]
        if path not in selection:
            path = min(selection, key=lambda p: p.get_indices()[0]) if selection else None
        description = ""
        if path is not None and path.get_indices()[0] < len(self.model):
            page_nr = path.get_indices()[0] + 1
            page_description = self.model[path][0].description.replace("\n", ", ")
            description = _("Page {} of {}: {}").format(page_nr, len(self.model),
                                                        page_description)
        if description != self.iconview_accessible_description:
            self.iconview_accessible_description = description
            self.iconview.update_property([Gtk.AccessibleProperty.DESCRIPTION],
                                          [description])

    def error_message_dialog(self, msg):
        error_msg_dlg = Gtk.MessageDialog(modal=True,
                                          message_type=Gtk.MessageType.ERROR,
                                          transient_for=self.window,
                                          text=str(msg),
                                          buttons=Gtk.ButtonsType.OK)
        dialog_run(error_msg_dlg)
        error_msg_dlg.destroy()

    def window_key_press_event(self, controller, keyval, _keycode, _state):
        event = ControllerEvent(controller, keyval=keyval)
        handled = self.searchbar_widget.handle_event(event)
        return Gdk.EVENT_STOP if handled else Gdk.EVENT_PROPAGATE

    def show_find_results(self, npage, rectangles):
        """Draw rectangles around found text."""
        page = self.model[npage][0]
        page.find_rectangles = rectangles
        path = self.model[npage].path
        self.redraw_cell(path)
        self.iconview.select_path(path)
        self.scroll_to_path2(path)
        self.iv_selection_changed()

    def clear_find_results(self, unselect_all):
        """Clear all rectangles around found text."""
        for row in self.model:
            page = row[0]
            page.find_rectangles = None
            self.redraw_cell(row.path)
        if unselect_all:
            self.iconview.unselect_all()
        self.iv_selection_changed()

    def password_setup(self, action, value):
        if value.get_boolean():
            self.set_password(EncryptionPasswordDialog(self.window, self.password).get_password())
        else:
            self.set_password(None)

    def set_password(self, new_password):
        action = self.window.lookup_action("password-setup")
        if new_password:
            self.password = new_password
            action.set_state(GLib.Variant.new_boolean(True))
        else:
            self.password = None
            action.set_state(GLib.Variant.new_boolean(False))

    def set_password_from_input_files(self):
        """Sets the (output) password with the first password found within the pdf queue"""
        for pdf in self.pdfqueue:
            if pdf.password:
                self.set_password(pdf.password)
                break

class EncryptionPasswordDialog(Gtk.Dialog):
    def __init__(self, parent, password=None):
        super().__init__(
            title=_("Set Password"),
            transient_for=parent,
            modal=True,
        )
        self.add_buttons(
            _("_Cancel"),
            Gtk.ResponseType.CANCEL,
            _("_OK"),
            Gtk.ResponseType.OK,
        )
        self.password = password
        self.set_default_response(Gtk.ResponseType.OK)
        self.entry = Gtk.Entry()
        self.entry.set_visibility(False)
        self.entry.set_activates_default(True)
        self.entry.set_width_chars(30)
        box_pack_start(self.get_content_area(), self.entry, False, False, 0)
        self.set_resizable(False)

    def get_password(self):
        result = dialog_run(self)
        text = self.entry.props.text
        self.destroy()
        if result == Gtk.ResponseType.OK:
            return text
        else:
            return self.password

def is_same_page_size(pages):
    p1w, p1h = pages[0].size_in_points()
    for page in pages[1:]:
        pw, ph = page.size_in_points()
        if abs(p1w-pw) > 1e-2 or abs(p1h-ph) > 1e-2:
            return False
    return True

# Sort selection in-place and return page numbers
def sorted_selection_indices(selected_items):
    selected_items.sort(key=lambda x: x.get_indices()[0])
    return [ x.get_indices()[0] for x in selected_items ]

# Checks whether selected pages are contiguous
def is_selection_contiguous(selected_page_numbers):
    return len(selected_page_numbers) == selected_page_numbers[-1] - selected_page_numbers[0] + 1

def main():
    PdfArranger().run(sys.argv)
