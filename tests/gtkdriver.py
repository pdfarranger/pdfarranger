"""
A small GTK 4 GUI test driver which replaces dogtail.

dogtail relies on AT-SPI which does not work well with GTK 4 (e.g. no screen coordinates,
no children for Gtk.IconView items). This driver works the same way as dogtail does but
without AT-SPI:

* gtkdriver_site/gtkdriver_server.py runs inside the tested application. It is loaded
  automatically (see gtkdriver_site/sitecustomize.py) when the application is started with
  Driver.environ(). It gives access to the widget tree: roles, names, states, texts and
  positions of the widgets.
* Mouse and keyboard input is simulated with XTest (like dogtail.rawinput), so the
  application gets real X11 events.

The API is close to the dogtail one: Driver.apps() is like dogtail.tree.root.applications()
and Node has child(), findChildren(), click(), keyCombo(), typeText(), text, dead, ...
"""

import contextlib
import glob
import json
import os
import socket
import tempfile
import time

SITE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gtkdriver_site")

# Like dogtail.config
SEARCH_TIMEOUT = 10  # seconds
ACTION_DELAY = 0.05  # seconds
TYPING_DELAY = 0.02  # seconds
# Minimal time a window must have been shown before clicking in it. A compositor (e.g. GNOME
# Shell) animates new windows and maps pointer events with the animated window meanwhile.
WINDOW_SETTLE_TIME = 0.3  # seconds


class SearchError(Exception):
    pass


class DeadError(Exception):
    pass


class Driver:
    """Manage the communication with the tested applications"""

    def __init__(self, display):
        self.display = display
        self.socket_dir = tempfile.mkdtemp(prefix="gtkdriver")
        self._apps = {}
        self.input = XInput(display)

    def environ(self, env=None):
        """Environment variables for a process which should be controlled by the driver"""
        env = dict(os.environ if env is None else env)
        python_path = [SITE_DIR] + [p for p in env.get("PYTHONPATH", "").split(os.pathsep) if p]
        env["PYTHONPATH"] = os.pathsep.join(python_path)
        env["PDFARRANGER_TEST_DRIVER"] = self.socket_dir
        env["DISPLAY"] = self.display
        env["GDK_BACKEND"] = "x11"
        # We do not use AT-SPI
        env["GTK_A11Y"] = "none"
        # Since GTK 4.18 the file chooser of the desktop portal (an other process which can not
        # be controlled) is used when the portal is available i.e. in a desktop session
        flags = [f for f in env.get("GDK_DEBUG", "").split(",") if f and f != "portals"]
        env["GDK_DEBUG"] = ",".join(flags + ["no-portals"])
        return env

    def apps(self):
        """Return all running applications which show at least one window"""
        apps = []
        for path in sorted(glob.glob(os.path.join(self.socket_dir, "*.sock"))):
            app = self._apps.get(path)
            if app is None:
                app = App(self, path)
                self._apps[path] = app
            try:
                if app.ping()["loop_running"] and len(app.request("windows")) > 0:
                    apps.append(app)
            except DeadError:
                del self._apps[path]
        return apps


def _patch_xlib_auth():
    """Make python-xlib find the authorization cookie like libXau does.

    python-xlib only accepts FamilyLocal entries of the Xauthority file whose address is the
    host name. libXau (used by GTK) also accepts FamilyWild entries which are written for
    example by Xwayland, so without this the driver cannot connect to such a display:
    "Authorization required, but no authorization protocol specified".
    """
    from Xlib import error, xauth
    from Xlib.support import unix_connect

    original = unix_connect.get_auth
    if getattr(original, "gtkdriver", False):
        return

    def get_auth(sock, *args):
        # (sock, dname, protocol, host, dno) or (sock, dname, host, dno) for python-xlib < 0.24
        dno = args[-1]
        if getattr(sock, "family", None) != socket.AF_UNIX:
            return original(sock, *args)
        try:
            entries = xauth.Xauthority().entries
        except error.XauthError:
            entries = []
        hostname = socket.gethostname().encode()
        number = str(dno).encode()
        for family, address, enum, name, data in entries:
            if enum not in (b"", number) or name != b"MIT-MAGIC-COOKIE-1":
                continue
            if family == 0xFFFF or (family == xauth.FamilyLocal and address == hostname):
                return name, data
        return original(sock, *args)

    get_auth.gtkdriver = True
    unix_connect.get_auth = get_auth


class XInput:
    """Simulate mouse and keyboard input with XTest (like dogtail.rawinput)"""

    MODIFIERS = {"ctrl": "Control_L", "control": "Control_L", "shift": "Shift_L",
                 "alt": "Alt_L", "super": "Super_L"}
    ALIASES = {"enter": "Return", "return": "Return", "esc": "Escape", "escape": "Escape",
               "tab": "Tab", "space": "space", "backspace": "BackSpace", "delete": "Delete",
               "del": "Delete", "home": "Home", "end": "End", "left": "Left", "right": "Right",
               "up": "Up", "down": "Down", "menu": "Menu", "page_up": "Page_Up",
               "page_down": "Page_Down", " ": "space", "\n": "Return", "\t": "Tab"}

    def __init__(self, display):
        self.display_name = display
        self._display = None

    @property
    def d(self):
        if self._display is None:
            from Xlib import display

            _patch_xlib_auth()
            self._display = display.Display(self.display_name)
        return self._display

    def _fake(self, event_type, detail=0, x=None, y=None):
        from Xlib.ext import xtest

        if x is None:
            xtest.fake_input(self.d, event_type, detail)
        else:
            xtest.fake_input(self.d, event_type, x=int(x), y=int(y))
        self.d.sync()

    def root_coords(self, xid, x, y):
        """Convert coordinates in the X11 window xid to screen coordinates"""
        window = self.d.create_resource_object("window", xid)
        r = self.d.screen().root.translate_coords(window, int(x), int(y))
        return r.x, r.y

    def focus_window(self, xid):
        from Xlib import X

        window = self.d.create_resource_object("window", xid)
        # BadMatch if the window manager has not yet shown the window, it does not matter
        window.set_input_focus(X.RevertToParent, X.CurrentTime, onerror=lambda *_args: True)
        self.d.sync()

    def move(self, x, y):
        from Xlib import X

        self._fake(X.MotionNotify, x=x, y=y)
        time.sleep(ACTION_DELAY / 5)

    def press(self, x, y, button=1):
        from Xlib import X

        # Move like a real user, GTK needs some motion events to update its state
        self.move(x - 2, y - 2)
        time.sleep(ACTION_DELAY)
        self.move(x, y)
        time.sleep(ACTION_DELAY)
        self._fake(X.ButtonPress, button)

    def release(self, x, y, button=1):
        from Xlib import X

        self.move(x, y)
        self._fake(X.ButtonRelease, button)

    def click(self, x, y, button=1):
        self.press(x, y, button)
        time.sleep(ACTION_DELAY / 5)
        self.release(x, y, button)
        time.sleep(ACTION_DELAY)

    def drag(self, start, end, button=1, steps=10):
        self.press(*start, button=button)
        time.sleep(ACTION_DELAY)
        for i in range(1, steps + 1):
            self.move(start[0] + (end[0] - start[0]) * i / steps,
                      start[1] + (end[1] - start[1]) * i / steps)
            time.sleep(ACTION_DELAY / 2)
        self.release(*end, button=button)
        time.sleep(ACTION_DELAY)

    def _keysym(self, name):
        from Xlib import XK

        name = self.ALIASES.get(name.lower() if len(name) > 1 else name, name)
        keysym = XK.string_to_keysym(name)
        if keysym == 0 and len(name) == 1:
            keysym = ord(name) if ord(name) < 0x100 else 0x01000000 + ord(name)
        if keysym == 0:
            keysym = XK.string_to_keysym(name.capitalize())
        if keysym == 0:
            raise ValueError("Unknown key " + name)
        return keysym

    def _keycode(self, keysym):
        """Return (keycode, shift_needed, remapped)"""
        for keycode, index in self.d.keysym_to_keycodes(keysym):
            if index in (0, 1):
                return keycode, index == 1, False
        # Not in the keyboard map: temporary map it to an unused keycode
        first = self.d.display.info.min_keycode
        count = self.d.display.info.max_keycode - first + 1
        mapping = self.d.get_keyboard_mapping(first, count)
        for i in reversed(range(count)):
            if not any(mapping[i]):
                keycode = first + i
                self.d.change_keyboard_mapping(keycode, [(keysym, keysym)])
                self.d.sync()
                time.sleep(0.1)
                return keycode, False, True
        raise ValueError("Cannot type keysym %x" % keysym)

    def _key(self, keycode, press):
        from Xlib import X

        self._fake(X.KeyPress if press else X.KeyRelease, keycode)

    def key_down(self, name):
        self._key(self._keycode(self._keysym(name))[0], True)

    def key_up(self, name):
        self._key(self._keycode(self._keysym(name))[0], False)

    def key_combo(self, combo):
        """Press a combination like "<ctrl><shift>a" or "F3" (like dogtail.rawinput.keyCombo)"""
        modifiers = []
        while combo.startswith("<") and ">" in combo:
            modifier, combo = combo[1:].split(">", 1)
            modifiers.append(self.MODIFIERS[modifier.lower()])
        keysym = self._keysym(combo.lower() if len(combo) == 1 else combo)
        keycode, _shift, remapped = self._keycode(keysym)
        for m in modifiers:
            self.key_down(m)
        self._key(keycode, True)
        self._key(keycode, False)
        for m in reversed(modifiers):
            self.key_up(m)
        if remapped:
            self.d.change_keyboard_mapping(keycode, [(0, 0)])
        time.sleep(ACTION_DELAY)

    def type_text(self, text):
        """Type a text (like dogtail.rawinput.typeText)"""
        for char in text:
            keycode, shift, remapped = self._keycode(self._keysym(char))
            if shift:
                self.key_down("Shift_L")
            self._key(keycode, True)
            self._key(keycode, False)
            if shift:
                self.key_up("Shift_L")
            if remapped:
                self.d.change_keyboard_mapping(keycode, [(0, 0)])
            time.sleep(TYPING_DELAY)
        time.sleep(ACTION_DELAY)

    # dogtail.rawinput like names
    keyCombo = key_combo
    typeText = type_text
    holdKey = key_down
    releaseKey = key_up


def _matches(info, roleName=None, name=None, description=None, cls=None, icon=None):
    if roleName is not None:
        roles = [roleName] if isinstance(roleName, str) else roleName
        if info["role"] not in roles:
            return False
    if name is not None and info["name"] != name:
        return False
    if description is not None and info["description"] != description:
        return False
    if cls is not None and cls not in info["classes"]:
        return False
    if icon is not None and info["icon"] != icon:
        return False
    return True


def _walk(infos, showing_only):
    """Depth first iteration over a tree of nodes"""
    for info in infos:
        if showing_only and not info["showing"]:
            continue
        yield info
        yield from _walk(info["children"], showing_only)


class _Searchable:
    """Search methods shared by App and Node (like dogtail.tree.Node)"""

    def _tree(self):
        raise NotImplementedError

    def findChildren(self, showingOnly=True, **predicate):
        """Return all descendants matching the predicate"""
        return [Node(self.app, i) for i in _walk(self._tree(), showingOnly)
                if _matches(i, **predicate)]

    def child(self, showingOnly=True, retry=True, **predicate):
        """Return the first descendant matching the predicate, wait for it if needed"""
        start = time.time()
        while True:
            found = self.findChildren(showingOnly=showingOnly, **predicate)
            if found:
                return found[0]
            if not retry or time.time() - start > SEARCH_TIMEOUT:
                raise SearchError("No child matching {} in {}".format(predicate, self))
            time.sleep(0.1)

    def button(self, name):
        return self.child(roleName=["button", "toggle-button"], name=name)

    def menuItem(self, name):
        return self.child(roleName=["menu-item", "menu-item-checkbox", "menu-item-radio"],
                          name=name)

    menu = menuItem  # GTK 4 submenus are menu items

    @property
    def children(self):
        return [Node(self.app, i) for i in self._tree()]

    def dump(self, indent=0):
        """Print the widget tree (for debugging)"""
        def dump_infos(infos, indent):
            for i in infos:
                print("{}{} [{}] {!r} {!r}{}".format(
                    "  " * indent, i["classes"][0] if i["classes"] else "", i["role"],
                    i["name"], i["description"], "" if i["showing"] else " (hidden)"))
                dump_infos(i["children"], indent + 1)
        dump_infos(self._tree(), indent)


class App(_Searchable):
    """A running application (like a dogtail application node)"""

    def __init__(self, driver, socket_path):
        self.driver = driver
        self.app = self
        self.socket_path = socket_path
        self.pid = int(os.path.basename(socket_path).split(".")[0])
        self._connection = None
        self._stream = None

    def __repr__(self):
        return "<App pid={}>".format(self.pid)

    def request(self, command, **args):
        try:
            if self._connection is None:
                self._connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                self._connection.connect(self.socket_path)
                self._stream = self._connection.makefile("rwb")
            line = json.dumps({"command": command, "args": args}).encode() + b"\n"
            self._stream.write(line)
            self._stream.flush()
            response = self._stream.readline()
        except OSError as e:
            self._close()
            raise DeadError(str(e))
        if not response:
            self._close()
            raise DeadError("Connection closed")
        response = json.loads(response)
        if "error" in response:
            raise RuntimeError("Driver server error:\n" + response["error"])
        return response["value"]

    def _close(self):
        for c in (self._stream, self._connection):
            if c is not None:
                # The application may already have closed the connection
                with contextlib.suppress(OSError):
                    c.close()
        self._stream = self._connection = None

    def ping(self):
        return self.request("ping")

    def sync(self):
        """Wait until the application processed the pending events"""
        try:
            self.request("windows")
        except DeadError:
            # e.g. the action closed the application
            pass

    @property
    def dead(self):
        try:
            self.ping()
            return False
        except DeadError:
            return True

    @property
    def name(self):
        return "pdfarranger"

    def _tree(self):
        return self.request("tree")

    def activate_window(self, node_id=None):
        """Give the keyboard focus to the window which contains the node (or to the main
        window). With a window manager or a Wayland compositor (Xwayland) setting the X11
        input focus is not enough: the window must be activated like a user would do."""
        args = {} if node_id is None else {"node_id": node_id}
        self.driver.input.focus_window(self.request("toplevel_xid", **args))
        start = time.time()
        while not self.request("activate", **args) and time.time() - start < 2:
            time.sleep(ACTION_DELAY)
        self.sync()

    def keyCombo(self, combo):
        """Send a key combination to the main window of the application"""
        self.activate_window()
        self.driver.input.key_combo(combo)
        self.sync()

    def typeText(self, text):
        self.activate_window()
        self.driver.input.type_text(text)
        self.sync()


class Node(_Searchable):
    """A widget, an item of a Gtk.IconView or a cell of a Gtk.TreeView"""

    def __init__(self, app, info):
        self.app = app
        self.id = info["id"]
        self._info = info

    def __repr__(self):
        return "<Node {} [{}] {!r}>".format(self.id, self._info["role"], self._info["name"])

    def __eq__(self, other):
        return isinstance(other, Node) and other.app is self.app and other.id == self.id

    def _tree(self):
        return self.app.request("tree", node_id=self.id)

    def _live(self, key):
        info = self.app.request("info", node_id=self.id)
        if info["dead"]:
            raise DeadError("{} is dead".format(self))
        return info[key]

    @property
    def dead(self):
        try:
            return self.app.request("info", node_id=self.id)["dead"]
        except DeadError:
            return True

    name = property(lambda self: self._live("name"))
    roleName = property(lambda self: self._live("role"))
    description = property(lambda self: self._live("description"))
    sensitive = property(lambda self: self._live("sensitive"))
    showing = property(lambda self: self._live("showing"))
    focused = property(lambda self: self._live("focused"))
    checked = property(lambda self: self._live("checked"))
    selected = property(lambda self: self._live("selected"))

    @property
    def text(self):
        return self._live("text")

    @text.setter
    def text(self, value):
        self.app.request("set_text", node_id=self.id, text=value)
        self.app.sync()

    @property
    def parent(self):
        info = self.app.request("parent", node_id=self.id)
        return None if info is None else Node(self.app, info)

    def _geometry(self):
        start = time.time()
        while True:
            geometry = self.app.request("geometry", node_id=self.id)
            # None if the node had to be scrolled into view or is not yet shown
            if geometry is not None:
                return geometry
            if time.time() - start > SEARCH_TIMEOUT:
                raise SearchError("{} is not shown".format(self))
            time.sleep(0.1)

    @property
    def position(self):
        return self._stable_geometry()["root"]

    @property
    def size(self):
        g = self._stable_geometry()
        return g["width"], g["height"]

    def center(self):
        g = self._stable_geometry()
        return g["root"][0] + g["width"] / 2, g["root"][1] + g["height"] / 2

    def point(self):
        """Move the mouse pointer on the node"""
        self.app.driver.input.move(*self.center())
        self.app.sync()

    def _stable_geometry(self):
        """Wait until the node does not move anymore on the screen (e.g. animations, window
        placed by the window manager) and return its geometry"""
        def screen_geometry():
            while True:
                g = self._geometry()
                # Give the compositor time to animate a window or popover which was just shown
                if g["shown_for"] < WINDOW_SETTLE_TIME and time.time() - start < SEARCH_TIMEOUT:
                    time.sleep(WINDOW_SETTLE_TIME - g["shown_for"])
                elif g["animating"] and time.time() - start < SEARCH_TIMEOUT:
                    time.sleep(ACTION_DELAY)
                else:
                    break
            g["root"] = self.app.driver.input.root_coords(g["xid"], g["x"], g["y"])
            del g["shown_for"]
            return g

        start = time.time()
        geometries = [screen_geometry()]
        # Stable when the same for 3 samples (the main loop may be slow under load)
        while time.time() - start < SEARCH_TIMEOUT:
            time.sleep(ACTION_DELAY)
            geometries = geometries[-2:] + [screen_geometry()]
            if len(geometries) == 3 and geometries[0] == geometries[1] == geometries[2]:
                break
        return geometries[-1]

    def click(self, button=1):
        """Click on the center of the node"""
        g = self._stable_geometry()
        if g["toplevel"]:
            # There is no window manager which would focus the window on click
            self.app.driver.input.focus_window(g["xid"])
            self.app.sync()
        x, y = g["root"][0] + g["width"] / 2, g["root"][1] + g["height"] / 2
        self.app.driver.input.click(x, y, button=button)
        self.app.sync()

    def grabFocus(self):
        self.app.activate_window(self.id)
        self.app.request("grab_focus", node_id=self.id)
        self.app.sync()

    def keyCombo(self, combo):
        """Focus the node then send a key combination"""
        self.grabFocus()
        self.app.driver.input.key_combo(combo)
        self.app.sync()

    def typeText(self, text):
        """Focus the node then type a text"""
        self.grabFocus()
        self.app.driver.input.type_text(text)
        self.app.sync()
