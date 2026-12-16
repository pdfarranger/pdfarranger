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

from gi.repository import Gtk, Gdk, GLib, GObject
import gettext
import cairo
import locale

from math import pi

from .core import Sides, Dims, PDFRenderer, dialog_run, margins, box_pack_start
from .exporter import get_in_memory_poppler_doc
from .iconview import ControllerEvent

_ = gettext.gettext


def scale(model, selection, factor):
    """Set the scale factor of a selection of pages."""
    changed = False
    try:
        width, height = factor
    except TypeError:
        width, height = None, None
    for path in selection:
        it = model.get_iter(path)
        page = model.get_value(it, 0)
        page_size = page.size.cropped(page.crop)
        if width is None:
            f = factor
        else:
            # TODO: allow to change aspect ratio
            f = min(*Dims(width, height) / page_size)
        # Page size must be in [72, 14400] (PDF standard requirement)
        f = max(f, *(Dims(72, 72) / page_size))
        f = min(f, *(Dims(14400, 14400) / page_size))
        if page.scale != f:
            changed = True
        page.resample = page.resample * f / page.scale
        for lp in page.layerpages:
            lp.scale = lp.scale * f / page.scale
        page.scale = f
        model.set_value(it, 0, page)
    return changed


class _LinkedSpinButton(Gtk.SpinButton):
    """ A spin button which can be bound to an other button """

    def __init__(self, minval, maxval, step, page=None):
        Gtk.SpinButton.__init__(self)
        self.set_digits(20)
        self.set_width_chars(9)
        self.connect("output", self.__output)
        self.set_range(minval, maxval)
        self.set_increments(step, step if page is None else page)
        self.changing_from_brother = False

    def __output(self, _user_data):
        """ output signal handler to remove unneeded 0 """
        s = locale.format_string("%.8g", self.get_adjustment().get_value())
        self.set_text(s)
        return True


class _RadioStackSwitcher(Gtk.Box):
    """ Same as GtkStackSwitcher but with radio button (i.e different semantic) """

    def __init__(self, margin=10):
        super().__init__()
        self.props.orientation = Gtk.Orientation.VERTICAL
        self.set_spacing(margin)
        self.set_properties(**margins(margin))
        self.radiogroup = []
        self.stack = Gtk.Stack()
        self.button_box = Gtk.Box()
        self.button_box.set_spacing(margin)
        self.append(self.button_box)
        self.append(self.stack)
        self.selected_child = None
        self.selected_name = None

    def add_named(self, child, name, title):
        radio = Gtk.CheckButton(label=title)
        if len(self.radiogroup) > 0:
            radio.set_group(self.radiogroup[-1])
        else:
            radio.set_active(True)
        self.radiogroup.append(radio)
        radio.set_hexpand(True)
        radio.set_halign(Gtk.Align.CENTER)
        radio.connect("toggled", self.__radio_handler, name)
        self.button_box.append(radio)
        self.stack.add_named(child, name)
        if self.selected_child is None:
            self.selected_child = child
            self.selected_name = name

    def __radio_handler(self, button, name):
        if button.props.active:
            self.stack.set_visible_child_name(name)
            self.selected_name = name
            self.selected_child = self.stack.get_child_by_name(name)


class _RelativeScalingWidget(Gtk.Box):
    """ A form to specify the relative scaling factor """

    def __init__(self, current_scale, margin=10):
        super().__init__(valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
        self.props.spacing = margin
        self.append(Gtk.Label(label=_("Scale factor")))
        # Largest page size is 200 inch and smallest is 1 inch
        # so we can set a min and max
        self.entry = _LinkedSpinButton(100 / 200.0, 100 * 200.0, 1, 10)
        self.entry.set_activates_default(True)
        self.append(self.entry)
        self.append(Gtk.Label(label=_("%")))
        self.entry.set_value(current_scale * 100)

    def get_value(self):
        return self.entry.get_value() / 100


class PaperSizeWidget(Gtk.Grid):
    def __init__(self, size, margin=16):
        super().__init__(row_spacing=8, column_spacing=8, row_homogeneous=True,
                         **margins(margin))

        self.attach(Gtk.Label(label=_("Paper size"), halign=Gtk.Align.START), 1, 1, 1, 1)
        self.combo = Gtk.ComboBoxText()
        self.combo_changed_id = self.combo.connect('changed', self.paper_size_changed)
        self.papers = [Gtk.PaperSize.new_custom('Custom', _("Custom"), 0, 0, Gtk.Unit.MM)]
        paper_list = ['iso_a0', 'iso_a1', 'iso_a2', 'iso_a3', 'iso_a4', 'iso_a5', 'na_letter', 'na_legal', 'na_ledger']
        self.papers += [Gtk.PaperSize.new(p) for p in paper_list]
        for p in self.papers:
            p.size = [round(p.get_width(Gtk.Unit.MM), 5), round(p.get_height(Gtk.Unit.MM), 5)]
            self.combo.append(None, p.get_display_name())
        self.attach(self.combo, 2, 1, 1, 1)

        self.attach(Gtk.Label(label=_("Width"), halign=Gtk.Align.START), 1, 2, 1, 1)
        self.width_entry = _LinkedSpinButton(25.4, 5080, 1, 0)
        self.width_entry.set_activates_default(True)
        self.w_entry_id = self.width_entry.connect('value-changed', self.width_changed)
        self.attach(self.width_entry, 2, 2, 1, 1)
        self.attach(Gtk.Label(label=_("mm"), halign=Gtk.Align.START), 4, 2, 1, 1)

        self.attach(Gtk.Label(label=_("Height"), halign=Gtk.Align.START), 1, 3, 1, 1)
        self.height_entry = _LinkedSpinButton(25.4, 5080, 1, 10)
        self.height_entry.set_activates_default(True)
        self.h_entry_id = self.height_entry.connect('value-changed', self.height_changed)
        self.attach(self.height_entry, 2, 3, 1, 1)
        self.attach(Gtk.Label(label=_("mm"), halign=Gtk.Align.START), 4, 3, 1, 1)

        self.attach(Gtk.Label(label=_("Orientation"), halign=Gtk.Align.START), 1, 4, 1, 1)
        self.port = Gtk.CheckButton(label=_("Portrait"), active=True)
        self.land = Gtk.CheckButton(label=_("Landscape"), group=self.port)
        self.port.connect('toggled', self.orientation_clicked)
        box1 = Gtk.Box()
        box_pack_start(box1, self.port, True, True, 0)
        box_pack_start(box1, self.land, True, True, 0)
        self.attach(box1, 2, 4, 1, 1)

        box2 = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box_pack_start(box2, Gtk.Label(label="┐"), True, True, 0)
        self.ratio_cb = Gtk.CheckButton(margin_top=1)
        box_pack_start(box2, self.ratio_cb, True, True, 0)
        box_pack_start(box2, Gtk.Label(label="┘"), True, True, 0)
        self.attach(box2, 3, 2, 1, 2)

        if size is None:
            size = [210, 297]  # A4 by default
            self.ratio_cb.set_sensitive(False)
        else:
            self.ratio_cb.set_active(True)
            self.ratio_cb.connect('toggled', self.width_changed)

        self.ratios = [size[0] / size[1], size[1] / size[0]]
        self.set_entry_size(size)
        self.select_paper_and_orientation()
        self.update_entry_limits()
        self.ratio_cb.connect('toggled', self.update_entry_limits)

    def update_entry_limits(self, _widget=None):
        r = self.ratios if self.ratio_cb.get_active() else [1, 1]
        wrange = max(25.4, 25.4 * r[0]), min(5080, 5080 * r[0])
        hrange = max(25.4, 25.4 * r[1]), min(5080, 5080 * r[1])
        self.width_entry.set_range(*wrange)
        self.height_entry.set_range(*hrange)

    def width_changed(self, _widget):
        if self.ratio_cb.get_active():
            width = self.width_entry.get_value()
            self.set_entry_size((width, width / self.ratios[0]))
        self.select_paper_and_orientation()

    def height_changed(self, _widget):
        if self.ratio_cb.get_active():
            height = self.height_entry.get_value()
            self.set_entry_size((height / self.ratios[1], height))
        self.select_paper_and_orientation()

    def orientation_clicked(self, _widget):
        size = self.get_value(Gtk.Unit.MM)
        self.width_entry.set_range(25.4, 5080)
        self.height_entry.set_range(25.4, 5080)
        # The landscape button may not be active yet when the portrait button is deactivated
        landscape = not self.port.get_active()
        self.set_entry_size(sorted(size, reverse=landscape))
        self.ratios.sort(reverse=landscape)
        self.update_entry_limits()

    def paper_size_changed(self, combo):
        paper = self.papers[combo.get_active()]
        size = paper.get_width(Gtk.Unit.MM), paper.get_height(Gtk.Unit.MM)
        self.set_entry_size(sorted(size, reverse=self.land.get_active()))
        if round(size[0] / size[1], 5) not in [round(r, 5) for r in self.ratios]:
            self.ratio_cb.set_active(False)
            self.update_entry_limits()

    def select_paper_and_orientation(self):
        size = self.get_value(Gtk.Unit.MM)
        self.papers[0].set_size(*size, Gtk.Unit.MM)
        size = [round(s, 5) for s in size]
        for num, paper in reversed(list(enumerate(self.papers))):
            if paper.size in [size, size[::-1]]:
                break
        self.combo.set_active(num)
        # Like GTK 3 radio buttons: activate only, the other one is deactivated by the group
        if size[0] < size[1]:
            self.port.set_active(True)
        elif size[0] > size[1]:
            self.land.set_active(True)

    def set_entry_size(self, size):
        """Set entry size in mm"""
        with GObject.signal_handler_block(self.width_entry, self.w_entry_id):
            self.width_entry.set_value(size[0])
        with GObject.signal_handler_block(self.height_entry, self.h_entry_id):
            self.height_entry.set_value(size[1])

    def get_value(self, unit=Gtk.Unit.POINTS):
        """Get entry size in points or mm"""
        size = [self.width_entry.get_value(), self.height_entry.get_value()]
        if unit == Gtk.Unit.POINTS:
            size = [s * 72 / 25.4 for s in size]
        return size


class _CropHideWidget(Gtk.Frame):
    sides = ('L', 'R', 'T', 'B')
    side_names = {'L': _('Left'), 'R': _('Right'), 'T': _('Top'), 'B': _('Bottom')}
    opposite_sides = {'L': 'R', 'R': 'L', 'T': 'B', 'B': 'T'}

    def __init__(self, val, margin=12):
        super().__init__()
        self.add_css_class('flat')
        grid = Gtk.Grid(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        grid.set_column_spacing(margin)
        grid.set_row_spacing(margin)
        grid.set_properties(**margins(margin))
        self.set_child(grid)
        label = Gtk.Label(
            label=_(
                'Cropping/hiding does not remove any content '
                'from the PDF file, it only hides it.'
            )
        )
        label.set_properties(**margins(margin))
        label.set_wrap(True)
        label.set_max_width_chars(38)
        grid.attach(label, 0, 0, 3, 1)
        self.spin_changed_callback = None
        self.spin_list = []
        units = (
            # xgettext: no-python-format
            2 * [_('% of width')]
            # xgettext: no-python-format
            + 2 * [_('% of height')]
        )

        for row, side in enumerate(_CropHideWidget.sides):
            label = Gtk.Label(label=_CropHideWidget.side_names[side], xalign=0.0, yalign=0.5)
            grid.attach(label, 0, row + 1, 1, 1)

            adj = Gtk.Adjustment(
                value=100.0 * val.pop(0),
                lower=0.0,
                upper=90.0,
                step_increment=1.0,
                page_increment=5.0,
                page_size=0.0,
            )
            spin = Gtk.SpinButton(adjustment=adj, climb_rate=0, digits=1)
            spin.set_activates_default(True)
            spin.connect('value-changed', self.__set_value, self, side)
            self.spin_list.append(spin)
            grid.attach(spin, 1, row + 1, 1, 1)

            label = Gtk.Label(label=units.pop(0), xalign=0.0, yalign=0.5)
            grid.attach(label, 2, row + 1, 1, 1)

    @staticmethod
    def __set_value(spinbutton, self, side):
        opp_side = self.opposite_sides[side]
        adj = self.spin_list[self.sides.index(opp_side)].get_adjustment()
        limit = 90.0 - spinbutton.get_value()
        adj.set_upper(limit)
        opp_spinner = self.spin_list[self.sides.index(opp_side)]
        opp_spinner.set_value(min(opp_spinner.get_value(), limit))
        if callable(self.spin_changed_callback):
            self.spin_changed_callback()

    def set_spinb_changed_callback(self, callback):
        self.spin_changed_callback = callback

    def set_val(self, val, _cursor_name=None):
        for i, spin in enumerate(self.spin_list):
            spin.set_value(val[i] * 100)

    def get_val(self):
        return Sides(*(spin.get_value() / 100.0 for spin in self.spin_list))


class BaseDialog(Gtk.Dialog):
    def __init__(self, title, parent, prepend_buttons=None):
        buttons = () if prepend_buttons is None else prepend_buttons
        buttons += (
            _("_Cancel"), Gtk.ResponseType.CANCEL,
            _("_OK"), Gtk.ResponseType.OK,
        )
        super().__init__(
            title=title,
            transient_for=parent,
            modal=False,
        )
        self.add_buttons(*buttons)
        self.set_default_response(Gtk.ResponseType.OK)


class ScaleDialog(BaseDialog):
    """ A dialog box to define page size or scale factor """

    def __init__(self, model, selection, window):
        super().__init__(title=_("Page size"), parent=window)
        self.set_resizable(False)
        page = model.get_value(model.get_iter(selection[-1]), 0)
        paper_widget = PaperSizeWidget(page.size_in_mm(), margin=1)
        paper_widget.attach(Gtk.Label(label=_("Fit mode"), halign=Gtk.Align.START), 1, 5, 1, 1)
        self.combo = Gtk.ComboBoxText()
        self.combo.append('SCALE', _("Scale"))
        self.combo.append('SCALE-ADD-MARG', _("Scale & Add margins"))
        self.combo.append('CROP-ADD-MARG', _("Crop & Add margins"))
        self.combo.set_active(0)
        paper_widget.attach(self.combo, 2, 5, 1, 1)
        rel_widget = _RelativeScalingWidget(page.scale)
        self.scale_stack = _RadioStackSwitcher(margin=15)
        self.scale_stack.add_named(paper_widget, "Fit", _("Fit to paper"))
        self.scale_stack.add_named(rel_widget, "Relative", _("Relative"))
        pagesizeframe = Gtk.Frame()
        pagesizeframe.add_css_class('flat')
        pagesizeframe.set_child(self.scale_stack)
        box_pack_start(self.get_content_area(), pagesizeframe, True, True, 0)
        self.selection = selection

    def run_get(self):
        """ Open the dialog and return the size value """
        result = dialog_run(self)
        val = None
        if result == Gtk.ResponseType.OK:
            s = self.scale_stack
            mode = 'SCALE' if s.selected_name == 'Relative' else self.combo.get_active_id()
            val = s.selected_child.get_value(), mode
        self.destroy()
        return val


def white_borders(model, selection, pdfqueue):
    pages = [model[row][0].duplicate(incl_thumbnail=False) for row in selection]
    # Hidden parts are white and will be cropped also
    orig_crops = [p.crop.max(p.hide) for p in pages]
    # Create the temporary document without crops. They will be applied later
    for p in pages:
        p.crop = Sides()
    poppler_doc, _buf = get_in_memory_poppler_doc(pages, pdfqueue)

    crop = []
    for i, orig_crop in enumerate(orig_crops):
        poppler_page = poppler_doc.get_page(i)

        # Always render pages at 72 dpi whatever the zoom or scale of the page
        w, h = poppler_page.get_size()

        first_col = int(w * orig_crop.left)
        last_col = min(int(w), int(w * (1 - orig_crop.right) + 1))
        first_row = int(h * orig_crop.top)
        last_row = min(int(h), int(h * (1 - orig_crop.bottom) + 1))
        w = int(w)
        h = int(h)
        thumbnail = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
        cr = cairo.Context(thumbnail)
        poppler_page.render(cr)
        data = thumbnail.get_data().cast("i")
        whitecol = memoryview(b"\0" * (last_row - first_row) * 4).cast("i")
        whiterow = memoryview(b"\0" * (last_col - first_col) * 4).cast("i")
        crop_this_page = [0.0, 0.0, 0.0, 0.0]
        # Left
        for col in range(first_col, last_col):
            if data[col::w][first_row:last_row] != whitecol:
                crop_this_page[0] = (col - 1) / w
                break

        # Right
        for col in range(last_col - 1, first_col - 1, -1):
            if data[col::w][first_row:last_row] != whitecol:
                crop_this_page[1] = (w - col - 1) / w
                break

        # Top
        for row in range(first_row, last_row):
            if data[row * w : (row + 1) * w][first_col:last_col] != whiterow:
                crop_this_page[2] = (row - 1) / h
                break

        # Bottom
        for row in range(last_row - 1, first_row - 1, -1):
            if data[row * w : (row + 1) * w][first_col:last_col] != whiterow:
                crop_this_page[3] = (h - row - 1) / h
                break

        crop.append(Sides(*crop_this_page))
    return crop


class BlankPageDialog(BaseDialog):
    def __init__(self, size, window):
        super().__init__(title=_("Insert Blank Page"), parent=window)
        self.set_resizable(False)
        self.paper_widget = PaperSizeWidget(size)
        box_pack_start(self.get_content_area(), self.paper_widget, True, True, 0)

    def run_get(self):
        result = dialog_run(self)
        r = None
        if result == Gtk.ResponseType.OK:
            r = self.paper_widget.get_value()
        self.destroy()
        return r


class MergePagesDialog(BaseDialog):

    def __init__(self, window, size, equal):
        super().__init__(title=_("Merge Pages"), parent=window)
        self.size = size
        self.set_resizable(False)
        max_margin = int(((14400 - max(*size)) / 2) * 25.4 / 72)
        self.marg = Gtk.SpinButton.new_with_range(0, max_margin, 1)
        self.marg.set_activates_default(True)
        self.marg.connect('value-changed', self.on_sb_value_changed)
        self.cols = Gtk.SpinButton.new_with_range(1, 2, 1)
        self.cols.set_activates_default(True)
        self.cols.connect('value-changed', self.on_sb_value_changed)
        self.rows = Gtk.SpinButton.new_with_range(1, 1, 1)
        self.rows.set_activates_default(True)
        self.rows.connect('value-changed', self.on_sb_value_changed)

        marg_lbl1 = Gtk.Label(label=_("Margin"), halign=Gtk.Align.START)
        marg_lbl2 = Gtk.Label(label=_("mm"), halign=Gtk.Align.START)
        cols_lbl1 = Gtk.Label(label=_("Columns"), halign=Gtk.Align.START)
        rows_lbl1 = Gtk.Label(label=_("Rows"), halign=Gtk.Align.START)
        grid1 = Gtk.Grid(column_spacing=12, row_spacing=12, halign=Gtk.Align.CENTER,
                         **margins(12))
        grid1.attach(marg_lbl1, 0, 1, 1, 1)
        grid1.attach(self.marg, 1, 1, 1, 1)
        grid1.attach(marg_lbl2, 2, 1, 1, 1)
        grid1.attach(cols_lbl1, 0, 2, 1, 1)
        grid1.attach(self.cols, 1, 2, 1, 1)
        grid1.attach(rows_lbl1, 0, 3, 1, 1)
        grid1.attach(self.rows, 1, 3, 1, 1)
        vbox = self.get_content_area()
        box_pack_start(vbox, grid1, False, False, 8)

        self.hor = Gtk.CheckButton(label=_("Horizontal"), active=True)
        vrt = Gtk.CheckButton(label=_("Vertical"), group=self.hor)
        self.l_r = Gtk.CheckButton(label=_("Left to Right"), active=True)
        r_l = Gtk.CheckButton(label=_("Right to Left"), group=self.l_r)
        self.t_b = Gtk.CheckButton(label=_("Top to Bottom"), active=True)
        b_t = Gtk.CheckButton(label=_("Bottom to Top"), group=self.t_b)
        grid2 = Gtk.Grid(column_spacing=6, row_spacing=12, halign=Gtk.Align.CENTER,
                         **margins(12))
        grid2.attach(self.hor, 0, 1, 1, 1)
        grid2.attach(vrt, 1, 1, 1, 1)
        grid2.attach(self.l_r, 0, 2, 1, 1)
        grid2.attach(r_l, 1, 2, 1, 1)
        grid2.attach(self.t_b, 0, 3, 1, 1)
        grid2.attach(b_t, 1, 3, 1, 1)
        frame1 = Gtk.Frame(label=_("Page Order"), **margins(8))
        frame1.set_child(grid2)
        box_pack_start(vbox, frame1, False, False, 0)

        t = "" if equal else _("Non-uniform page size - using max size")
        warn_lbl = Gtk.Label(label=t, wrap=True, width_chars=36, max_width_chars=36,
                             **margins(8))
        box_pack_start(vbox, warn_lbl, False, False, 0)
        self.size_lbl = Gtk.Label(halign=Gtk.Align.CENTER, margin_bottom=16)
        box_pack_start(vbox, self.size_lbl, False, False, 0)

    def size_with_margin(self):
        width = self.size[0] + 2 * self.marg.get_value() * 72 / 25.4
        height = self.size[1] + 2 * self.marg.get_value() * 72 / 25.4
        return width, height

    def on_sb_value_changed(self, _button):
        width, height = self.size_with_margin()
        self.cols.set_range(1, 14400 // width)
        self.rows.set_range(1, 14400 // height)
        cols = int(self.cols.get_value())
        rows = int(self.rows.get_value())
        width = str(round(cols * width * 25.4 / 72, 1))
        height = str(round(rows * height * 25.4 / 72, 1))
        t =  _("Merged page size:") + " " + width + _("mm") + " \u00D7 " + height + _("mm")
        self.size_lbl.set_label(t)

    def run_get(self):
        self.cols.set_value(2)
        result = dialog_run(self)
        if result != Gtk.ResponseType.OK:
            self.destroy()
            return None
        cols = int(self.cols.get_value())
        rows = int(self.rows.get_value())
        range_cols = range(cols) if self.l_r.get_active() else range(cols)[::-1]
        range_rows = range(rows) if self.t_b.get_active() else range(rows)[::-1]
        if self.hor.get_active():
            order = [(row, col) for row in range_rows for col in range_cols]
        else:
            order = [(row, col) for col in range_cols for row in range_rows]
        self.destroy()
        return cols, rows, order, self.size_with_margin()


class _OffsetWidget(Gtk.Frame):
    def __init__(self, offset):
        super().__init__()
        self.add_css_class('flat')
        self.spinb_x = Gtk.SpinButton.new_with_range(0, 100, 1)
        self.spinb_x.set_activates_default(True)
        self.spinb_x.set_digits(1)
        self.spinb_x.connect('value-changed', self.spinb_val_changed)
        self.spinb_y = Gtk.SpinButton.new_with_range(0, 100, 1)
        self.spinb_y.set_activates_default(True)
        self.spinb_y.set_digits(1)
        self.spinb_y.connect('value-changed', self.spinb_val_changed)
        self.spinb_changed_callback = None

        lbl1_x = Gtk.Label(label=_("Horizontal offset"), halign=Gtk.Align.START)
        lbl2_x = Gtk.Label(label=_("%"), halign=Gtk.Align.START)
        lbl1_y = Gtk.Label(label=_("Vertical offset"), halign=Gtk.Align.START)
        lbl2_y = Gtk.Label(label=_("%"), halign=Gtk.Align.START)
        grid = Gtk.Grid(column_spacing=12, row_spacing=12, halign=Gtk.Align.CENTER,
                        **margins(12))
        grid.attach(lbl1_x, 0, 1, 1, 1)
        grid.attach(self.spinb_x, 1, 1, 1, 1)
        grid.attach(lbl2_x, 2, 1, 1, 1)
        grid.attach(lbl1_y, 0, 2, 1, 1)
        grid.attach(self.spinb_y, 1, 2, 1, 1)
        grid.attach(lbl2_y, 2, 2, 1, 1)
        self.set_child(grid)

        self.spinb_x.set_value(offset[0] * 100)
        self.spinb_y.set_value(offset[1] * 100)
        self.rescale = 1

    def set_model(self, damodel):
        """Allow the widget access to the model to read page sizes and resize the pasted page"""
        self.damodel = damodel
        lpage = damodel[1][0]
        self.scale_old = [lpage.scale] + [lp.scale for lp in lpage.layerpages]

    def spinb_val_changed(self, spinbutton):
        if callable(self.spinb_changed_callback):
            self.spinb_changed_callback()

    def set_spinb_changed_callback(self, callback):
        self.spinb_changed_callback = callback

    def set_val(self, values, cursor_name):
        """Place the page inside the rectangle by adjusting offset and scale.'"""

        # Calculate the needed rescale
        if cursor_name != 'move':
            dpage, lpage = [page for [page] in self.damodel]
            dw, dh = dpage.size_in_pixel()
            lw, lh = lpage.size_in_pixel()
            rw = max(10, dw * (1 - values.left - values.right))
            rh = max(10, dh * (1 - values.top - values.bottom))
            lpage.scale *= min(rw / lw, rh / lh)
            self.rescale = lpage.scale / self.scale_old[0]
            for num, lp in enumerate(lpage.layerpages, 1):
                lp.scale = self.rescale * self.scale_old[num]

        # Store the values as 'page size diff offset'
        tscale = self.transform_scale()
        if cursor_name == 'nw-resize':
            self.spinb_x.set_value(100 - values.right * tscale.right)
            self.spinb_y.set_value(100 - values.bottom * tscale.bottom)
        elif cursor_name == 'sw-resize':
            self.spinb_x.set_value(100 - values.right * tscale.right)
            self.spinb_y.set_value(values.top * tscale.top)
        elif cursor_name == 'ne-resize':
            self.spinb_x.set_value(values.left * tscale.left)
            self.spinb_y.set_value(100 - values.bottom * tscale.bottom)
        else:
            self.spinb_x.set_value(values.left * tscale.left)
            self.spinb_y.set_value(values.top * tscale.top)

    def get_val(self):
        """Get left, right, top, bottom offset from dest page edges."""
        xval = self.spinb_x.get_value()
        yval = self.spinb_y.get_value()
        return Sides(xval, 100 - xval, yval, 100 - yval) / self.transform_scale()

    def get_diff_offset(self):
        """Get the fraction of page size differance at top-left."""
        return self.spinb_x.get_value() / 100, self.spinb_y.get_value() / 100

    def get_rescale(self):
        """The factor by which the old page scale should be multiplied."""
        return self.rescale

    def transform_scale(self):
        """Set scale between 'destination page edge offset' and 'page size diff offset.'

        The model stores the offset as 'destination page edge offset':
        left/top 0%: left/top of the pasted page is at left/top of the page
        left/top 50%: left/top of the pasted page is at the center of the page
        left/top 100%: left/top of the pasted page is at right/bottom (and not visible at all)

        The widget stores the offset as 'page size diff offset':
        left/top 0%: pasted page is all to left/top
        left/top 50%: pasted page is centered
        left/top 100%: pasted page is all to right/bottom (and still fully visible)

        The 'transform scale' factor scales between the two ways of expressing the offset.
        """
        dpage, lpage = [page for [page] in self.damodel]
        dw, dh = dpage.size_in_pixel()
        lw, lh = lpage.size_in_pixel()
        scalex = 100 * dw / (dw - lw) if dw - lw != 0 else 1e10
        scaley = 100 * dh / (dh - lh) if dh - lh != 0 else 1e10
        return Sides(scalex, scalex, scaley, scaley)


class DrawingAreaWidget(Gtk.Box):
    """A widget which draws a page. It has tools for editing a rectangle (crop/hide/offset)."""

    def __init__(self, page, pdfqueue, spinbutton_widget=None, draw_on_page_func=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        page = page.duplicate()
        page.thumbnail = page.thumbnail if page.crop == Sides() else None
        page.resample = -1
        self.damodel = Gtk.ListStore(GObject.TYPE_PYOBJECT)
        self.damodel.append([page])
        self.pdfqueue = pdfqueue
        self.spinbutton_widget = spinbutton_widget
        self.padding = 25  # Around thumbnail
        self.click_pos = 0, 0
        self.click_val = [0] * 4
        self.cursor_name = 'default'
        self.rendering_thread = None
        self.render_id = None
        self.surface = None
        self.adjust_rect = [0] * 4
        self.allow_side_resize = True
        self.handle_move_limits = True
        self.draw_on_page = draw_on_page_func
        self.da = Gtk.DrawingArea()
        self.da.set_sensitive(False)
        self.da.set_draw_func(self.on_draw)
        click_gesture = Gtk.GestureClick(button=0)
        click_gesture.connect('pressed', self.button_press_event)
        click_gesture.connect('released', self.button_release_event)
        self.da.add_controller(click_gesture)
        motion_controller = Gtk.EventControllerMotion()
        motion_controller.connect('motion', self.motion_notify_event)
        self.da.add_controller(motion_controller)
        self.da.connect('resize', self.size_allocate)

        self.sw = Gtk.ScrolledWindow()
        self.sw.set_size_request(self.padding + 100, self.padding + 100)
        self.sw.set_child(self.da)
        self.sw_pointer = 0, 0
        # Drawing area size requested by zoom_at_pointer() but not allocated yet
        self.da_size_pending = None
        scroll_controller = Gtk.EventControllerScroll.new(
            Gtk.EventControllerScrollFlags.BOTH_AXES)
        scroll_controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        scroll_controller.connect('scroll', self.sw_scroll_event)
        self.sw.add_controller(scroll_controller)
        sw_motion_controller = Gtk.EventControllerMotion()
        sw_motion_controller.connect('motion', self.sw_motion_event)
        sw_motion_controller.connect('leave', self.sw_leave_notify_event)
        self.sw.add_controller(sw_motion_controller)
        box_pack_start(self, self.sw, True, True, 0)

        if self.spinbutton_widget is not None:
            self.spinbutton_widget.set_spinb_changed_callback(self.draw_page)
            box_pack_start(self, self.spinbutton_widget, False, False, 0)
            cb = Gtk.CheckButton(label=_("Show values"), halign=Gtk.Align.CENTER,
                                 **margins(12))
            cb.connect('toggled', self.cb_show_val_toggled)
            cb.connect('realize', self.cb_realize)
            box_pack_start(self, cb, False, False, 0)

    def cb_realize(self, _cb):
        self.spinbutton_widget.hide()

    def cb_show_val_toggled(self, cb):
        self.spinbutton_widget.set_visible(cb.get_active())

    def sw_motion_event(self, _controller, x, y):
        """Store the pointer location in the scrolled window"""
        self.sw_pointer = x, y

    def store_pointer_location(self, sw, event):
        """Store pointer location relative to thumbnail and scrolled window."""
        ha = sw.get_hadjustment()
        thmb_x = event.x - self.padding + ha.get_value()
        self.x_po_rel_thmb = thmb_x / (ha.get_upper() - self.padding * 2)
        self.x_po_rel_sw = event.x / ha.get_page_size()

    def sw_scroll_event(self, controller, _dx, dy):
        event = ControllerEvent(controller, *self.sw_pointer)
        if not event.state & Gdk.ModifierType.CONTROL_MASK:
            return Gdk.EVENT_PROPAGATE
        if dy == 0:
            return Gdk.EVENT_PROPAGATE
        self.zoom_at_pointer(1 - dy * 0.3, *self.sw_pointer)
        return Gdk.EVENT_STOP

    def page_rect(self, aw, ah, zoom=None):
        """Page rectangle (x, y, w, h) in a drawing area of size aw x ah, as drawn by draw_page."""
        size = self.damodel[0][0].size_in_points()
        if zoom is None:
            zoom = self.zoom_for_size(aw, ah)
        dw, dh = size.int_scaled(zoom)
        return int(.5 + (aw - dw) / 2), int(.5 + (ah - dh) / 2), dw, dh

    def zoom_for_size(self, aw, ah):
        size = self.damodel[0][0].size_in_points()
        return min((aw - self.padding * 2) / size.width, (ah - self.padding * 2) / size.height)

    def zoom_at_pointer(self, factor, px, py):
        """Zoom by factor and keep the page point below the pointer (px, py) in place.

        The new scroll range and position are set before the drawing area is reallocated.
        Setting them afterwards (in the resize handler) is too late: the viewport has
        already placed the drawing area with the old position, so the page jumps, and
        the old value is clamped to the new range, so zooming out drifts.
        
        Several scroll events can arrive before the drawing area is reallocated (more
        likely at high zoom, where a frame takes longer). The adjustments then already
        have the new values, so the geometry must be computed from the pending size too,
        not from the allocation, else the zoom steps are lost and the focus drifts.
        """
        ha = self.sw.get_hadjustment()
        va = self.sw.get_vadjustment()
        if self.da_size_pending is not None:
            aw, ah = self.da_size_pending
        else:
            aw = self.da.get_width()
            ah = self.da.get_height()
        if aw < 2 or ah < 2:
            return
        zoom = self.zoom_for_size(aw, ah)
        dx, dy, dw, dh = self.page_rect(aw, ah, zoom)
        if dw <= 0:
            return
        # Limit zoom at about 304Mb. Pages may have different sizes but share the zoom.
        z0 = self.damodel[0][0].zoom
        w = max(p.width_in_pixel() for [p] in self.damodel) * zoom / z0
        h = max(p.height_in_pixel() for [p] in self.damodel) * zoom / z0
        factor = min(factor, (80000000 / (w * h)) ** .5)
        view_w = ha.get_page_size()
        view_h = va.get_page_size()
        if round(dw * factor) <= self.page_rect(view_w, view_h)[2]:
            # Not larger than the page fitted to the view: fit the page again, also when
            # the view gets smaller later (e.g. "Show values")
            self.da.set_size_request(-1, -1)
            self.da_size_pending = view_w, view_h
            return
        # Pointer position relative to the page (0..1 inside the page)
        rel_x = (px + ha.get_value() - dx) / dw
        rel_y = (py + va.get_value() - dy) / dh

        # Requested drawing area size. The viewport makes it at least as big as itself.
        req_w = round(dw * factor) + self.padding * 2
        req_h = round(dh * factor) + self.padding * 2
        new_aw = max(req_w, view_w)
        new_ah = max(req_h, view_h)
        ndx, ndy, ndw, ndh = self.page_rect(new_aw, new_ah)

        for adj, upper, view, value in (
            (ha, new_aw, view_w, ndx + rel_x * ndw - px),
            (va, new_ah, view_h, ndy + rel_y * ndh - py),
        ):
            value = min(max(round(value), 0), upper - view)
            adj.configure(value, 0, upper, view * 0.1, view * 0.9, view)
        self.da.set_size_request(req_w, req_h)
        self.da_size_pending = new_aw, new_ah

    def size_allocate(self, _da, width, height):
        self.da_size_pending = None
        self.set_zoom(width, height)
        self.init_surface()
        # Draw the current thumbnail scaled to the new size, else the new surface stays
        # blank while zooming (silent_render() waits until the zoom stops)
        self.draw_page()
        self.silent_render()

    def set_zoom(self, width, height):
        zoom = self.zoom_for_size(width, height)
        for [page] in self.damodel:
            page.zoom = zoom

    def silent_render(self):
        if self.render_id:
            GObject.source_remove(self.render_id)
        self.render_id = GObject.timeout_add(149, self.render)

    def quit_rendering(self):
        if self.rendering_thread is None:
            return False
        self.rendering_thread.quit = True
        self.rendering_thread.join(timeout=0.01)
        return self.rendering_thread.is_alive()

    def render(self):
        self.render_id = None
        alive = self.quit_rendering()
        if alive:
            self.silent_render()
            return
        self.rendering_thread = PDFRenderer(self.damodel, self.pdfqueue, [0, 1] , 1)
        self.rendering_thread.connect('update_thumbnail', self.update_thumbnail)
        self.rendering_thread.start()

    def update_thumbnail(self, _obj, ref, thumbnail, _zoom, _scale, _is_preview):
        if thumbnail is None:
            return
        path = ref.get_path()
        page = self.damodel[path][0]
        page.thumbnail = thumbnail
        self.draw_page()

    def button_press_event(self, gesture, n_press, x, y):
        event = ControllerEvent(gesture, x, y, n_press)
        self.click_pos = event.x, event.y
        if event.button == 2:
            self.set_cursor('move')
        elif event.button == 1 and self.spinbutton_widget is not None:
            self.click_val = self.spinbutton_widget.get_val()

    def button_release_event(self, gesture, n_press, x, y):
        event = ControllerEvent(gesture, x, y, n_press)
        sc = self.get_suggested_cursor(event)
        self.set_cursor(sc)

    def get_suggested_cursor(self, event):
        """Get appropriate cursor when moving mouse over adjust rect (crop/hide/offset)."""
        margin = 5
        r = self.adjust_rect
        w = r[0] - margin < event.x < r[0] + margin
        e = r[0] + r[2] - margin < event.x < r[0] + r[2] + margin
        n = r[1] - margin < event.y < r[1] + margin
        s = r[1] + r[3] - margin < event.y < r[1] + r[3] + margin
        x_area = r[0] + margin < event.x < r[0] + r[2] - margin
        y_area = r[1] + margin < event.y < r[1] + r[3] - margin

        if n and w:
            cursor_name = 'nw-resize'
        elif s and w:
            cursor_name = 'sw-resize'
        elif s and e:
            cursor_name = 'se-resize'
        elif n and e:
            cursor_name = 'ne-resize'
        elif w and y_area and self.allow_side_resize:
            cursor_name = 'w-resize'
        elif e and y_area and self.allow_side_resize:
            cursor_name = 'e-resize'
        elif n and x_area and self.allow_side_resize:
            cursor_name = 'n-resize'
        elif s and x_area and self.allow_side_resize:
            cursor_name = 's-resize'
        elif x_area and y_area:
            cursor_name = 'move'
        else:
            cursor_name = 'default'
        return cursor_name

    def set_cursor(self, cursor_name):
        if cursor_name != self.cursor_name:
            self.cursor_name = cursor_name
            self.set_cursor_from_name(cursor_name)

    def motion_notify_event(self, controller, x, y):
        event = ControllerEvent(controller, x, y)
        if event.state & Gdk.ModifierType.BUTTON2_MASK:
            self.pan_view(event)
            self.set_cursor('move')
        elif event.state & Gdk.ModifierType.BUTTON1_MASK:
            self.adjust_val(event)
        else:
            sc = self.get_suggested_cursor(event)
            self.set_cursor(sc)

    def pan_view(self, event):
        ha = self.sw.get_hadjustment()
        va = self.sw.get_vadjustment()
        ha.set_value(ha.get_value() + self.click_pos[0] - event.x)
        va.set_value(va.get_value() + self.click_pos[1] - event.y)

    def adjust_val(self, event):
        if self.spinbutton_widget is None:
            return
        self.quit_rendering()
        left, right, top, bottom = self.spinbutton_widget.get_val()
        page = self.damodel[0][0]
        if self.cursor_name in ['w-resize', 'nw-resize', 'sw-resize', 'move']:
            left = self.click_val[0] + ((event.x - self.click_pos[0]) / page.width_in_pixel())
        if self.cursor_name in ['e-resize', 'ne-resize', 'se-resize', 'move']:
            right = self.click_val[1] - ((event.x - self.click_pos[0]) / page.width_in_pixel())
        if self.cursor_name in ['n-resize', 'nw-resize', 'ne-resize', 'move']:
            top = self.click_val[2] + ((event.y - self.click_pos[1]) / page.height_in_pixel())
        if self.cursor_name in ['s-resize', 'sw-resize', 'se-resize', 'move']:
            bottom = self.click_val[3] - ((event.y - self.click_pos[1]) / page.height_in_pixel())
        v = Sides(left, right, top, bottom)
        if self.cursor_name in ['move'] and self.handle_move_limits:
            v += Sides(*(min(0, v[i]) for i in [1, 0, 3, 2]))
        if self.cursor_name != 'move':
            v = Sides(*(max(0, v[i]) for i in [0, 1, 2, 3]))
        self.spinbutton_widget.set_spinb_changed_callback(None)
        self.spinbutton_widget.set_val(v, self.cursor_name)
        self.spinbutton_widget.set_spinb_changed_callback(self.draw_page)
        self.silent_render()
        self.draw_page()

    def sw_leave_notify_event(self, controller):
        event = ControllerEvent(controller)
        if event.state & Gdk.ModifierType.BUTTON1_MASK:
            return
        self.set_cursor('default')

    def init_surface(self):
        aw = self.da.get_allocated_width()
        ah = self.da.get_allocated_height()
        self.surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, aw, ah)

    def on_draw(self, da, cr, _width, _height):
        if self.surface is not None:
            cr.set_source_surface(self.surface, 0, 0)
            cr.paint()
        if self.adjust_rect != [0] * 4:
            da.set_sensitive(True)  # Let CI GUI test know rectangle is drawn

    def draw_page(self, _widget=None, _rect=None):
        """Draw the 'destination' thumbnail page."""
        if len(self.damodel) == 0 or self.surface is None:
            return
        dpage = self.damodel[0][0]
        if dpage.thumbnail is None:
            return
        cr = cairo.Context(self.surface)
        aw = self.da.get_allocated_width()
        ah = self.da.get_allocated_height()
        if aw < 2 or ah < 2:
            return

        # Destination page rectangle
        dw = dpage.width_in_pixel()
        dh = dpage.height_in_pixel()
        dx = int(.5 + (aw - dw) / 2)
        dy = int(.5 + (ah - dh) / 2)

        # Page border
        cr.set_source_rgb(0, 0, 0)
        cr.rectangle(dx - 2, dy - 2, dw + 4, dh + 4)
        cr.fill_preserve()
        cr.clip()

        # Fill white paper
        cr.set_source_rgb(1, 1, 1)
        cr.rectangle(dx, dy, dw, dh)
        cr.fill()

        # Add the thumbnail
        (dw0, dh0) = (dh, dw) if dpage.angle in [90, 270] else (dw, dh)
        cr.translate(dx, dy)
        if dpage.angle > 0:
            cr.translate(dw / 2, dh / 2)
            cr.rotate(dpage.angle * pi / 180)
            cr.translate(-dw0 / 2, -dh0 / 2)
        tw, th = dpage.thumbnail.get_width(), dpage.thumbnail.get_height()
        tw, th = (th, tw) if dpage.angle in [90, 270] else (tw, th)
        cr.scale(dw / tw, dh / th)
        cr.set_source_surface(dpage.thumbnail)
        cr.get_source().set_filter(cairo.FILTER_FAST)
        cr.paint()

        cr.identity_matrix()
        cr.set_line_width(1)

        if dpage.hide != Sides():
            # Draw the hide rectangle. For the Hide dialog this will be the crop rectangle
            dwfull = dpage.scale * dpage.size.width * dpage.zoom
            dhfull = dpage.scale * dpage.size.height * dpage.zoom
            rx = round(dx + (dpage.hide.left - dpage.crop.left) * dwfull) - .5
            ry = round(dy + (dpage.hide.top - dpage.crop.top) * dhfull) - .5
            rw = round(dwfull * (1 - dpage.hide.left - dpage.hide.right)) + 1
            rh = round(dhfull * (1 - dpage.hide.top - dpage.hide.bottom)) + 1
            hide_rect = [rx, ry, rw, rh]

            cr.set_source_rgba(1, 1, 1, .7)
            cr.rectangle(*hide_rect)
            cr.stroke()
            cr.set_source_rgba(0, 0, 0, .3)
            cr.set_dash([8, 8])
            cr.rectangle(*hide_rect)
            cr.stroke()

            # Darken the area outside of rectangle
            cr.set_source_rgba(0, 0, 0, .3)
            cr.rectangle(dx, dy, dw, dh)
            cr.rectangle(*hide_rect)
            cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
            cr.fill()

        if callable(self.draw_on_page):
            self.adjust_rect = self.draw_on_page(cr, dx, dy, dw, dh, self.damodel)
            # Draw the adjust rectangle
            cr.identity_matrix()
            cr.set_source_rgb(1, 1, 1)
            cr.set_dash([])
            cr.rectangle(*self.adjust_rect)
            cr.stroke()
            cr.set_source_rgb(0, 0, 0)
            cr.set_dash([4.0, 4.0])
            cr.rectangle(*self.adjust_rect)
            cr.stroke()

        # Invalidate region
        self.da.queue_draw()


class CropHideDialog():
    def __init__(self, window, selection, model, pdfqueue, is_unsaved, mode, update_val_func):
        title = _("Crop Margins") if mode == 'CROP' else _("Hide Margins")
        init_values = [getattr(model[row][0], mode.lower()) for row in selection]
        self.updated_values = init_values
        self.spinbutton_widget = _CropHideWidget(list(init_values[-1]), margin=8)
        page = model[selection[-1]][0]
        dawidget = DrawingAreaWidget(page, pdfqueue, self.spinbutton_widget, self.draw_on_page)
        page = dawidget.damodel[0][0]
        page.hide = page.crop if mode == 'HIDE' else page.hide
        page.crop = Sides()

        prepend_butt = (_("_Revert"), Gtk.ResponseType.REJECT, _("_Apply"), Gtk.ResponseType.APPLY)
        d = BaseDialog(title, window, prepend_butt)
        d.connect('response', self.on_response, selection, init_values, is_unsaved, update_val_func)
        box_pack_start(d.get_content_area(), dawidget, True, True, 0)
        d.set_size_request(350, 560)
        d.present()

    def draw_on_page(self, cr, dx, dy, dw, dh, _damodel):
        """Draw on the thumbnail page."""
        v = self.spinbutton_widget.get_val()
        rx = round(dx + v.left * dw) - .5
        ry = round(dy + v.top * dh) - .5
        rw = round(dw * (1 - v.left - v.right)) + 1
        rh = round(dh * (1 - v.top - v.bottom)) + 1

        # Darken area outside of crop or hide rectangle
        cr.set_source_rgba(0, 0, 0, .3)
        cr.set_dash([])
        cr.rectangle(dx, dy, dw, dh)
        cr.rectangle(rx, ry, rw, rh)
        cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        cr.fill()

        return [rx, ry, rw, rh]

    def on_response(self, dialog, response, selection, init_values, is_unsaved, update_val_func):
        if response == Gtk.ResponseType.REJECT:
            self.spinbutton_widget.set_val(init_values[-1])
            self.updated_values = init_values
            update_val_func(self.updated_values, selection, is_unsaved)
            return
        if response in [Gtk.ResponseType.OK, Gtk.ResponseType.APPLY]:
            new_val = self.spinbutton_widget.get_val()
            if any([new_val != val for val in self.updated_values]):
                self.updated_values = [new_val] * len(selection)
                update_val_func(self.updated_values, selection, True)
        if response == Gtk.ResponseType.APPLY:
            return
        dialog.destroy()


class PastePageLayerDialog():
    def __init__(self, window, dpage, lpage_list, model, pdfqueue, mode, layer_pos):
        title = _("Overlay") if mode == 'OVERLAY' else _("Underlay")
        lpage = lpage_list[0].duplicate()
        lpage.layerpages = [lp.duplicate() for lp in lpage_list[1:]]
        lpage.zoom = dpage.zoom
        lpage.resample = -1
        lpage.thumbnail = None
        lpage.hide = Sides()
        self.spinbutton_widget = _OffsetWidget(layer_pos)
        dawidget = DrawingAreaWidget(dpage, pdfqueue, self.spinbutton_widget, self.draw_on_page)
        dawidget.allow_side_resize = False
        dawidget.handle_move_limits = False
        dawidget.damodel.append([lpage])
        self.spinbutton_widget.set_model(dawidget.damodel)

        self.dialog = BaseDialog(title, window)
        box_pack_start(self.dialog.get_content_area(), dawidget, True, True, 0)
        self.dialog.set_size_request(350, 500)

    def draw_on_page(self, cr, dx, dy, dw, dh, damodel):
        """Draw on the thumbnail page."""
        dpage, lpage = [page for [page] in damodel]
        if lpage.thumbnail is None:
            return [0] * 4

        # Layer page rectangle
        offset = self.spinbutton_widget.get_val()
        lx = round(dx + dw * offset.left)
        ly = round(dy + dh * offset.top)
        lw = round(lpage.zoom * lpage.width_in_points())
        lh = round(lpage.zoom * lpage.height_in_points())

        # Add the overlay/underlay
        (pw0, ph0) = (lh, lw) if lpage.angle in [90, 270] else (lw, lh)
        cr.translate(lx, ly)
        if lpage.angle > 0:
            cr.translate(lw / 2, lh / 2)
            cr.rotate(lpage.angle * pi / 180)
            cr.translate(-pw0 / 2, -ph0 / 2)
        ltw, lth = lpage.thumbnail.get_width(), lpage.thumbnail.get_height()
        ltw, lth = (lth, ltw) if lpage.angle in [90, 270] else (ltw, lth)
        cr.scale(lw / ltw, lh / lth)
        cr.set_source_surface(lpage.thumbnail)
        cr.get_source().set_filter(cairo.FILTER_FAST)
        cr.paint()

        return [lx - .5, ly - .5, lw + 1, lh + 1]

    def get_offset_and_rescale(self):
        """Get layer page x and y offset from top-left edge of the destination page.

        The offset is the fraction of space positioned at left and top of the pasted layer,
        where space is the difference in width and height between the layer and the page.
        """
        result = dialog_run(self.dialog)
        r = None
        if result == Gtk.ResponseType.OK:
            offset = self.spinbutton_widget.get_diff_offset()
            rescale = self.spinbutton_widget.get_rescale()
            r = offset, rescale
        self.dialog.destroy()
        return r

class RangeSelectDialog(BaseDialog):
    """ A dialog box to select a range of pages. """

    def __init__(self, window):
        super().__init__(title=_("Range Select"), parent=window)
        margin = 12
        range_frame = Gtk.Frame()
        self.set_resizable(False)
        grid = Gtk.Grid()
        grid.set_column_spacing(margin)
        grid.set_row_spacing(margin)
        grid.set_properties(**margins(margin))
        range_frame.set_child(grid)
        label = Gtk.Label(label=_("Select range of pages: "), xalign=0.0, yalign=0.5)
        grid.attach(label, 0, 0, 1, 1)
        self.range_entry_widget = Gtk.Entry()
        grid.attach(self.range_entry_widget, 1, 0, 1, 1)
        label = Gtk.Label(
            label=_(
                    'Use a comma to separate page numbers, '
                    'a dash to select a range of pages. \n'
                    'e.g. : "1,3,5-7,9"'
                )
        )
        label.set_properties(**margins(margin))
        label.set_wrap(True)
        label.set_max_width_chars(38)
        grid.attach(label, 0, 1, 2, 1)
        box_pack_start(self.get_content_area(), range_frame, False, False, 0)
        # Connect "changed" signal to function for checking user input
        self.range_entry_widget.connect('changed', self.on_changed)
        self.range_entry_widget.set_activates_default(True)

    def run_get(self):
        """ Open the dialog and return the selected range"""
        result = dialog_run(self)
        selected_range = None
        if result == Gtk.ResponseType.OK:
            selected_range = self.range_entry_widget.get_text()
        self.destroy()
        return selected_range

    @staticmethod
    def filter_range(text):
        """Keep only the valid characters '0123456789,- ' and remove repeated separators"""
        text = text.replace('--', '-').replace(',,', ',').replace('  ', ' ')
        return ''.join([char for char in text if char in '0123456789,- '])

    def on_changed(self, *args):
        # GTK 4 moves the cursor after the "changed" signal, so changing the text here would
        # put the next typed characters at the wrong position. Filter it once GTK is done.
        GLib.idle_add(self.filter_entry_text)

    def filter_entry_text(self):
        entry = self.range_entry_widget
        text = entry.get_text()
        new_text = self.filter_range(text)
        if new_text != text:  # GTK 4 emits "changed" even if the text is the same
            position = len(self.filter_range(text[:entry.get_position()]))
            entry.set_text(new_text)
            entry.set_position(position)
        return GLib.SOURCE_REMOVE
