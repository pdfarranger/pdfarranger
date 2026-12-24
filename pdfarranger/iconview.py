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

from gi.repository import Gtk
from gi.repository import Gdk
from gi.repository import GLib
from gi.repository import Graphene
from math import pi


def widget_to_bin_coords(iconview, x, y):
    """Replacement for Gtk.IconView.convert_widget_to_bin_window_coords() (GTK 3)"""
    return (x + iconview.get_hadjustment().get_value(),
            y + iconview.get_vadjustment().get_value())


class ControllerEvent:
    """Event data of an event controller with a GTK 3 Gdk.Event like interface"""

    def __init__(self, controller, x=0, y=0, n_press=1, keyval=None):
        self.controller = controller
        self.x = x
        self.y = y
        self.n_press = n_press
        self.keyval = keyval
        self.state = controller.get_current_event_state()
        self.time = controller.get_current_event_time()
        self.button = 0
        if isinstance(controller, Gtk.GestureSingle):
            self.button = controller.get_current_button()


class IconView(Gtk.IconView):
    """A Gtk.IconView which reports its size allocation (no size-allocate signal in GTK 4)"""

    def __init__(self, model, size_allocate_callback):
        super().__init__(model=model)
        self.size_allocate_callback = size_allocate_callback
        self.pending_scroll = None

    def do_size_allocate(self, width, height, baseline):
        Gtk.IconView.do_size_allocate(self, width, height, baseline)
        self.size_allocate_callback(self, width, height)
        if self.pending_scroll is not None:
            # The layout is done in size_allocate. Scroll when the size allocation is
            # finished, changing the adjustments now would trigger a new allocation.
            GLib.idle_add(self._scroll_pending, priority=GLib.PRIORITY_HIGH_IDLE)

    def scroll_to_path_after_layout(self, path, use_align=False, row_align=0, col_align=0):
        """Like scroll_to_path() but wait for the next layout of the iconview.

        With GTK 3 scroll_to_path() waited for a pending layout. GTK 4 scrolls at once with
        the cell positions of the last layout, which are wrong when the cell size has just
        been changed (zoom, rotation), so the target page could be far away from the view.
        """
        ref = Gtk.TreeRowReference.new(self.get_model(), path)
        self.pending_scroll = (ref, use_align, row_align, col_align)
        self.queue_resize()

    def scroll_to_path(self, path, use_align=False, row_align=0, col_align=0):
        """Like Gtk.IconView.scroll_to_path() but with a working use_align.

        With use_align the GTK 4 Gtk.IconView adds the current scroll position to the new
        one (in GTK 3 it was compensated by the position of the bin window), so the more the
        view was scrolled, the further it missed the target page.
        """
        found, rect = Gtk.IconView.get_cell_rect(self, path, None)  # content coordinates
        if not use_align or not found:
            # Without a layout GTK stores the path and scrolls after the next layout
            Gtk.IconView.scroll_to_path(self, path, use_align, row_align, col_align)
            return
        for adj, pos, size, view_size, align in (
                (self.get_vadjustment(), rect.y, rect.height, self.get_height(), row_align),
                (self.get_hadjustment(), rect.x, rect.width, self.get_width(), col_align)):
            value = pos - align * (view_size - size)
            adj.set_value(min(max(value, adj.get_lower()), adj.get_upper() - adj.get_page_size()))

    def _scroll_pending(self):
        if self.pending_scroll is None:
            return False
        ref, use_align, row_align, col_align = self.pending_scroll
        self.pending_scroll = None
        path = ref.get_path() if ref.valid() else None
        if path is not None:
            self.scroll_to_path(path, use_align, row_align, col_align)
        return False

    def get_cell_rect(self, path, cell=None):
        """Like Gtk.IconView.get_cell_rect() but in widget coordinates as in GTK 3"""
        found, rect = Gtk.IconView.get_cell_rect(self, path, cell)
        rect.x -= int(self.get_hadjustment().get_value())
        rect.y -= int(self.get_vadjustment().get_value())
        return found, rect


class CellRendererImage(Gtk.CellRenderer):
    def __init__(self):
        Gtk.CellRenderer.__init__(self)
        self.th1 = 2.  # border thickness
        self.th2 = 3.  # shadow thickness
        self.page = None

    def set_page(self, page):
        self.page = page

    def get_geometry(self):
        rotation = int(self.page.angle) % 360
        rotation = round(rotation / 90) * 90
        w0 = self.page.thumbnail.get_width()
        h0 = self.page.thumbnail.get_height()
        if rotation == 90 or rotation == 270:
            w1, h1 = h0, w0
        else:
            w1, h1 = w0, h0
        w2 = self.page.width_in_pixel()
        h2 = self.page.height_in_pixel()

        return w0, h0, w1, h1, w2, h2, rotation

    def do_snapshot(self, snapshot, _widget, _background_area, cell_area, _flags):
        if not self.page.thumbnail:
            return
        bounds = Graphene.Rect().init(cell_area.x, cell_area.y, cell_area.width, cell_area.height)
        window = snapshot.append_cairo(bounds)

        w0, h0, w1, h1, w2, h2, rotation = self.get_geometry()
        th = int(2 * self.th1 + self.th2)
        w = w2 + th
        h = h2 + th

        x = cell_area.x
        y = cell_area.y
        if cell_area and w > 0 and h > 0:
            x += self.get_property('xalign') * (cell_area.width - w)
            y += self.get_property('yalign') * (cell_area.height - h)
        window.translate(int(0.5 + x), int(0.5 + y))

        # shadow
        window.set_source_rgb(0.5, 0.5, 0.5)
        window.rectangle(th, th, w2, h2)
        window.fill()

        # border
        window.set_source_rgb(0, 0, 0)
        window.rectangle(0, 0, w2 + 2 * self.th1, h2 + 2 * self.th1)
        window.fill()

        # image
        window.set_source_rgb(1, 1, 1)
        window.rectangle(self.th1, self.th1, w2, h2)
        window.fill_preserve()
        window.clip()

        window.translate(self.th1, self.th1)
        scale = self.page.resample * self.page.zoom
        window.scale(scale, scale)
        if rotation > 0:
            window.translate(w1 / 2, h1 / 2)
            window.rotate(rotation * pi / 180)
            window.translate(-w0 / 2, -h0 / 2)

        window.set_source_surface(self.page.thumbnail)
        window.paint()

        # rectangles around found text
        rectangles = self.page.find_rectangles
        if rectangles is None:
            return
        window.set_line_width(2)
        window.set_source_rgb(1, 0, 0)
        for r in rectangles:
            rx = r.x1 * self.page.zoom * self.page.scale / scale
            ry = h0 - r.y2 * self.page.zoom * self.page.scale / scale
            rw = (r.x2 - r.x1) * self.page.zoom * self.page.scale / scale
            rh = (r.y2 - r.y1) * self.page.zoom * self.page.scale / scale
            window.rectangle(rx, ry, rw, rh)
        window.stroke()

    def get_size(self):
        th = int(2 * self.th1 + self.th2)
        w = self.page.width_in_pixel() + th
        h = self.page.height_in_pixel() + th
        w += 2 * self.get_property('xpad')
        h += 2 * self.get_property('ypad')
        return int(w), int(h)

    def do_get_preferred_width(self, _widget):
        w = self.get_size()[0]
        return w, w

    def do_get_preferred_height(self, _widget):
        h = self.get_size()[1]
        return h, h


class IconviewCursor(object):
    """Move cursor, select pages and scroll with navigation keys."""
    def __init__(self, app):
        self.app = app
        self.model = self.app.iconview.get_model()
        self.move_cursor = True
        self.event = None
        self.iconview = None
        self.sel_start_page = None
        self.cursor_page_nr = 0
        self.cursor_page_nr_new = 0
        self.cursor_is_visible = False

    def handler(self, iconview, event):
        """Do all steps involved in cursor moving."""
        self.iconview = iconview
        self.event = event
        self.set_initial()
        self.set_selection_start_page()
        if self.move_cursor:
            self.move()
        self.select()
        self.scroll_iconview()

    def set_initial(self):
        """Cursor initial set."""
        self.move_cursor = True
        selection = self.iconview.get_selected_items()
        if len(selection) == 0:
            self.cursor_is_visible = False
        if selection and not self.iconview.get_cursor()[1] in selection:
            selection.sort(key=lambda x: x.get_indices()[0])
            self.iconview.set_cursor(selection[-1], None, False)
            if self.event.state & Gdk.ModifierType.SHIFT_MASK:
                self.sel_start_page = Gtk.TreePath.get_indices(selection[-1])[0]
                self.iconview.unselect_all()
        elif not self.iconview.get_cursor()[0]:
            if self.event.keyval == Gdk.KEY_End:
                self.cursor_page_nr_new = len(self.model) - 1
            else:
                self.cursor_page_nr_new = 0
            cursor_path_new = Gtk.TreePath.new_from_indices([self.cursor_page_nr_new])
            self.iconview.set_cursor(cursor_path_new, None, False)
            self.move_cursor = False
            self.iconview.unselect_all()

    def set_selection_start_page(self):
        """Set selection start page when shift + navigation keys are used."""
        if self.sel_start_page is None and self.event.state & Gdk.ModifierType.SHIFT_MASK:
            self.sel_start_page = Gtk.TreePath.get_indices(self.iconview.get_cursor()[1])[0]
            self.iconview.unselect_all()
        elif not self.event.state & Gdk.ModifierType.SHIFT_MASK:
            self.sel_start_page = None

    def move(self):
        """Move iconview cursor with navigation keys."""
        cursor_path = self.iconview.get_cursor()[1]
        self.cursor_page_nr = Gtk.TreePath.get_indices(cursor_path)[0]
        cursor_y = self.iconview.get_cell_rect(cursor_path)[1].y
        page_size = self.app.sw.get_vadjustment().get_page_size()
        spacing = self.iconview.get_row_spacing()
        columns_nr = self.iconview.get_columns()
        if self.event.keyval == Gdk.KEY_Up:
            step = 0 if self.cursor_page_nr - columns_nr < 0 else columns_nr
            self.cursor_page_nr_new = self.cursor_page_nr - step
        elif self.event.keyval == Gdk.KEY_Down:
            step = 0 if self.cursor_page_nr + columns_nr > len(self.model) - 1 else columns_nr
            self.cursor_page_nr_new = self.cursor_page_nr + step
        elif self.event.keyval == Gdk.KEY_Left:
            if self.iconview.get_direction() == Gtk.TextDirection.LTR:
                self.cursor_page_nr_new = max(self.cursor_page_nr - 1, 0)
            else:
                self.cursor_page_nr_new = min(self.cursor_page_nr + 1, len(self.model) - 1)
        elif self.event.keyval == Gdk.KEY_Right:
            if self.iconview.get_direction() == Gtk.TextDirection.LTR:
                self.cursor_page_nr_new = min(self.cursor_page_nr + 1, len(self.model) - 1)
            else:
                self.cursor_page_nr_new = max(self.cursor_page_nr - 1, 0)
        elif self.event.keyval == Gdk.KEY_Home:
            self.cursor_page_nr_new = 0
        elif self.event.keyval == Gdk.KEY_End:
            self.cursor_page_nr_new = len(self.model) - 1
        elif self.event.keyval in [Gdk.KEY_Page_Up, Gdk.KEY_KP_Page_Up]:
            for self.cursor_page_nr_new in range(self.cursor_page_nr, -1, -columns_nr):
                new_path = Gtk.TreePath.new_from_indices([self.cursor_page_nr_new])
                new_y = self.iconview.get_cell_rect(new_path)[1].y
                if new_y < cursor_y - page_size - spacing:
                    self.cursor_page_nr_new += columns_nr
                    break
        elif self.event.keyval in [Gdk.KEY_Page_Down, Gdk.KEY_KP_Page_Down]:
            for self.cursor_page_nr_new in range(self.cursor_page_nr, len(self.model), columns_nr):
                new_path = Gtk.TreePath.new_from_indices([self.cursor_page_nr_new])
                new_y = self.iconview.get_cell_rect(new_path)[1].y
                if new_y > cursor_y + page_size + spacing:
                    self.cursor_page_nr_new -= columns_nr
                    break
        self.iconview.unselect_path(cursor_path)
        if len(self.model) > 1 and not self.cursor_is_visible:
            step = 1 if self.iconview.get_item_column(cursor_path) == 0 else -1
            self.iconview.emit('move-cursor', Gtk.MovementStep.VISUAL_POSITIONS, step, False, False)
            self.cursor_is_visible = True
            self.iconview.unselect_all()
        cursor_path_new = Gtk.TreePath.new_from_indices([self.cursor_page_nr_new])
        sw_hpos = self.app.sw.get_hadjustment().get_value()
        self.iconview.set_cursor(cursor_path_new, None, False)
        self.app.sw.get_hadjustment().set_value(sw_hpos)

    def select(self):
        """Select iconview pages with shift + navigation keys."""
        if self.event.state & Gdk.ModifierType.SHIFT_MASK:
            if self.cursor_page_nr_new > self.sel_start_page > self.cursor_page_nr:
                for page_nr in range(self.cursor_page_nr, self.sel_start_page):
                    path = Gtk.TreePath.new_from_indices([page_nr])
                    self.iconview.unselect_path(path)
            elif self.cursor_page_nr_new < self.sel_start_page < self.cursor_page_nr:
                for page_nr in range(self.sel_start_page, self.cursor_page_nr):
                    path = Gtk.TreePath.new_from_indices([page_nr])
                    self.iconview.unselect_path(path)
            elif self.cursor_page_nr_new == self.sel_start_page:
                self.iconview.unselect_all()
            step = -1 if self.cursor_page_nr_new < self.sel_start_page else 1
            for page_nr in range(self.cursor_page_nr_new, self.cursor_page_nr + step, step):
                path = Gtk.TreePath.new_from_indices([page_nr])
                self.iconview.unselect_path(path)
            for page_nr in range(self.sel_start_page, self.cursor_page_nr_new + step, step):
                path = Gtk.TreePath.new_from_indices([page_nr])
                self.iconview.select_path(path)
        else:
            self.iconview.unselect_all()
            cursor_path_new = Gtk.TreePath.new_from_indices([self.cursor_page_nr_new])
            self.iconview.select_path(cursor_path_new)

    def scroll_iconview(self):
        """Scroll in order to keep cursor visible in window."""
        sw_vadj = self.app.sw.get_vadjustment()
        sw_vpos = sw_vadj.get_value()
        cursor_path_new = Gtk.TreePath.new_from_indices([self.cursor_page_nr_new])
        cell_rect = self.iconview.get_cell_rect(cursor_path_new)[1]
        cell_height = cell_rect.height
        cell_y = widget_to_bin_coords(self.iconview, cell_rect.x, cell_rect.y)[1]
        sw_height = self.app.sw.get_allocated_height()
        columns_nr = self.iconview.get_columns()
        up = self.cursor_page_nr_new < self.cursor_page_nr
        at_min = self.cursor_page_nr_new - columns_nr < 0
        down = self.cursor_page_nr_new > self.cursor_page_nr
        at_max = self.cursor_page_nr_new + columns_nr > len(self.model) - 1
        if up or at_min:
            sw_vpos = min(max(sw_vpos, cell_y + cell_height - sw_height), cell_y)
        elif down or at_max:
            sw_vpos = max(min(sw_vpos, cell_y), cell_y + cell_height - sw_height)
        sw_vadj.set_value(sw_vpos)


class IconviewDragSelect:
    """
    Drag-select when clicking between items and dragging mouse pointer.

    Click + drag-select selects the range from click location to drag location.
    Shift + click + drag-select adds more items to selection.
    Control + click + drag-select toggles selection.
    """
    def __init__(self, app):
        self.app = app
        self.iconview = app.iconview
        self.model = app.iconview.get_model()
        self.range_start = 0
        self.range_end = 0
        self.click_location = None
        self.cursor_name_old = 'default'

    def click(self, event):
        """Store the click location."""
        if len(self.model) == 0:
            self.click_location = None
            return
        self.click_location = self.get_location(event.x, event.y)
        if self.click_location:
            self.set_mouse_cursor('text')
            self.range_start = int(self.click_location + 0.5)
            self.range_end = self.range_start
            self.control_is_pressed = event.state & Gdk.ModifierType.CONTROL_MASK
            self.shift_is_pressed = event.state & Gdk.ModifierType.SHIFT_MASK
            if self.control_is_pressed or self.shift_is_pressed:
                self.selection_list = []
                for row in self.model:
                    self.selection_list.append(self.iconview.path_is_selected(row.path))

    def motion(self, event=None, step=0):
        """Get drag location and select or deselect items."""
        if not self.click_location:
            return False
        sw_vadj = self.app.sw.get_vadjustment()
        sw_vpos = sw_vadj.get_value()
        if event:
            self.event_x = event.x
            event_y = self.event_y = event.y + step
            self.sw_vpos = sw_vpos
            if not event.state & Gdk.ModifierType.CONTROL_MASK:
                self.control_is_pressed = False
            if not event.state & Gdk.ModifierType.SHIFT_MASK:
                self.shift_is_pressed = False
        else:
            event_y = self.event_y - self.sw_vpos + sw_vpos + step
        drag_location = self.get_location(self.event_x, event_y)
        if drag_location is None:
            return False
        selection_changed = self.select(drag_location)
        return selection_changed

    def select(self, drag_location):
        """Select or deselect items between click location and current mouse pointer location."""
        range_start_old = self.range_start
        range_end_old = self.range_end
        if drag_location > self.click_location:
            self.range_start = int(self.click_location + 0.5)
            self.range_end = int(drag_location + 1)
        else:
            self.range_start = int(drag_location + 0.5)
            self.range_end = int(self.click_location + 1)
        if self.range_start == range_start_old and self.range_end == range_end_old:
            return False
        changed_range_start = min(self.range_start, range_start_old)
        changed_range_end = max(self.range_end, range_end_old)
        for page_nr in range(changed_range_start, changed_range_end):
            path = Gtk.TreePath.new_from_indices([page_nr])
            if self.control_is_pressed:
                if page_nr in range(self.range_start, self.range_end):
                    if self.selection_list[page_nr]:
                        self.iconview.unselect_path(path)
                    else:
                        self.iconview.select_path(path)
                else:
                    if self.selection_list[page_nr]:
                        self.iconview.select_path(path)
                    else:
                        self.iconview.unselect_path(path)
            elif self.shift_is_pressed:
                if page_nr in range(self.range_start, self.range_end):
                    self.iconview.select_path(path)
                elif not self.selection_list[page_nr]:
                    self.iconview.unselect_path(path)
            else:
                if page_nr in range(self.range_start, self.range_end):
                    self.iconview.select_path(path)
                else:
                    self.iconview.unselect_path(path)
        return True

    def get_location(self, x, y):
        """
        Get mouse pointer location.

        E.g. Location is 2.0 when pointer is on item 2.
             Location is 2.5 when pointer is between item 2 and 3.
        """
        last = self.iconview.get_cell_rect(self.model[-1].path)[1]
        if last.width < 50:
            # Avoid seg fault if calling get_path_at_pos before iconview is ready
            return None
        last_x, last_y = widget_to_bin_coords(self.iconview, last.x, last.y)
        x_step = last.width - 2 * self.iconview.get_item_padding() - 1
        y_step = self.iconview.get_row_spacing() + 2 * self.iconview.get_item_padding() + 1
        search_pos = [('XY', x, y),
                      ('Right', x + x_step, y),
                      ('Left', x - x_step, y),
                      ('Below', x, y + y_step),
                      ('Below', x + x_step, y + y_step),
                      ('Below', x - x_step, y + y_step),
                      ('Above', x, y - y_step),
                      ('Above', x + x_step, y - y_step),
                      ('Above', x - x_step, y - y_step),
                      ('Zero', 0, 0)]
        ind = 0
        for pos, x_s, y_s in search_pos:
            path = self.iconview.get_path_at_pos(x_s, y_s)
            if path:
                ind = Gtk.TreePath.get_indices(path)[0]
                break
        add = 0.5 if self.iconview.get_direction() == Gtk.TextDirection.LTR else -0.5
        if pos == 'XY':
            location = ind
        elif pos == 'Right':
            location = ind - add
        elif pos == 'Left':
            location = ind + add
        elif pos == 'Below':
            location = ind - self.iconview.get_item_column(path) - add
        elif pos == 'Above':
            location = ind + self.iconview.get_columns() - self.iconview.get_item_column(path) - add
        elif (y > last_y + last.height) or (y > last_y and x > last_x + last.width):
            location = len(self.model) - add
        elif y < 0:
            location = -add
        else:
            return None
        return min(location, len(self.model) - add)

    def set_mouse_cursor(self, cursor_name):
        """Set the cursor type specified by cursor_name."""
        if cursor_name == self.cursor_name_old:
            return
        self.iconview.set_cursor_from_name(cursor_name)
        self.cursor_name_old = cursor_name

    def end(self):
        self.set_mouse_cursor('default')
        self.click_location = None


class IconviewPanView:
    """Pan the view when pressing mouse wheel and moving mouse."""
    def __init__(self, app):
        self.iconview = app.iconview
        self.sw_hadj = app.sw.get_hadjustment()
        self.sw_vadj = app.sw.get_vadjustment()
        self.cursor_name = 'default'

    def click(self, event):
        self.cursor_name = 'move'
        self.iconview.set_cursor_from_name(self.cursor_name)
        self.click_x = event.x
        self.click_y = event.y

    def motion(self, event):
        if self.cursor_name == 'default':
            return
        self.sw_hadj.set_value(self.sw_hadj.get_value() + self.click_x - event.x)
        self.sw_vadj.set_value(self.sw_vadj.get_value() + self.click_y - event.y)

    def end(self):
        if self.cursor_name == 'default':
            return
        self.cursor_name = 'default'
        self.iconview.set_cursor_from_name(self.cursor_name)
