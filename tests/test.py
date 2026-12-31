import configparser
import os
import subprocess
import sys
import unittest
import time
import tempfile
from typing import Tuple
import shutil
import packaging.version
from importlib import metadata
import warnings

import pikepdf

from tests import gtkdriver

"""
Those tests are using tests/gtkdriver.py, a small GTK 4 test driver with a dogtail like API.
It gives access to the widget tree of the running application and simulates mouse and
keyboard input with XTest. So the tests require a X11 server (Xvfb is started if DISPLAY is
not set) and python-xlib.

Nodes are searched by role (GTK 4 accessible role, e.g. "button", "checkbox", "radio",
"spin-button", "text-box", "dialog", "menu-item"), by name (the text of the widget),
by description (the tooltip), by cls (the GTK class name, e.g. "GtkIconView") or by icon.

Example using a filechooser:

filechooser = app.child(cls='GtkFileChooserDialog')
filechooser.keyCombo('<ctrl>L')
rawinput.typeText('qpdf-manual.pdf')
filechooser.button('Open').click()

Tests run with a window size of 580x600.

Some tips:

* Use to print widget tree (classes, roles, names and descriptions) self._app().dump()

Example of how to run the test locally:
python3 -X tracemalloc -u -m unittest -v -f tests.test # run whole test
python3 -X tracemalloc -u -m unittest -v -f tests.test.TestBatch05 # run only TestBatch05
"""


def group(title):
    if "GITHUB_ACTIONS" in os.environ:
        print("::group::" + title)


def endgroup():
    if "GITHUB_ACTIONS" in os.environ:
        print("::endgroup::")


def check_img2pdf(version):
    try:
        import img2pdf
        v = [int(x) for x in img2pdf.__version__.split(".")]
        r = v >= version
    except Exception:
        r = False
    return r


def have_pikepdf8():
    return packaging.version.parse(
        metadata.version("pikepdf")
    ) >= packaging.version.Version("8.0")


class XvfbManager:
    """Base class for running offscreen tests"""

    def __init__(self):
        self.xvfb_proc = None
        self.dbus_proc = None
        # Let Xvfb choose a free display, so that several test runs can run at the same time
        # (with a fixed display the second Xvfb fails and both runs use the same X server)
        read_fd, write_fd = os.pipe()
        self.xvfb_proc = subprocess.Popen(["Xvfb", "-displayfd", str(write_fd), "-screen", "0",
                                           "1280x1024x24"],
                                          stderr=subprocess.DEVNULL, pass_fds=(write_fd,))
        os.close(write_fd)
        with os.fdopen(read_fd) as f:
            number = f.readline().strip()
        if not number:
            raise RuntimeError("Xvfb failed to start")
        self.display = ":" + number
        env = os.environ.copy()
        env["DISPLAY"] = self.display
        cmd = ["dbus-daemon", "--print-address=1", "--session"]
        self.dbus_proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, text=True, env=env
        )
        self.dbus_addr = self.dbus_proc.stdout.readline().strip()
        self.dbus_proc.stdout.close()
        os.environ["DISPLAY"] = self.display
        os.environ["DBUS_SESSION_BUS_ADDRESS"] = self.dbus_addr

    def kill(self):
        if "GITHUB_ACTIONS" not in os.environ:
            # Workaround. On GHA killing dbus also kill this python process.
            # And we don't care about zombie processes on GHA
            self.dbus_proc.kill()
            self.dbus_proc.wait()
        self.xvfb_proc.kill()
        self.xvfb_proc.wait()


class DriverManager:
    def __init__(self):
        self.xvfb = None
        if "DISPLAY" not in os.environ:
            self.xvfb = XvfbManager()
        os.environ["LC_MESSAGES"] = "C"
        self.driver = gtkdriver.Driver(os.environ["DISPLAY"])

    def kill(self):
        if self.xvfb is not None:
            self.xvfb.kill()


# The X11 server is shared by all tests so it must be a singleton
driver_manager = DriverManager()
# Simulate mouse and keyboard input like dogtail.rawinput
rawinput = driver_manager.driver.input

def setUpModule():
    # if we can't kill the dbus process on GHA, let's at least suppress the warning
    if driver_manager.xvfb and "GITHUB_ACTIONS" in os.environ:
        warnings.filterwarnings("ignore",
                                f"subprocess {driver_manager.xvfb.dbus_proc.pid} is still running",
                                ResourceWarning)

def tearDownModule():
    driver_manager.kill()


class PdfArrangerManager:
    def __init__(self, args=None):
        self.process = None
        args = [] if args is None else args
        cmd = [sys.executable, "-u", "-X", "tracemalloc"]
        if "PDFARRANGER_COVERAGE" in os.environ:
            cmd = cmd + ["-m", "coverage", "run", "--concurrency=thread,multiprocessing", "-a"]
        env = driver_manager.driver.environ()
        self.process = subprocess.Popen(cmd + ["-m", "pdfarranger"] + args, stdout=subprocess.PIPE,
                                        env=env)

    def _get_stdout(self):
        """get the stdout of the pdfarranger process"""
        return self.process.stdout.read().decode("utf-8")

    def kill(self):
        self.process.stdout.close()
        self.process.kill()
        self.process.wait()

class PdfArrangerTest(unittest.TestCase):
    def _start(self, args=None, gtk_check=True):
        self.__class__.pdfarranger = PdfArrangerManager(args)
        if not gtk_check:
            return
        # check that process is actually running
        self.assertIsNone(self._process().poll())
        self._app()

    def _get_stdout(self):
        """get the stdout of the pdfarranger process"""
        return self.__class__.pdfarranger._get_stdout()

    def _app(self):
        """Return the first instance of pdfarranger"""
        self._wait_cond(lambda: len(self._apps()) > 0)
        a =  self._apps()[0]
        self.assertFalse(a.dead)
        return a

    def _apps(self):
        """Return all instances of pdfarranger"""
        return sorted(driver_manager.driver.apps(), key=lambda a: a.pid)

    def _mainmenu(self, action):
        mainmenu = self._app().child(cls="GtkMenuButton", description="Main Menu")
        mainmenu.grabFocus()
        self._wait_cond(lambda: mainmenu.sensitive)
        mainmenu.click()
        popupmenu = mainmenu.child(cls="GtkPopoverMenu")
        if not isinstance(action, str):
            for submenu in action[:-1]:
                # Nested submenus open on hover, a click opens them too
                popupmenu.menu(submenu).click()
            action = action[-1]
        popupmenu.menuItem(action).click()

    def _wait_cond(self, cond):
        c = 0
        while not cond():
            time.sleep(0.1)
            self.assertLess(c, 300)
            c += 1

    def _find_by_role(self, role, node=None, show_only=False):
        if node is None:
            node = self._app()
        return node.findChildren(roleName=role, showingOnly=show_only)

    def _statusbars(self):
        return self._app().findChildren(cls="GtkStatusbar", showingOnly=False)

    def _is_saving(self):
        allstatusbar = self._statusbars()
        statusbar = allstatusbar[-1]
        return statusbar.name.startswith("Saving")

    def _wait_saving(self):
        # When saving the main window is made unresponsive. When saving end
        # it's made responsive again. We must be sure that it's responsive
        # before continuing test else clicks may fail.
        self._wait_cond(lambda: not self._is_saving())

    def _status_text(self):
        self._app()
        allstatusbar = self._statusbars()
        # If we have multiple status bar, consider the first one as the one who display the selection
        statusbar = allstatusbar[0]
        return statusbar.name

    def _assert_selected(self, selection, num_selected):
        status_text = self._status_text()
        msg = "Statusbar text is: " + status_text
        self.assertTrue(status_text.startswith("Selected pages: " + selection), msg=msg)
        num_selected_str = "(Selection count: " + str(num_selected) + ")"
        self.assertIn(num_selected_str, status_text, msg=msg)

    def _assert_page_size(self, width, height, pageid=None):
        if pageid is not None:
            self._icons()[pageid].click()
            self._wait_cond(lambda: self._status_text().startswith(f"Selected pages: {pageid+1}"))
        label = " {:.1f} mm \u00D7 {:.1f} mm".format(width, height)
        msg = "Statusbar text is: " + self._status_text()
        self.assertTrue(self._status_text().endswith("Page Size:" + label), msg=msg)

    def _page_size(self, pageid):
        self._icons()[pageid].click()
        self._wait_cond(lambda: self._status_text().startswith(f"Selected pages: {pageid+1}"))
        text = self._status_text()
        size = text.split("Page Size: ")[1].split(" \u00D7 ")
        w, h = size[0].split(" mm")[0], size[1].split(" mm")[0]
        return float(w), float(h)

    def _check_file_content(self, filename, expected: Tuple[str]) -> Tuple[bool, str]:
        """
        Check expected is contained in file.
        """
        with open(filename, 'rb') as f:
            actual = f.readlines()

        n = 0
        for line in expected:
            try:
                while not actual[n].startswith(line):
                    n += 1
                n += 1
            except IndexError: # pragma: no cover
                # Only get executed for failing test
                return False, line
        return True, ''

    def _assert_page_content(self, filename: str, expected: Tuple[str]):
        """
        Check if a file in the current tmp folder contains expected content.
        """
        temp = os.path.join(self.__class__.tmp, 'temp.pdf')
        with pikepdf.Pdf.open(os.path.join(self.__class__.tmp, filename)) as pdf:
            pdf.save(temp, qdf=True, static_id=True, compress_streams=False,
                            stream_decode_level=pikepdf.StreamDecodeLevel.all)
        ok, content = self._check_file_content(temp, expected)
        self.assertTrue(ok, f'expectent content {content} missing in {filename}')

    def _assert_file_size(self, filename, size, tolerance=0.05):
        """
        Check if a file in the current tmp folder have the expected size
        at a given tolerance.
        """
        s = os.stat(os.path.join(self.__class__.tmp, filename))
        msg = "{} is {}b but is expected to be {} \u00B1 {}".format(
            filename, s.st_size, size, size * tolerance
        )
        self.assertLess(abs(s.st_size - size) / size, tolerance, msg=msg)

    def _iconview(self):
        return self._app().child(cls="GtkIconView")

    def _icons(self):
        """Return the list of page icons"""
        return self._find_by_role("icon", self._iconview())

    def _popupmenu(self, page, action):
        """Run an action on a give page using the popup menu"""
        if page is None:
            self._app().keyCombo("<shift>F10")
        else:
            self._icons()[page].click(button=3)
        popupmenu = self._iconview().child(cls="GtkPopoverMenu")
        if not isinstance(action, str):
            for submenu in action[:-1]:
                # Nested submenus open on hover, a click opens them too
                popupmenu.menu(submenu).click()
            action = action[-1]
        button = popupmenu.menuItem(action)
        self._wait_cond(lambda: button.sensitive)
        button.click()

    def _process(self):
        return self.__class__.pdfarranger.process

    def _import_file(self, filename, open_action=False):
        """Try to import a file with a file chooser and return that file chooser object"""
        self._mainmenu("Open" if open_action else "Import")
        filechooser = self._app().child(cls="GtkFileChooserDialog")
        filechooser.keyCombo("<ctrl>L")
        # Typing would be disturbed by the asynchronous auto-completion of GTK 4
        location = [n for n in filechooser.findChildren(roleName="text-box") if n.focused][0]
        location.text = os.path.abspath(filename)
        ob = filechooser.button("Open")
        self._wait_cond(lambda: ob.sensitive)
        location.keyCombo("enter")
        return filechooser

    def _save_as_chooser(self, filebasename, expected=None):
        """
        Fill and validate a Save As file chooser.
        The file chooser is supposed to be already open.
        """
        if expected is None:
            expected = [filebasename]
        filechooser = self._app().child(cls="GtkFileChooserDialog")
        tmp = self.__class__.tmp
        filename = os.path.join(tmp, filebasename)
        filechooser.child(roleName="text-box").text = filename
        saveb = filechooser.button("Save")
        self._wait_cond(lambda: saveb.sensitive)
        filechooser.button("Save").click()
        # Check files have been created
        for e in expected:
            self._wait_cond(lambda: os.path.isfile(os.path.join(tmp, e)))
        self._wait_cond(lambda: filechooser.dead)
        self._wait_saving()

    def _scale_selected(self, scale):
        app = self._app()
        app.keyCombo("S")
        dialog = app.child(roleName="dialog")
        relative = self._find_by_role("radio", dialog, show_only=True)[1]
        relative.click()
        rawinput.keyCombo("Tab")
        rawinput.typeText(str(scale))
        dialog.child(name="OK").click()
        self._wait_cond(lambda: dialog.dead)

    @staticmethod
    def _zoom(widget, n_events, zoom_in):
        """Zoom in/out with ctrl + mouse scroll wheel"""
        button = 4 if zoom_in else 5
        rawinput.holdKey("Control_L")
        for __ in range(n_events):
            widget.click(button=button)
        rawinput.releaseKey("Control_L")

    def _config(self):
        """Get config from config file used in test"""
        config = configparser.ConfigParser()
        config.read(self.__class__.config_file)
        return config

    def _quit(self):
        self._iconview().grabFocus()
        self._iconview().keyCombo("<ctrl>q")

    def _quit_without_saving(self):
        self._quit()
        dialog = self._app().child(cls="GtkMessageDialog")
        dialog.child(name="Don’t Save").click()
        # check that process actually exit
        self._process().wait(timeout=22)

    default_config = """
                     [window]
                     width = 580
                     height = 600
                     [preferences]
                     content-loss-warning = False
                     """

    @classmethod
    def setUpClass(cls):
        cls.pdfarranger = None
        cls.tmp = tempfile.mkdtemp()
        os.environ["APPDATA"] = cls.tmp
        os.makedirs(os.path.join(cls.tmp, "pdfarranger"))
        cls.config_file = os.path.join(os.environ["APPDATA"], "pdfarranger", "config.ini")
        config = configparser.ConfigParser()
        config.read_string(cls.default_config)
        if hasattr(cls, "test_config"):
            config.read_string(cls.test_config)
        with open(cls.config_file, "w") as f:
            config.write(f)

    def setUp(self):
        group("Running " + self.id())

    def tearDown(self):
        endgroup()

    @classmethod
    def tearDownClass(cls):
        if cls.pdfarranger:
            cls.pdfarranger.kill()
        if cls.tmp:
            shutil.rmtree(cls.tmp)


def with_config(test_config):
    """Decorator for test batch specific configuration settings

    test_config is the config.ini content to be applied on top of the default
    config defined in PdfArrangerTest.default_config
    """
    def f(cls):
        cls.test_config = test_config
        return cls
    return f


class TestBatch01(PdfArrangerTest):
    """test batch for cli flags """

    def test_01_cli_version(self):
        """test version flag"""
        self._start(["--version"], gtk_check=False)
        time.sleep(0.5)
        stdout = self._get_stdout()
        print(stdout)
        self.assertIn("pikepdf", stdout)
        self.assertIn("libqpdf", stdout)
        self.assertIn("OS-", stdout)
        self.assertIn("OS_Version-", stdout)


@with_config("""[preferences]
                content-loss-warning=True""")
class TestBatch02(PdfArrangerTest):
    def test_01_import_img(self):
        self._start(["data/screenshot.png"])
        # Handle the "content loss warning" dialog
        dialog = self._find_by_role("dialog")[-1]
        check_box = self._find_by_role("checkbox", dialog)[-1]
        check_box.click()  # Don't show this dialog again
        self._wait_cond(lambda: check_box.checked)
        dialog.button("OK").click()
        self._wait_cond(lambda: dialog.dead)

    def test_02_properties(self):
        self._mainmenu("Edit Properties")
        dialog = self._app().child(roleName="dialog")
        creatorlab = dialog.child(roleName="cell", name="Creator")
        creatorid = creatorlab.parent.children.index(creatorlab) + 1
        creatorval = creatorlab.parent.children[creatorid]
        creatorval.keyCombo("enter")
        rawinput.typeText('["Frodo", "Sam"]')
        dialog.child(name="OK").click()
        self._mainmenu("Edit Properties")
        dialog = self._app().child(roleName="dialog")
        rawinput.keyCombo("Tab")
        rawinput.keyCombo("enter")
        rawinput.typeText('Memories')
        rawinput.keyCombo("enter")
	# FIXME: depending on where the test is ran the previous enter close
	# the dialog or do not close it.
        try:
            dialog.child(name="OK").click()
        except Exception:
            print("'Edit Properties dialog' closed by 'enter'.")
        self._wait_cond(lambda: dialog.dead)

    def test_03_zoom(self):
        app = self._app()
        zoomoutb = app.child(description="Zoom Out")
        zoominb = app.child(description="Zoom In")
        # maximum dezoom whatever the initial zoom level
        for _ in range(10):
            time.sleep(0.5)
            zoomoutb.click()
        for _ in range(3):
            time.sleep(0.5)
            zoominb.click()

    def test_04_rotate_undo(self):
        app = self._app()
        # Nothing selected. With dogtail keys typed in test_02 sometimes reached the main
        # window ("m" = zoom to fit, which selects a page)
        self._assert_selected("", 0)
        app.keyCombo("<ctrl>a")  # select all
        self._assert_selected("1", 1)
        app.keyCombo("<ctrl>Left")  # rotate left
        app.keyCombo("<ctrl>z")  # undo
        app.keyCombo("<ctrl>y")  # redo
        app.keyCombo("<ctrl>a")
        app.keyCombo("<ctrl>Right")  # rotate right
        app.keyCombo("<ctrl>Right")  # rotate right
        self._assert_page_size(199.5, 308.0)

    def test_05_duplicate(self):
        self._popupmenu(0, "Duplicate")
        app = self._app()
        self.assertEqual(len(self._icons()), 2)
        self._app().child(cls="GtkIconView").grabFocus()
        app.keyCombo("<ctrl>a")
        app.keyCombo("<ctrl>c")
        for __ in range(3):
            app.keyCombo("<ctrl>v")
        self.assertEqual(len(self._icons()), 8)
        app.keyCombo("Right")
        app.keyCombo("Left")
        app.keyCombo("Down")
        self._assert_selected("4", 1)
        app.keyCombo("Up")
        self._assert_selected("2", 1)

    def test_06_crop_margins(self):
        self._popupmenu(None, ["Select", "Select Odd Pages"])
        self._assert_selected("1, 3, 5, 7", 4)
        self._popupmenu(0, "Crop Margins…")
        dialog = self._app().child(roleName="dialog")
        dialog.child(name="Show values").click()
        time.sleep(0.2)  # Avoid 'GTK_IS_RANGE (range)' failed
        croppanel = dialog
        # Same order as with GTK 3 which listed the children of a Gtk.Grid in reverse order
        cropbuttons = self._find_by_role("spin-button", croppanel)[::-1]
        for i in range(4):
            cropbuttons[i].click()
            time.sleep(0.5)
            cropbuttons[i].text = str((i+1)*4)
        dialog.child(name="OK").click()
        # TODO: find the condition which could replace this ugly sleep
        time.sleep(0.5)
        self._wait_cond(lambda: dialog.dead)

    def test_07_split_page(self):
        lp = self._app().child(cls="GtkIconView")
        lp.grabFocus()
        lbefore = len(self._icons())
        self._popupmenu(0, ["Select", "Select Even Pages"])
        self._assert_selected("2, 4, 6, 8", 4)
        self._mainmenu(["Edit", "Split Pages…"])
        dialog = self._app().child(roleName="dialog")
        dialog.child(name="OK").click()
        self._wait_cond(lambda: dialog.dead)
        self.assertEqual(len(self._icons()), lbefore + 4)

    def test_08_zoom_pages(self):
        self._app().child(cls="GtkIconView").keyCombo("Home")
        self._assert_selected("1", 1)
        self._app().keyCombo("f")
        self._app().keyCombo("f")
        self._mainmenu(["View", "Zoom Out"])
        # Zoom level is now 0 and that's what will be saved to config.ini and
        # used by next batches

    def test_09_save_as(self):
        self._mainmenu("Save")
        self._save_as_chooser("foobar.pdf")

    def test_10_reverse(self):
        self._popupmenu(0, ["Select", "Same Page Format"])
        self._assert_selected("1, 4, 7, 10", 4)
        self._popupmenu(0, ["Select", "All From Same File"])
        self._assert_selected("1-12", 12)
        self._popupmenu(0, "Reverse Order")

    def test_11_quit(self):
        self._mainmenu("Quit")
        dialog = self._app().child(cls="GtkMessageDialog")
        dialog.child(name="Cancel").click()
        self._app().keyCombo("<ctrl>s")
        self._wait_saving()
        self._quit()
        # check that process actually exit
        self._process().wait(timeout=22)
        self.assertEqual(self._config()["preferences"]["content-loss-warning"], "False")


class TestBatch03(PdfArrangerTest):
    def test_01_open_empty(self):
        self._start()

    def test_02_import(self):
        filechooser = self._import_file("tests/test.pdf")
        self._wait_cond(lambda: filechooser.dead)
        self.assertEqual(len(self._icons()), 2)

    def test_03_blank_page(self):
        self._popupmenu(0, ["Insert Blank Page…"])
        dialog = self._app().child(roleName="dialog")
        dialog.child(name="OK").click()
        self._wait_cond(lambda: len(self._icons()) == 3)

    def test_04_paste_and_resize_overlay(self):
        self._popupmenu(0, ["Copy"])
        self._popupmenu(1, ["Paste Special", "Paste As Overlay…"])
        dialog = self._app().child(roleName="dialog")
        da = dialog.child(cls="GtkDrawingArea")
        # The page (Letter) is centered in the drawing area with a padding of 25
        page_w, page_h = 215.9, 279.4
        zoom = min((da.size[0] - 50) / page_w, (da.size[1] - 50) / page_h)
        top_left = (da.position[0] + (da.size[0] - page_w * zoom) / 2 + 1,
                    da.position[1] + (da.size[1] - page_h * zoom) / 2 + 1)
        center = da.position[0] + da.size[0] / 2, da.position[1] + da.size[1] / 2
        self._wait_cond(lambda: da.sensitive)
        rawinput.drag(top_left, center)
        dialog.child(name="OK").click()
        self._wait_cond(lambda: dialog.dead)

    def test_05_cropborder(self):
        self._popupmenu(1, "Crop White Borders")
        small_size = self._page_size(1)
        self._popupmenu(0, "Crop White Borders")
        large_size = self._page_size(0)
        width_ratio = small_size[0] / large_size[0]
        self.assertAlmostEqual(width_ratio, 0.5, places=1)

    def test_06_paste_and_move_overlay(self):
        app = self._app()
        app.keyCombo("<ctrl>c")
        app.keyCombo("End")
        app.keyCombo("<shift><ctrl>o")
        dialog = self._app().child(roleName="dialog")
        dialog.child(name="Show values").click()
        time.sleep(0.2)  # Avoid 'GTK_IS_RANGE (range)' failed
        # Same order as with GTK 3 which listed the children of a Gtk.Grid in reverse order
        spinbtns = self._find_by_role("spin-button", dialog)[::-1]
        spinbtns[0].click()
        spinbtns[0].text = "10"
        spinbtns[1].click()
        spinbtns[1].text = "15"
        dialog.child(name="OK").click()
        self._wait_cond(lambda: dialog.dead)

    def test_07_past_underlay(self):
        """Past a page with overlay under an other page"""
        app = self._app()
        app.keyCombo("<ctrl>c")
        app.keyCombo("Home")
        app.keyCombo("<shift><ctrl>u")
        dialog = self._app().child(roleName="dialog")
        dialog.child(name="OK").click()
        self._wait_cond(lambda: dialog.dead)

    def test_08_clear(self):
        self._popupmenu(1, "Delete")
        self.assertEqual(len(self._icons()), 2)

    def test_09_export(self):
        self._mainmenu(["Export", "Export All Pages to Individual Files…"])
        self._save_as_chooser(
            "alltosingle.pdf", ["alltosingle.pdf", "alltosingle-002.pdf"]
        )
        self._assert_file_size("alltosingle.pdf", 1800)
        self._assert_file_size("alltosingle-002.pdf", 1544)
        self._assert_page_content("alltosingle.pdf", (
            b'1 0 0 rg 530 180 m 70 180 l 300 580 l h 530 180 m B',
            b'  /BBox [', b'    68\n', b'    179\n', b'    532\n', b'    582\n',
            b'1 0 0 rg 530 180 m 70 180 l 300 580 l h 530 180 m B'))
        self._assert_page_content("alltosingle.pdf", (
            b'  /BBox [', b'    0\n', b"    0\n", b'    612\n', b'    792\n',
            b'0 1 0 rg 530 180 m 70 180 l 300 580 l h 530 180 m B'))

    def test_10_about(self):
        self._mainmenu("About")
        dialog = self._app().child(cls="GtkAboutDialog")
        # The GTK 4 about dialog has no close button but the one of its title bar
        dialog.child(roleName="button", icon="window-close-symbolic").click()
        self._wait_cond(lambda: dialog.dead)

    def test_11_quit(self):
        self._quit_without_saving()


class TestBatch04(PdfArrangerTest):
    """Test encryption"""
    def test_01_open_encrypted(self):
        filename = os.path.join(self.__class__.tmp, "other_encrypted.pdf")
        shutil.copyfile("tests/test_encrypted.pdf", filename)
        self._start([filename])
        dialog = self._app().child(roleName="dialog")
        passfield = dialog.child(roleName="text-box")
        passfield.text = "foobar"
        dialog.child(name="OK").click()
        self._wait_cond(lambda: dialog.dead)

    def test_02_import_wrong_pass(self):
        filechooser = self._import_file("tests/test_encrypted.pdf")
        dialog = self._app().child(roleName="dialog", name="Password required")
        passfield = dialog.child(roleName="text-box")
        passfield.text = "wrong"
        dialog.child(name="OK").click()
        self._wait_cond(lambda: dialog.dead)
        dialog = self._app().child(roleName="dialog", name="Password required")
        dialog.child(name="Cancel").click()
        self._wait_cond(lambda: dialog.dead)
        self._wait_cond(lambda: filechooser.dead)
        self.assertEqual(len(self._icons()), 2)

    def test_03_quit(self):
        app = self._app()
        app.keyCombo("<ctrl>z")  # undo
        app.keyCombo("<ctrl>y")  # redo
        self._quit()
        dialog = self._app().child(cls="GtkMessageDialog")
        dialog.child(name="Save").click()
        filechooser = self._app().child(cls="GtkFileChooserDialog")
        filechooser.button("Save").click()
        dialog = self._app().child(cls="GtkMessageDialog")
        dialog.child(name="Replace").click()
        # check that process actually exit
        self._process().wait(timeout=22)


class TestBatch05(PdfArrangerTest):
    """Check the size of duplicated and scaled pages"""
    def test_01_import_pdf(self):
        self._start(["tests/test.pdf"])

    def test_02_duplicate(self):
        app = self._app()
        app.keyCombo("Down")
        self._popupmenu(0, ["Duplicate"])
        app.keyCombo("Right")

    def test_03_scale(self):
        self._scale_selected(200)
        self._app().keyCombo("<ctrl>Left")  # rotate left
        self._assert_selected("2", 1)
        self._assert_page_size(558.8, 431.8)

    def test_04_export(self):
        app = self._app()
        app.keyCombo("<ctrl>a")  # select all
        self._mainmenu(["Export", "Export Selection to a Single File…"])
        self._save_as_chooser("scaled.pdf")
        self._popupmenu(0, "Delete")

    def test_05_import(self):
        filename = os.path.join(self.__class__.tmp, "scaled.pdf")
        filechooser = self._import_file(filename)
        self._wait_cond(lambda: filechooser.dead)
        self.assertEqual(len(self._icons()), 3)
        app = self._app()
        self._app().child(cls="GtkIconView").grabFocus()
        app.keyCombo("Right")
        app.keyCombo("Right")
        self._assert_selected("2", 1)
        self._assert_page_size(558.8, 431.8)
        self._quit_without_saving()


class TestBatch06(PdfArrangerTest):
    """Test booklet and blank pages"""
    def test_01_import_pdf(self):
        self._start(["tests/test.pdf"])

    def test_02_blank_page(self):
        self._popupmenu(None, ["Select", "Select All"])
        self._popupmenu(0, ["Crop White Borders"])
        self._scale_selected(150)
        self._popupmenu(0, ["Insert Blank Page…"])
        dialog = self._app().child(roleName="dialog")
        dialog.child(name="OK").click()
        self._wait_cond(lambda: len(self._icons()) == 3)

    def test_03_booklet(self):
        self._popupmenu(0, ["Select", "Select All"])
        self._popupmenu(0, ["Booklet", "Generate (imposition)"])
        self._wait_cond(lambda: len(self._icons()) == 2)
        self._app().child(cls="GtkIconView").keyCombo("Home")
        self._assert_page_size(491.1, 213.3)
        self._app().child(cls="GtkIconView").keyCombo("End")
        self._assert_page_size(491.1, 213.3)

    def test_04_crop_white_border(self):
        # Test selection with shift+arrow
        self._app().child(cls="GtkIconView").grabFocus()
        self._app().child(cls="GtkIconView").keyCombo("<shift>Left")
        self._assert_selected("1-2", 2)
        self._popupmenu(0, ["Crop White Borders"])
        self._assert_page_size(245.2, 213.3, 0)
        self._assert_page_size(245.2, 213.3, 1)

    def test_05_split_booklet(self):
        self._popupmenu(0, ["Select", "Select All"])
        self._popupmenu(0, ["Booklet", "Generate (imposition)"])
        self._popupmenu(0, ["Select", "Select All"])
        self._popupmenu(0, ["Booklet", "Split (unimposition)"])
        # OK OK hear me out generating the booklet took 2 pages and made it 2 after the process
        # by adding two blank pages at the end. So we should have 4 now.
        # They should have 245.2x213.3mm size like in test_04 because
        # test.pdf is only loaded once for all operations.
        self._wait_cond(lambda: len(self._icons()) == 4)
        self._app().child(cls="GtkIconView").keyCombo("Home")
        self._assert_page_size(245.2, 213.3)
        self._app().child(cls="GtkIconView").keyCombo("End")
        self._assert_page_size(245.2, 213.3)

    def test_06_buggy_exif(self):
        """Test img2pdf import with buggy EXIF rotation"""
        if not check_img2pdf([0,4,2]):
            print("Ignoring test_05_buggy_exif, img2pdf too old")
            return
        filechooser = self._import_file("tests/1x1.jpg")
        self._wait_cond(lambda: filechooser.dead)
        self.assertEqual(len(self._icons()), 5)

    def test_07_quit(self):
        self._quit_without_saving()


class TestBatch07(PdfArrangerTest):
    """Test hide margins and merge pages"""
    def test_01_import_pdf(self):
        self._start(["tests/test.pdf"])

    def test_02_merge_pages(self):
        self._app().keyCombo("<ctrl>a")
        self._popupmenu(0, "Merge Pages…")
        dialog = self._app().child(roleName="dialog")
        dialog.child(name="OK").click()
        self._wait_cond(lambda: dialog.dead)

    def test_03_crop_margins(self):
        self._app().keyCombo("<ctrl>a")
        self._popupmenu(0, "Crop Margins…")
        dialog = self._app().child(roleName="dialog")
        croppanel = dialog
        cropbuttons = self._find_by_role("spin-button", croppanel)
        dialog.child(name="Show values").click()
        for i in range(4):
            cropbuttons[i].typeText("2")
        dialog.child(name="OK").click()
        self._wait_cond(lambda: dialog.dead)
        self._assert_page_size(414.5, 268.2)

    def test_04_hide_margins(self):
        self._app().keyCombo("<ctrl>a")
        self._assert_selected("1", 1)
        self._app().keyCombo("H")
        dialog = self._app().child(roleName="dialog")
        da = dialog.child(cls="GtkDrawingArea")
        page_x = da.position[0] + 25  # 25 = padding in DrawingAreaWidget
        page_width = da.size[0] - 50
        x_center = da.position[0] + da.size[0] / 2
        y_center = da.position[1] + da.size[1] / 2
        self._wait_cond(lambda: da.sensitive)
        for button in ["Apply", "Revert", "Apply"]:
            rawinput.drag((page_x, y_center), (page_x + page_width * 0.8, y_center))
            rawinput.drag((page_x + page_width * 0.9, y_center), (page_x + page_width * 0.3, y_center))
            dialog.child(name=button).click()
        hidepanel = dialog
        # Same order as with GTK 3 which listed the children of a Gtk.Grid in reverse order
        hidebuttons = self._find_by_role("spin-button", hidepanel)[::-1]
        hidebuttons[2].text = str(round(float(hidebuttons[2].text) / 10) * 10)
        hidebuttons[3].text = str(round(float(hidebuttons[3].text) / 10) * 10)
        self.assertEqual(hidebuttons[2].text, "60")
        self.assertEqual(hidebuttons[3].text, "20")
        self._zoom(da, 15, zoom_in=True)
        rawinput.drag((x_center, y_center), (x_center + 10, y_center + 20),  button=2)  # pan view
        self._zoom(da, 15, zoom_in=False)
        dialog.child(name="OK").click()
        self._wait_cond(lambda: dialog.dead)

    def test_05_export(self):
        self._popupmenu(0, ["Select", "Select All"])
        self._mainmenu(["Export", "Export Selection to a Single File…"])
        self._save_as_chooser("hide.pdf")
        self._assert_file_size("hide.pdf", 1726)

    def test_06_merge_pages(self):
        self._popupmenu(0, ["Select", "Select All"])
        self._popupmenu(0, "Merge Pages…")
        dialog = self._app().child(roleName="dialog")
        orderpanel = dialog.child(name="Page Order")
        # Same order as with GTK 3 which listed the children of a Gtk.Grid in reverse order
        radiobuttons = self._find_by_role("radio", orderpanel)[::-1]
        radiobuttons[0].click()
        radiobuttons[2].click()
        radiobuttons[4].click()
        dialog.child(name="OK").click()
        self._wait_cond(lambda: dialog.dead)
        self._assert_page_size(829.1, 268.2)

    def test_07_quit(self):
        self._quit_without_saving()


class TestBatch08(PdfArrangerTest):
    """Test extracting of images and text"""
    def test_01_import_pdf(self):
        self._start(["tests/test_raster_image_text.pdf"])

    def test_02_explode_images(self):
        self._popupmenu(1, ["Select", "Select All"])
        all_selected = all([icon.selected for icon in self._icons()])
        self._wait_cond(lambda: all_selected)
        self._popupmenu(1, ["Extract", "Explode into Images"])
        self._wait_cond(lambda: len(self._icons()) == 5)

    def test_03_copy_and_paste_image(self):
        """Copy image from page which has one image"""
        self._icons()[0].click(button=1)
        self._popupmenu(0, ["Extract", "Copy Image"])
        self._app().keyCombo("<ctrl>v")
        self._wait_cond(lambda: len(self._icons()) == 6)

    def test_04_copy_and_paste_image(self):
        """Try to copy image from page which has two images"""
        self._popupmenu(2, ["Extract", "Copy Image"])
        filler = self._app().child(cls="GtkMessageDialog")
        filler.child(name="OK").click()
        self._wait_cond(lambda: filler.dead)
        self._popupmenu(1, ["Paste After"])
        self._wait_cond(lambda: len(self._icons()) == 7)

    def test_05_copy_text(self):
        """Copy text "tests/test_raster_image_text.pdf" from pdf"""
        self._popupmenu(0, ["Extract", "Copy Text"])
        self._app().keyCombo("<ctrl>v")
        self._wait_cond(lambda: len(self._icons()) == 9)

    def test_06_quit(self):
        self._quit_without_saving()


class TestBatch09(PdfArrangerTest):
    """Test Open action"""

    def test_01_open_empty(self):
        self._start()

    def test_02_open(self):
        filechooser = self._import_file("tests/test.pdf", open_action=True)
        self._wait_cond(lambda: filechooser.dead)

    def test_03_open_again(self):
        """Create a new pdfarranger instance"""
        self.assertEqual(len(self._apps()), 1)
        filechooser = self._import_file("tests/test.pdf", open_action=True)
        self._wait_cond(lambda: filechooser.dead)
        self._wait_cond(lambda: len(self._apps()) == 2)

    def test_04_quit(self):
        """Quit the second instance"""
        second = self._apps()[-1]
        iconview = second.child(cls="GtkIconView")
        iconview.grabFocus()
        iconview.keyCombo("<ctrl>q")
        self._wait_cond(lambda: len(self._apps()) == 1)
        self.assertEqual(self._apps()[0].pid, self._process().pid)

    def test_05_quit(self):
        """Quit the first instance"""
        self._quit()
        self._process().wait(timeout=22)


class TestBatch10(PdfArrangerTest):
    """Test password workflow"""

    def test_01_keep_password(self):
        """Test with export without disabling password"""
        self._start(["tests/test_encrypted.pdf"])
        dialog = self._app().child(roleName="dialog")
        passfield = dialog.child(roleName="text-box")
        passfield.text = "foobar"
        dialog.child(name="OK").click()
        self._wait_cond(lambda: dialog.dead)
        self._mainmenu("Save As…")
        self._save_as_chooser("encrypted.pdf", ["encrypted.pdf"] )
        with warnings.catch_warnings(record=True) as w:
            with pikepdf.open(os.path.join(self.__class__.tmp, "encrypted.pdf"), password="foobar"):
                pass
        # there should be no warning that no password was needed to open this PDF
        self.assertEqual(len(w), 0)

    def test_02_disable_password(self):
        """Test export with password disabled"""
        self._mainmenu("Password")
        self._mainmenu("Save As…")
        self._save_as_chooser("unencrypted.pdf", ["unencrypted.pdf"])
        with pikepdf.open(os.path.join(self.__class__.tmp, "unencrypted.pdf")):
            # there should be no pikepdf._core.PasswordError
            pass

    def test_03_enable_password(self):
        """Test export with a password set"""
        self._mainmenu("Password")
        dialog = self._app().child(roleName="dialog")
        passfield = dialog.child(roleName="text-box")
        passfield.text = "foobar"
        dialog.child(name="OK").click()
        self._wait_cond(lambda: dialog.dead)
        self._mainmenu("Save As…")
        self._save_as_chooser("encrypted2.pdf", ["encrypted2.pdf"] )
        with warnings.catch_warnings(record=True) as w:
            with pikepdf.open(os.path.join(self.__class__.tmp, "encrypted2.pdf"), password="foobar"):
                pass
        # there should be no warning that no password was needed to open this PDF
        self.assertEqual(len(w), 0)

    def test_04_quit(self):
        # Quit instead of letting tearDownClass kill the process, else coverage data is lost
        self._quit()
        self._process().wait(timeout=22)

class TestBatch11(PdfArrangerTest):
    """Test show-save-warnings config setting and metadata"""

    def test_01_save_and_disable_warning(self):
        """Show warning discarded metadata (default)"""
        self._start(["tests/test_metadata1.pdf"])
        self._mainmenu("Save")
        self._save_as_chooser("output1.pdf")
        alert = self._app().child(cls="GtkMessageDialog")
        alert.child(name="Saving produced some warnings")
        check_box = self._find_by_role("checkbox", alert)[0]
        check_box.click()  # Don't show warnings when saving again
        self._wait_cond(lambda: check_box.checked)
        alert.button("OK").click()
        self._wait_cond(lambda: alert.dead)

    def test_02_save_without_warning(self):
        """Don't show warning discarded metadata"""
        self._mainmenu("Save")
        self._wait_saving()

    def test_03_retain_metadata(self):
        """Merge metadata into first file and don't overwrite from info dict"""
        filechooser = self._import_file("tests/test_metadata2.pdf")
        self._wait_cond(lambda: filechooser.dead)
        self._mainmenu("Save As…")
        self._save_as_chooser("output2.pdf", ["output2.pdf"])
        with pikepdf.Pdf.open(os.path.join(self.__class__.tmp, "output2.pdf")) as pdf:
            del pdf.docinfo["/Producer"]  # pikepdf version will vary
            expected = {
                "/Title": "Title1",
                "/Author": "First; Second",
                "/Subject": "Subject2",
                "/Custom": "info dict entry",
            }
            if not have_pikepdf8():
                del expected["/Custom"]
            self.assertDictEqual(dict(pdf.docinfo), expected)
            with pdf.open_metadata(False, False) as meta:
                del meta["pdf:Producer"]      # pikepdf version will vary
                del meta["xmp:MetadataDate"]  # will vary
                exptected = {
                    # xmp metadata with info dict equivalents
                    "{http://purl.org/dc/elements/1.1/}title": "Title1",
                    "{http://purl.org/dc/elements/1.1/}creator": ["First", "Second"],
                    "{http://purl.org/dc/elements/1.1/}description": "Subject2",
                    # xmp metadata without info dict equivalents
                    "{http://purl.org/dc/elements/1.1/}identifier": "ID1",
                    "{http://purl.org/dc/elements/1.1/}source": "Source2",
                    "{http://ns.adobe.com/xap/1.0/}label": "Label1",
                }
                self.assertDictEqual(dict(meta), exptected)

    def test_04_quit(self):
        """Test config settings persistence"""
        self._quit()
        self._process().wait(timeout=22)
        self.assertEqual(self._config()["preferences"]["show-save-warnings"], "False")


class TestBatch12(PdfArrangerTest):
    """Test printing"""

    def test_01_open_documents(self):
        self._start(["data/screenshot.png", "tests/test.pdf", "tests/test_metadata1.pdf"])
        # Remove last page
        self._popupmenu(3, ["Cut"])

    def test_02_print_all_to_pdf(self):
        """Print with Gtk.PrintUnixDialog"""
        self._mainmenu(["Print…"])
        print_dialog = self._app().child(roleName="dialog")
        print_dialog.grabFocus()
        print_to_file = print_dialog.child(name="Print to File")
        print_to_file.grabFocus()
        print_to_file.click()
        rawinput.keyCombo("Tab")
        # Open "file chooser" to set the output name
        rawinput.keyCombo("enter")
        filechooser = self._app().child(cls="GtkFileChooserDialog")
        output = os.path.join(self.__class__.tmp, 'output.pdf')
        filechooser.child(roleName="text-box").text = output
        # The button is named "Select" with GTK 3
        filechooser.button("Save").click()
        self._wait_cond(lambda: filechooser.dead)
        print_dialog.button("Print").click()
        self._wait_cond(lambda: print_dialog.dead)
        # Import the printed pdf
        filechooser = self._import_file(output)
        self._wait_cond(lambda: filechooser.dead)
        self.assertEqual(len(self._icons()), 6)

    def test_03_quit(self):
        self._quit_without_saving()


class TestBatch13(PdfArrangerTest):
    """Test export as jpg images"""

    def test_01_import_pdf(self):
        self._start(["tests/test.pdf"])

    def test_02_export_as_png(self):
        """Export image at default 150 pixels/inch"""
        self._popupmenu(None, ["Select", "Select All"])
        self._mainmenu(["Export", "Export Selection to JPG Images…"])
        dialog = self._app().child(roleName="dialog", name="Image Export")
        dialog.button("OK").click()
        self._wait_cond(lambda: dialog.dead)
        self._save_as_chooser("image-001.jpg")

    def test_03_import_png(self):
        """Import the two images that were created"""
        tmp = self.__class__.tmp
        filename = os.path.join(tmp, "image-001.jpg")
        filechooser = self._import_file(filename)
        self._wait_cond(lambda: filechooser.dead)
        filename = os.path.join(tmp, "image-002.jpg")
        filechooser = self._import_file(filename)
        self._wait_cond(lambda: filechooser.dead)
        self.assertEqual(len(self._icons()), 4)
        self._app().child(cls="GtkIconView").grabFocus()
        self._app().keyCombo("End")
        self._assert_page_size(215.9, 279.4)

    def test_04_quit(self):
        self._quit_without_saving()


class TestBatch14(PdfArrangerTest):
    """Test export as png images"""

    def test_01_import_pdf(self):
        self._start(["tests/test.pdf"])

    def test_02_export_as_png(self):
        """Export image at default 150 pixels/inch"""
        self._popupmenu(None, ["Select", "Select All"])
        self._mainmenu(["Export", "Export Selection to PNG Images…"])
        dialog = self._app().child(roleName="dialog", name="Image Export")
        dialog.button("OK").click()
        self._wait_cond(lambda: dialog.dead)
        self._save_as_chooser("image-001.png")

    def test_03_close(self):
        """Test close application"""
        self._app().child(cls="GtkIconView").grabFocus()
        self._app().keyCombo("<ctrl>W")
        self.assertEqual(len(self._icons()), 0)

    def test_04_import_png(self):
        """Import the two images that were created"""
        tmp = self.__class__.tmp
        filename1 = os.path.join(tmp, "image-001.png")
        filename2 = os.path.join(tmp, "image-002.png")
        filechooser = self._import_file(filename1)
        self._wait_cond(lambda: filechooser.dead)
        filechooser = self._import_file(filename2)
        self._wait_cond(lambda: filechooser.dead)
        self.assertEqual(len(self._icons()), 2)
        self._app().child(cls="GtkIconView").grabFocus()
        self._app().keyCombo("End")
        self._assert_page_size(215.9, 279.4)

    def test_05_quit(self):
        self._quit_without_saving()


class TestBatch15(PdfArrangerTest):
    """Test export as Rasterized PDF"""

    def test_01_import_pdf(self):
        self._start(["tests/test.pdf"])

    def test_02_export_as_pdf(self):
        """Export image at 150 pixels/inch as optimized greyscale"""
        self._mainmenu("Preferences")
        dialog = self._app().child(roleName="dialog")
        imagepanel = dialog.child(name="Image Export")
        checkboxes = self._find_by_role("checkbox", imagepanel)
        checkboxes[0].click()  # Greyscale
        checkboxes[1].click()  # Optimize
        self._wait_cond(lambda: checkboxes[0].checked and checkboxes[1].checked)
        dialog.child(name="OK").click()
        self._wait_cond(lambda: dialog.dead)
        self._popupmenu(1, ["Rotate Left"])
        self._app().child(cls="GtkIconView").grabFocus()
        self._popupmenu(None, ["Select", "Select All"])
        self._mainmenu(["Export", "Export Selection to Rasterized PDF (png)…"])
        dialog = self._app().child(roleName="dialog", name="Image Export")
        dialog.button("OK").click()
        self._wait_cond(lambda: dialog.dead)
        self._save_as_chooser("pdf-image-001.pdf")

    def test_03_import_png(self):
        """Import the pdf that was created"""
        tmp = self.__class__.tmp
        filename = os.path.join(tmp, "pdf-image-001.pdf")
        filechooser = self._import_file(filename)
        self._wait_cond(lambda: filechooser.dead)
        self.assertEqual(len(self._icons()), 4)
        self._app().child(cls="GtkIconView").grabFocus()
        self._app().keyCombo("End")
        self._assert_page_size(279.4, 215.9)

    def test_04_quit(self):
        self._quit_without_saving()


class TestBatch16(PdfArrangerTest):
    """Test find text"""

    def test_01_import_pdf(self):
        self._start(["tests/test_raster_image_text.pdf"])

    def test_02_split_page(self):
        self._popupmenu(0, ["Split Pages…"])
        dialog = self._app().child(roleName="dialog")
        dialog.child(name="OK").click()
        self._wait_cond(lambda: dialog.dead)
        self.assertEqual(len(self._icons()), 3)

    def test_03_paste_as_overlay(self):
        self._popupmenu(0, ["Copy"])
        self._popupmenu(2, ["Paste Special", "Paste As Overlay…"])
        dialog = self._app().child(roleName="dialog")
        dialog.child(name="OK").click()
        self._wait_cond(lambda: dialog.dead)

    def test_04_find_prev(self):
        rawinput.keyCombo("<ctrl>F")
        rawinput.typeText("tests")
        rawinput.keyCombo("<shift>F3")
        time.sleep(0.3)
        self._assert_selected("3", 1)

    def test_05_find_next(self):
        rawinput.keyCombo("<ctrl>A")
        rawinput.typeText("tes")
        rawinput.keyCombo("enter")
        time.sleep(0.3)
        rawinput.keyCombo("F3")
        time.sleep(0.3)
        self._mainmenu(["Find", "Find Next"])
        time.sleep(0.3)
        self._assert_selected("1", 1)

    def test_06_find_all(self):
        rawinput.keyCombo("<ctrl>A")
        rawinput.typeText("te")
        self._mainmenu(["Find", "Find All"])
        time.sleep(0.3)
        self._assert_selected("1-3", 3)

    def test_07_quit(self):
        rawinput.keyCombo("esc")
        self._quit_without_saving()


class TestBatch17(PdfArrangerTest):
    """Test mouse interactions with the iconview and the select range dialog"""

    def _icon_center(self, page):
        x, y = self._icons()[page].position
        w, h = self._icons()[page].size
        return x + w / 2, y + h / 2

    def _gap_between(self, left, right):
        """Return a point between two icons of the same row"""
        lx, ly = self._icons()[left].position
        lw, lh = self._icons()[left].size
        rx = self._icons()[right].position[0]
        return (lx + lw + rx) / 2, ly + lh / 2

    def test_01_import_pdf(self):
        self._start(["tests/test.pdf", "tests/test.pdf"])
        self._wait_cond(lambda: len(self._icons()) == 4)

    def test_02_select_range(self):
        self._mainmenu(["Select", "Select Range"])
        dialog = self._app().child(roleName="dialog")
        entry = dialog.child(roleName="text-box")
        # Invalid characters and repeated separators are removed while typing
        entry.typeText("1,,3--x4")
        self._wait_cond(lambda: entry.text == "1,3-4")
        dialog.child(name="OK").click()
        self._wait_cond(lambda: dialog.dead)
        self._assert_selected("1, 3-4", 3)

    def test_03_shift_click(self):
        self._icons()[0].click()
        self._assert_selected("1", 1)
        rawinput.holdKey("Shift_L")
        self._icons()[2].click()
        rawinput.releaseKey("Shift_L")
        self._assert_selected("1-3", 3)
        # Ctrl + click toggles the selection of a single page
        rawinput.holdKey("Control_L")
        self._icons()[1].click()
        rawinput.releaseKey("Control_L")
        self._assert_selected("1, 3", 2)

    def test_04_ctrl_click_selected(self):
        # Ctrl + click on a selected page deselects it
        rawinput.holdKey("Control_L")
        self._icons()[2].click()
        rawinput.releaseKey("Control_L")
        self._assert_selected("1", 1)

    def test_05_drag_select(self):
        # Press between two pages and drag to select a range of pages
        rawinput.drag(self._gap_between(0, 1), self._icon_center(3))
        self._wait_cond(lambda: self._status_text().startswith("Selected pages: 2-4"))
        self._assert_selected("2-4", 3)

    def test_06_scroll_and_pan(self):
        iconview = self._iconview()
        iconview.click(button=5)  # scroll down
        iconview.click(button=4)  # scroll up
        rawinput.holdKey("Alt_L")
        iconview.click(button=5)  # scroll one row down
        iconview.click(button=4)  # scroll one row up
        rawinput.releaseKey("Alt_L")
        rawinput.holdKey("Shift_L")
        iconview.click(button=5)  # scroll horizontally
        rawinput.releaseKey("Shift_L")
        self._zoom(iconview, 2, zoom_in=True)
        self._zoom(iconview, 2, zoom_in=False)
        # Pan the view with the middle mouse button
        x, y = iconview.center()
        rawinput.drag((x, y), (x + 10, y + 20), button=2)
        self.assertEqual(len(self._icons()), 4)

    def test_07_drag_and_drop_move(self):
        self._icons()[0].click()
        self._assert_selected("1", 1)
        # Drop page 1 between page 2 and page 3
        rawinput.drag(self._icon_center(0), self._gap_between(1, 2), steps=20)
        self._wait_cond(lambda: self._status_text().startswith("Selected pages: 2 "))
        self.assertEqual(len(self._icons()), 4)
        self._app().keyCombo("<ctrl>z")
        self._wait_cond(lambda: len(self._icons()) == 4)

    def test_08_drag_and_drop_copy(self):
        self._icons()[0].click()
        # Ctrl + drag and drop copies the page
        rawinput.holdKey("Control_L")
        rawinput.drag(self._icon_center(0), self._gap_between(1, 2), steps=20)
        rawinput.releaseKey("Control_L")
        self._wait_cond(lambda: len(self._icons()) == 5)

    def test_09_double_click_zoom(self):
        x, y = self._icon_center(0)
        rawinput.click(x, y)
        rawinput.click(x, y)
        self._assert_selected("1", 1)

    def test_10_fullscreen(self):
        self._mainmenu(["View", "Fullscreen"])
        self._app().keyCombo("F11")
        self.assertEqual(len(self._icons()), 5)

    def test_11_invalid_date(self):
        self._mainmenu("Edit Properties")
        dialog = self._app().child(roleName="dialog")
        createdlab = dialog.child(roleName="cell", name="Created")
        createdid = createdlab.parent.children.index(createdlab) + 1
        createdlab.parent.children[createdid].keyCombo("enter")
        rawinput.typeText("not a date")
        rawinput.keyCombo("enter")
        error = self._app().child(cls="GtkMessageDialog")
        error.button("OK").click()
        self._wait_cond(lambda: error.dead)
        dialog.child(name="OK").click()
        self._wait_cond(lambda: dialog.dead)

    def test_12_quit_empty(self):
        """Quitting with unsaved changes and no pages asks for a confirmation"""
        self._app().keyCombo("<ctrl>a")
        self._app().keyCombo("Delete")
        self._wait_cond(lambda: len(self._icons()) == 0)
        self._quit()
        dialog = self._app().child(cls="GtkMessageDialog")
        dialog.child(name="Quit").click()
        self._process().wait(timeout=22)


class TestBatch18(PdfArrangerTest):
    """Test shift+click on a selection made from the menu"""

    def _click(self, page, *modifiers):
        for modifier in modifiers:
            rawinput.holdKey(modifier)
        self._icons()[page].click()
        for modifier in modifiers:
            rawinput.releaseKey(modifier)
        time.sleep(0.3)

    def _shift_click(self, page):
        self._click(page, "Shift_L")

    def _select_all(self):
        self._app().keyCombo("<ctrl>a")
        self._wait_cond(lambda: "count: 4" in self._status_text())
        self._assert_selected("1-4", 4)

    def test_01_import_pdf(self):
        self._start(["tests/test.pdf", "tests/test.pdf"])
        self._wait_cond(lambda: len(self._icons()) == 4)

    def test_02_nothing_selected(self):
        """No page was clicked or selected, so the range starts at the first page"""
        self._select_all()
        self._app().keyCombo("<ctrl><shift>a")
        self._wait_cond(lambda: "count: 0" in self._status_text())
        self._shift_click(2)
        self._assert_selected("1-3", 3)

    def test_03_select_all(self):
        self._select_all()
        self._shift_click(2)
        self._assert_selected("1-3", 3)
        self._shift_click(0)
        self._assert_selected("1", 1)

    def test_04_select_all_after_click(self):
        """The range starts at the page that was clicked last"""
        self._click(1)
        self._select_all()
        self._shift_click(2)
        self._assert_selected("2-3", 2)

    def test_05_invert_selection(self):
        self._click(1)
        self._popupmenu(1, ["Select", "Invert Selection"])
        time.sleep(0.3)
        self._assert_selected("1, 3-4", 3)
        self._shift_click(2)
        self._assert_selected("2-3", 2)

    def test_06_replace_clicked_pages(self):
        """Pages selected with ctrl+click are not part of the new range"""
        self._click(0)
        self._click(2, "Control_L")
        self._shift_click(3)
        self._assert_selected("3-4", 2)

    def test_07_shift_click_between_pages(self):
        """The range can still shrink after a shift+click between two pages"""
        self._click(0)
        self._shift_click(3)
        page1, page2 = self._icons()[:2]
        x = (page1.position[0] + page1.size[0] + page2.position[0]) / 2
        y = page1.position[1] + page1.size[1] / 2
        rawinput.holdKey("Shift_L")
        rawinput.click(x, y)
        rawinput.releaseKey("Shift_L")
        time.sleep(0.3)
        self._assert_selected("1-4", 4)
        self._shift_click(1)
        self._assert_selected("1-2", 2)

    def test_08_ctrl_shift_click(self):
        """Ctrl+shift+click adds a range to the selection, ctrl+click toggles one page"""
        self._click(3)
        self._click(0, "Control_L")
        self._assert_selected("1, 4", 2)
        self._click(2, "Control_L", "Shift_L")
        self._assert_selected("1-4", 4)
        self._click(1, "Control_L")
        self._assert_selected("1, 3-4", 3)
        self._click(1, "Control_L")
        self._assert_selected("1-4", 4)

    def test_09_quit(self):
        self._quit_without_saving()


class TestBatch19(PdfArrangerTest):
    """Test the custom paper sizes of the preferences dialog"""

    # Every row expected in config.ini at the end of the batch, in table order
    expected_sizes = [
        ("Custom", 210.0, 297.0),         # test_02: added and renamed
        ("Business card", 85.0, 55.0),    # test_03: tests/paper_sizes.txt
        ("Postcard", 148.0, 105.0),
        ("Banner", 1000.0, 300.0),
        ("A4", 210.0, 297.0),             # test_04: tests/paper_sizes.csv
        ("Letter", 215.9, 279.4),
        ("Legal", 215.9, 355.6),
    ]

    def _open_paper_sizes(self):
        """Open the preferences dialog, return (dialog, paper sizes frame)"""
        self._mainmenu("Preferences")
        dialog = self._app().child(roleName="dialog")
        return dialog, dialog.child(name="Paper sizes")

    def _close_dialog(self, dialog, button="OK"):
        dialog.child(name=button).click()
        self._wait_cond(lambda: dialog.dead)

    def _name_entries(self, panel):
        return self._find_by_role("text-box", panel)

    def _import_paper_sizes(self, panel, filename):
        """Import a file using the "Import…" button of the paper sizes frame"""
        panel.button("Import…").click()
        filechooser = self._app().child(cls="GtkFileChooserDialog")
        filechooser.keyCombo("<ctrl>L")
        # Typing would be disturbed by the asynchronous auto-completion of GTK 4
        location = [n for n in filechooser.findChildren(roleName="text-box") if n.focused][0]
        location.text = os.path.abspath(filename)
        ob = filechooser.button("Open")
        self._wait_cond(lambda: ob.sensitive)
        location.keyCombo("enter")
        self._wait_cond(lambda: filechooser.dead)

    # In the paper size combo box of the page size and blank page dialogs the user
    # paper sizes are listed after the built-in ones, in the order of expected_sizes.
    # "End" selects the last one (Legal), then each "Up" goes one row back:
    # Up x1 = Letter, x2 = A4, x3 = Banner, x4 = Postcard, x5 = Business card
    def _choose_paper(self, combo, steps_up):
        """Select a paper size in a combo box with the keyboard"""
        combo.grabFocus()
        combo.keyCombo("End")
        for __ in range(steps_up):
            combo.keyCombo("Up")

    def _size_entries(self, dialog):
        """Return the (width, height) shown by the visible spin buttons, in mm"""
        spins = self._find_by_role("spin-button", dialog, show_only=True)
        return float(spins[0].text), float(spins[1].text)

    def _wait_size_entries(self, dialog, size):
        self._wait_cond(lambda: self._size_entries(dialog) == size)

    def _paste_name(self, panel, entry, text):
        """Copy text from a name entry then click on the "Paste lines" button"""
        entry.text = text
        entry.keyCombo("<ctrl>a")
        entry.keyCombo("<ctrl>c")
        panel.button("Paste lines").click()

    def test_01_import_pdf(self):
        self._start(["tests/test.pdf", "tests/test.pdf"])
        self._wait_cond(lambda: len(self._icons()) == 4)

    def test_02_add_custom_paper_size_preference(self):
        """Add a row with the "Add" button and rename it"""
        dialog, panel = self._open_paper_sizes()
        self.assertEqual(len(self._name_entries(panel)), 0)
        panel.button("Add").click()
        self._wait_cond(lambda: len(self._name_entries(panel)) == 1)
        entry = self._name_entries(panel)[0]
        self.assertEqual(entry.text, "New size")
        entry.text = "Custom"
        self._wait_cond(lambda: entry.text == "Custom")
        self._close_dialog(dialog)

    def test_03_paste_lines(self):
        """Add rows from the clipboard"""
        dialog, panel = self._open_paper_sizes()
        # The clipboard may contain text copied before the tests
        self._app().request("clear_clipboard")
        panel.button("Paste lines").click()
        panel.child(name="The clipboard contains no text")
        self.assertEqual(len(self._name_entries(panel)), 1)
        entry = self._name_entries(panel)[0]
        # A line without width and height is invalid
        self._paste_name(panel, entry, "Incomplete")
        panel.child(name="Added 0 rows, skipped 1 invalid lines")
        self._paste_name(panel, entry, "Pasted; 100; 200")
        panel.child(name="Added 1 rows")
        self._wait_cond(lambda: len(self._name_entries(panel)) == 2)
        entry.text = "Custom"
        self._close_dialog(dialog)

    def test_04_remove(self):
        """Remove the row pasted in test_03, the other one is kept"""
        dialog, panel = self._open_paper_sizes()
        self._wait_cond(lambda: len(self._name_entries(panel)) == 2)
        names = [e.text for e in self._name_entries(panel)]
        self.assertEqual(names, ["Custom", "Pasted"])
        entry = self._name_entries(panel)[-1]
        # Click on the border of the cell to select the row, not in the entry
        x, y = entry.position
        rawinput.click(x - 4, y + entry.size[1] / 2)
        panel.button("Remove").click()
        self._wait_cond(lambda: len(self._name_entries(panel)) == 1)
        self.assertEqual(self._name_entries(panel)[0].text, "Custom")
        self._close_dialog(dialog)

    def test_05_import_txt(self):
        """Import whitespace / tab separated lines, invalid lines are skipped"""
        dialog, panel = self._open_paper_sizes()
        # The row added in test_02 is still there
        self._wait_cond(lambda: len(self._name_entries(panel)) == 1)
        self._import_paper_sizes(panel, "tests/test_paper_sizes.txt")
        # 1 comment line ignored, 1 invalid line skipped
        panel.child(name="Added 3 rows, skipped 1 invalid lines")
        self._wait_cond(lambda: len(self._name_entries(panel)) == 4)
        names = [e.text for e in self._name_entries(panel)]
        self.assertEqual(names, ["Custom", "Business card", "Postcard", "Banner"])
        self._close_dialog(dialog)

    def test_06_import_csv(self):
        """Import comma / semicolon separated lines with a header line"""
        dialog, panel = self._open_paper_sizes()
        self._import_paper_sizes(panel, "tests/test_paper_sizes.csv")
        # The header line is ignored silently, "A3,297,abc" is invalid
        panel.child(name="Added 3 rows, skipped 1 invalid lines")
        self._wait_cond(lambda: len(self._name_entries(panel)) == 7)
        names = [e.text for e in self._name_entries(panel)]
        self.assertEqual(names, ["Custom", "Business card", "Postcard", "Banner", "A4", "Letter", "Legal"])
        self._close_dialog(dialog)

    def test_07_cancel(self):
        """Rows added in a cancelled dialog are not kept"""
        dialog, panel = self._open_paper_sizes()
        panel.button("Add").click()
        self._close_dialog(dialog, "Cancel")
        dialog, panel = self._open_paper_sizes()
        names = [e.text for e in self._name_entries(panel)]
        self.assertNotIn("New size", names)
        self._close_dialog(dialog, "Cancel")

    def test_08_cancel_import(self):
        """Cancelling the file chooser does not change the table"""
        dialog, panel = self._open_paper_sizes()
        panel.button("Import…").click()
        filechooser = self._app().child(cls="GtkFileChooserDialog")
        filechooser.button("Cancel").click()
        self._wait_cond(lambda: filechooser.dead)
        names = [e.text for e in self._name_entries(panel)]
        self.assertEqual(names, [s[0] for s in self.expected_sizes])
        self._close_dialog(dialog, "Cancel")

    def test_09_page_size_dialog(self):
        """The user paper sizes are listed in the page size dialog"""
        self._icons()[0].click()
        self._assert_selected("1", 1)
        self._assert_page_size(215.9, 279.4)
        app = self._app()
        app.keyCombo("S")
        dialog = app.child(roleName="dialog")
        # "Fit to paper" is selected by default: the paper size combo box, then the fit mode one
        paper_combo, fit_combo = self._find_by_role("combo-box", dialog, show_only=True)[:2]
        self._choose_paper(paper_combo, 3)
        # Banner is 1000 x 300 mm, shown in portrait like the selected page
        self._wait_size_entries(dialog, (300.0, 1000.0))
        self._choose_paper(paper_combo, 4)
        self._wait_size_entries(dialog, (105.0, 148.0))  # Postcard
        # "Crop & Add margins" (the last mode) gives exactly the paper size
        fit_combo.grabFocus()
        fit_combo.keyCombo("End")
        dialog.child(name="OK").click()
        self._wait_cond(lambda: dialog.dead)
        self._assert_page_size(105.0, 148.0, 0)

    def test_10_insert_blank_page(self):
        """The user paper sizes are listed in the insert blank page dialog"""
        self._icons()[0].click()
        self._assert_selected("1", 1)
        self._popupmenu(0, ["Insert Blank Page…"])
        dialog = self._app().child(roleName="dialog")
        paper_combo = self._find_by_role("combo-box", dialog, show_only=True)[0]
        self._choose_paper(paper_combo, 5)
        self._wait_size_entries(dialog, (55.0, 85.0))  # Business card
        dialog.child(name="OK").click()
        self._wait_cond(lambda: len(self._icons()) == 5)
        # The blank page is inserted after the selected page
        self._assert_page_size(55.0, 85.0, 1)

    def test_11_quit(self):
        """Paper sizes are written to config.ini"""
        self._quit_without_saving()
        value = self._config()["preferences"]["paper-sizes"]
        sizes = []
        for line in value.strip().splitlines():
            name, width, height = (x.strip() for x in line.split(";"))
            sizes.append((name, float(width), float(height)))
        self.assertEqual(sizes, self.expected_sizes)
