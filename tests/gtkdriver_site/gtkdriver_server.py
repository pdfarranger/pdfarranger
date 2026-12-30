"""
Server part of the GTK 4 test driver (see tests/gtkdriver.py for the client part).

It runs inside the tested application (loaded by sitecustomize.py) and gives the tests
access to the widget tree, like AT-SPI gave dogtail access to the GTK 3 widget tree:
roles, names, states, texts and screen coordinates of the widgets. Mouse and keyboard
input is not simulated here but by the client with XTest.

Requests are JSON lines received on the Unix socket <directory>/<pid>.sock. GTK is only
accessed from the main thread through GLib.idle_add.
"""

import atexit
import contextlib
import json
import os
import socket
import sys
import threading
import time
import traceback

_loop_running = threading.Event()  # set when the GLib main loop runs
_loop_check_posted = threading.Event()  # set when the main loop check was posted
_widgets = {}  # node id -> widget
_widget_ids = {}  # hash(widget) -> node id
_shown_since = {}  # hash(surface) -> time when the surface was mapped
_lock = threading.Lock()

EDITABLE_ROLES = ("text-box", "spin-button", "search-box")
NAMED_ROLES = (
    "button", "toggle-button", "checkbox", "radio", "switch", "link", "tab",
    "menu-item", "menu-item-checkbox", "menu-item-radio",
)


def start(directory):
    path = os.path.join(directory, "%d.sock" % os.getpid())
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(path)
    server.listen(8)
    atexit.register(_remove, path)
    threading.Thread(target=_accept, args=(server,), daemon=True).start()


def _remove(path):
    # The socket file may already have been removed
    with contextlib.suppress(OSError):
        os.unlink(path)


def _accept(server):
    while True:
        connection, _ = server.accept()
        threading.Thread(target=_serve, args=(connection,), daemon=True).start()


def _serve(connection):
    with connection, connection.makefile("rwb") as stream:
        for line in stream:
            try:
                request = json.loads(line)
                response = _dispatch(request)
            except Exception:
                response = {"error": traceback.format_exc()}
            stream.write(json.dumps(response).encode() + b"\n")
            stream.flush()


def _dispatch(request):
    command = request["command"]
    args = request.get("args", {})
    if command == "ping":
        return {"value": _ping()}
    return _call_in_main_thread(lambda: _COMMANDS[command](**args))


def _ping():
    """Report if the GLib main loop of the application is running"""
    if not _loop_running.is_set() and not _loop_check_posted.is_set() and "gi.repository.Gtk" in sys.modules:
        from gi.repository import GLib

        def loop_is_running():
            _loop_running.set()
            return False

        _loop_check_posted.set()
        GLib.idle_add(loop_is_running)
    return {"pid": os.getpid(), "loop_running": _loop_running.is_set()}


def _call_in_main_thread(function, timeout=60):
    from gi.repository import GLib

    done = threading.Event()
    result = {}

    def run():
        try:
            result["value"] = function()
        except Exception:
            result["error"] = traceback.format_exc()
        done.set()
        return False

    GLib.idle_add(run, priority=GLib.PRIORITY_DEFAULT)
    if not done.wait(timeout):
        return {"error": "Timeout: the application main loop does not respond"}
    return result


# ---------------------------------------------------------------------------
# Everything below is executed in the main thread


def _gtk():
    from gi.repository import Gtk

    return Gtk


def _node_id(widget):
    with _lock:
        key = hash(widget)
        node_id = _widget_ids.get(key)
        if node_id is None or _widgets.get(node_id) is not widget:
            node_id = str(len(_widgets) + 1)
            _widget_ids[key] = node_id
            # Keep a reference so that the id can not be reused by an other widget
            _widgets[node_id] = widget
        return node_id


def _resolve(node_id):
    """Return (widget, virtual part) for a node id. Virtual nodes are items of a
    Gtk.IconView or cells of a Gtk.TreeView which are not widgets."""
    parts = node_id.split("/")
    widget = _widgets.get(parts[0])
    if widget is None:
        raise KeyError("Unknown node " + node_id)
    return widget, parts[1:]


def _children(widget):
    child = widget.get_first_child()
    while child is not None:
        yield child
        child = child.get_next_sibling()


def _toplevels():
    Gtk = _gtk()
    if Gtk.get_major_version() != 4:
        # Another Python program which inherited the environment of the tests, e.g. an
        # installed GTK 3 version of PDF Arranger. It is not an application under test.
        return []
    model = Gtk.Window.get_toplevels()
    windows = [model.get_item(i) for i in range(model.get_n_items())]
    return [w for w in windows if w.get_visible()]


def _classes(widget):
    names = []
    gtype = type(widget).__gtype__
    while gtype.name not in ("GtkWidget", "GObject", "invalid"):
        names.append(gtype.name)
        gtype = gtype.parent
    return names


def _text_of_labels(widget):
    Gtk = _gtk()
    texts = []
    stack = [widget]
    while stack:
        w = stack.pop()
        if isinstance(w, Gtk.Label) and w.get_visible():
            texts.append(w.get_text())
        elif not isinstance(w, Gtk.Popover):
            stack.extend(reversed(list(_children(w))))
    return " ".join(t for t in texts if t)


def _first_label(widget):
    Gtk = _gtk()
    for w in _children(widget):
        if isinstance(w, Gtk.Label) and w.get_visible():
            return w.get_text()
    return _text_of_labels(widget)


def _icon_name(widget):
    Gtk = _gtk()
    stack = [widget]
    while stack:
        w = stack.pop()
        if isinstance(w, Gtk.Image) and w.get_icon_name():
            return w.get_icon_name()
        if isinstance(w, (Gtk.Button, Gtk.MenuButton)) and w.get_icon_name():
            return w.get_icon_name()
        if not isinstance(w, Gtk.Popover):
            stack.extend(_children(w))
    return None


def _widget_name(widget, role):
    Gtk = _gtk()
    if isinstance(widget, Gtk.Window):
        return widget.get_title() or ""
    if isinstance(widget, Gtk.Label):
        return widget.get_text()
    if isinstance(widget, Gtk.Frame):
        return widget.get_label() or ""
    if role.startswith("menu-item"):
        # Only the label, not the accelerator
        return _first_label(widget)
    if isinstance(widget, Gtk.Statusbar) or role in NAMED_ROLES:
        return _text_of_labels(widget)
    return ""


def _has_focus(widget):
    Gtk = _gtk()
    if widget.has_focus():
        return True
    # The focus of a Gtk.Entry is in its Gtk.Text
    delegate = widget.get_delegate() if isinstance(widget, Gtk.Editable) else None
    return delegate is not None and delegate is not widget and delegate.has_focus()


def _widget_info(widget):
    Gtk = _gtk()
    role = widget.get_accessible_role().value_nick
    if role == "checkbox" and any(c.get_css_name() == "radio" for c in _children(widget)):
        # Grouped check buttons have the radio role only since GTK 4.16
        role = "radio"
    info = {
        "id": _node_id(widget),
        "role": role,
        "classes": _classes(widget),
        "name": _widget_name(widget, role),
        "description": widget.get_tooltip_text() or "",
        "sensitive": widget.is_sensitive(),
        "showing": widget.get_mapped(),
        "focused": _has_focus(widget),
        "icon": _icon_name(widget) if role in NAMED_ROLES else None,
        "text": None,
        "checked": None,
        "selected": None,
    }
    if isinstance(widget, Gtk.Editable):
        info["text"] = widget.get_text()
    elif isinstance(widget, Gtk.Label):
        info["text"] = widget.get_text()
    if isinstance(widget, (Gtk.CheckButton, Gtk.ToggleButton)):
        info["checked"] = widget.get_active()
    elif role.startswith("menu-item") and "active" in [p.name for p in widget.list_properties()]:
        info["checked"] = widget.get_property("active")
    return info


def _virtual_children(widget):
    """Items of a Gtk.IconView or cells of a Gtk.TreeView"""
    Gtk = _gtk()
    nodes = []
    base = _widget_info(widget)
    if isinstance(widget, Gtk.IconView):
        model = widget.get_model()
        text_column = widget.get_text_column()
        for i in range(len(model) if model is not None else 0):
            path = Gtk.TreePath.new_from_indices([i])
            name = str(model[i][text_column]) if text_column >= 0 else ""
            nodes.append(_virtual_info(base, "item/%d" % i, "icon", name,
                                       widget.path_is_selected(path)))
    elif isinstance(widget, Gtk.TreeView):
        model = widget.get_model()
        columns = widget.get_columns()
        for row in range(len(model) if model is not None else 0):
            for col, column in enumerate(columns):
                name = ""
                for renderer in column.get_cells():
                    index = column.get_area().attribute_get_column(renderer, "text")
                    if index >= 0:
                        name = str(model[row][index])
                nodes.append(_virtual_info(base, "cell/%d/%d" % (row, col), "cell", name,
                                           None))
    return nodes


def _virtual_info(base, suffix, role, name, selected):
    info = dict(base)
    info.update(id=base["id"] + "/" + suffix, role=role, name=name, classes=[],
                description="", text=name, selected=selected, focused=False, icon=None,
                checked=None)
    info["children"] = []
    return info


def _tree(widget):
    info = _widget_info(widget)
    info["children"] = [_tree(child) for child in _children(widget)]
    info["children"] += _virtual_children(widget)
    return info


def _is_dead(widget, virtual):
    """A node is dead when it is not in a visible window anymore"""
    root = widget.get_root()
    if root is None or root not in _toplevels():
        return True
    if virtual:
        model = widget.get_model()
        if int(virtual[1]) >= len(model):
            return True
    return False


def _cmd_windows():
    return [_widget_info(w) for w in _toplevels()]


def _cmd_tree(node_id=None):
    if node_id is None:
        return [_tree(w) for w in _toplevels()]
    widget, virtual = _resolve(node_id)
    if virtual:
        return []
    return [_tree(child) for child in _children(widget)] + _virtual_children(widget)


def _cmd_info(node_id):
    try:
        widget, virtual = _resolve(node_id)
    except KeyError:
        return {"dead": True}
    if _is_dead(widget, virtual):
        return {"dead": True}
    if virtual:
        for node in _virtual_children(widget):
            if node["id"] == node_id:
                return dict(node, dead=False)
        return {"dead": True}
    return dict(_widget_info(widget), dead=False)


def _cmd_parent(node_id):
    widget, virtual = _resolve(node_id)
    if virtual:
        return _widget_info(widget)
    parent = widget.get_parent()
    return None if parent is None else _widget_info(parent)


def _cell_rect(widget, virtual):
    """Rectangle of an iconview item or a treeview cell in widget coordinates"""
    Gtk = _gtk()
    if virtual[0] == "item":
        if _layout_pending(widget):
            # The cell rectangles are wrong until the next layout, ask again
            return None
        path = Gtk.TreePath.new_from_indices([int(virtual[1])])
        # In GTK 4 the cell rectangle is relative to the scrolled content
        rect = Gtk.IconView.get_cell_rect(widget, path, None)[1]
        rect.x -= widget.get_hadjustment().get_value()
        rect.y -= widget.get_vadjustment().get_value()
        if rect.y < 0 or rect.y + rect.height > widget.get_height():
            # Scroll to the item, a user would do it before clicking it. It will be done
            # at the next allocation so the client must ask again.
            widget.scroll_to_path(path, False, 0, 0)
            return None
        return rect.x, rect.y, rect.width, rect.height
    path = Gtk.TreePath.new_from_indices([int(virtual[1])])
    column = widget.get_column(int(virtual[2]))
    rect = widget.get_cell_area(path, column)
    x, y = widget.convert_bin_window_to_widget_coords(rect.x, rect.y)
    return x, y, rect.width, rect.height


_pending = {}


def _layout_pending(iconview):
    """True if the model of the iconview changed since its last layout"""
    key = hash(iconview)
    if key not in _pending:
        _pending[key] = False

        def changed(*_args):
            _pending[key] = True

        def after_paint(_clock):
            # Layout is done before the paint of a frame
            _pending[key] = False

        model = iconview.get_model()
        for signal in ["row-changed", "row-inserted", "row-deleted", "rows-reordered"]:
            model.connect(signal, changed)
        iconview.get_frame_clock().connect("after-paint", after_paint)
    return _pending[key]


def _cmd_geometry(node_id):
    """Position and size of a node relative to the X11 window which contains it"""
    import gi

    gi.require_version("GdkX11", "4.0")
    gi.require_version("Graphene", "1.0")
    from gi.repository import GdkX11, Graphene

    widget, virtual = _resolve(node_id)
    native = widget.get_native()
    if virtual:
        rect = _cell_rect(widget, virtual)
        if rect is None:
            return None
        x, y, width, height = rect
        point = widget.compute_point(native, Graphene.Point().init(x, y))[1]
        x, y = point.x, point.y
    else:
        if _scroll_to(widget):
            # It will be done at the next allocation so the client must ask again
            return None
        if not widget.get_mapped():
            # The window manager may map the window later, ask again
            return None
        ok, bounds = widget.compute_bounds(native)
        x, y = bounds.origin.x, bounds.origin.y
        width, height = bounds.size.width, bounds.size.height
        if not ok or native.get_width() == 0:
            # The window has not been allocated yet
            return None
    tx, ty = native.get_surface_transform()
    surface = native.get_surface()
    xid = GdkX11.X11Surface.get_xid(surface)
    return {"xid": xid, "x": x + tx, "y": y + ty, "width": width, "height": height,
            "toplevel": isinstance(native, _gtk().Window), "shown_for": _shown_for(surface),
            "animating": _is_animating(widget)}


def _scroll_to(widget):
    """Scroll the Gtk.ScrolledWindow ancestors so that the widget is visible like a user
    would do before clicking it (e.g. a long menu on a small screen).

    Return True if something was scrolled.
    """
    Gtk = _gtk()
    scrolled = False
    ancestor = widget.get_parent()
    while ancestor is not None:
        if isinstance(ancestor, Gtk.ScrolledWindow):
            content = ancestor.get_child()
            if isinstance(content, Gtk.Viewport) and content.get_child() is not None:
                content = content.get_child()
            ok, bounds = widget.compute_bounds(content) if content is not None else (False, None)
            if ok:
                # In content coordinates: does not depend on the current scroll position
                for adjustment, start, size in [
                        (ancestor.get_hadjustment(), bounds.origin.x, bounds.size.width),
                        (ancestor.get_vadjustment(), bounds.origin.y, bounds.size.height)]:
                    value, page = adjustment.get_value(), adjustment.get_page_size()
                    if size > page:
                        continue
                    if start < value:
                        target = start
                    elif start + size > value + page:
                        target = start + size - page
                    else:
                        continue
                    target = max(adjustment.get_lower(),
                                 min(target, adjustment.get_upper() - page))
                    if abs(target - value) >= 1:
                        adjustment.set_value(target)
                        scrolled = True
        ancestor = ancestor.get_parent()
    return scrolled


def _is_animating(widget):
    """Check if a transition of an ancestor (e.g. slide to a submenu) is running"""
    Gtk = _gtk()
    w = widget
    while w is not None:
        if isinstance(w, Gtk.Stack) and w.get_transition_running():
            return True
        if isinstance(w, Gtk.Revealer) and w.get_reveal_child() != w.get_child_revealed():
            return True
        w = w.get_parent()
    return False


def _shown_for(surface):
    """For how long a surface has been shown (the surfaces of popovers are reused)"""
    key = hash(surface)
    if key not in _shown_since:
        _shown_since[key] = time.monotonic()

        def mapped_changed(s, _param):
            _shown_since[hash(s)] = time.monotonic()

        surface.connect("notify::mapped", mapped_changed)
    if not surface.get_mapped():
        # Not yet shown by the window manager
        return 0
    return time.monotonic() - _shown_since[key]


def _window(node_id=None):
    """The window which contains the node (or the main window)"""
    Gtk = _gtk()
    if node_id is None:
        windows = _toplevels()
        main = [w for w in windows if isinstance(w, Gtk.ApplicationWindow)]
        return (main or windows)[0]
    return _resolve(node_id)[0].get_root()


def _cmd_toplevel_xid(node_id=None):
    """X11 window id of the window which contains the node (or of the main window)"""
    import gi

    gi.require_version("GdkX11", "4.0")
    from gi.repository import GdkX11

    return GdkX11.X11Surface.get_xid(_window(node_id).get_surface())


def _cmd_activate(node_id=None):
    """Ask the window manager to activate the window which contains the node (or the main
    window), like a user would click on it. Return True if the window is active."""
    window = _window(node_id)
    if not window.is_active():
        window.present()
    return window.is_active()


def _cmd_grab_focus(node_id):
    Gtk = _gtk()
    widget, virtual = _resolve(node_id)
    if isinstance(widget, Gtk.Window):
        widget.present()
        return True
    widget.grab_focus()
    if virtual and virtual[0] == "cell":
        path = Gtk.TreePath.new_from_indices([int(virtual[1])])
        widget.set_cursor(path, widget.get_column(int(virtual[2])), False)
    elif virtual and virtual[0] == "item":
        path = Gtk.TreePath.new_from_indices([int(virtual[1])])
        widget.set_cursor(path, None, False)
    return True


def _cmd_set_text(node_id, text):
    widget, _virtual = _resolve(node_id)
    widget.set_text(text)
    return True

def _cmd_clear_clipboard():
    from gi.repository import Gdk

    # Become the owner of the clipboard, without any content
    Gdk.Display.get_default().get_clipboard().set_content(None)
    return True


_COMMANDS = {
    "windows": _cmd_windows,
    "tree": _cmd_tree,
    "info": _cmd_info,
    "parent": _cmd_parent,
    "geometry": _cmd_geometry,
    "toplevel_xid": _cmd_toplevel_xid,
    "activate": _cmd_activate,
    "grab_focus": _cmd_grab_focus,
    "set_text": _cmd_set_text,
    "clear_clipboard": _cmd_clear_clipboard,
}
