"""Custom theme-aware wxPython widgets, checklist, themed dialogs, highlights, and bulletproof tooltips."""

from typing import Callable, Dict, List, Optional, Tuple

import wx

from fcss.constants import THEMES


def _blend_hex(c1: str, c2: str, ratio: float) -> wx.Colour:
    """Linearly blend two hex colors (ratio=0 -> c1, ratio=1 -> c2)."""
    a = wx.Colour(c1)
    b = wx.Colour(c2)
    r = int(round(a.Red() * (1 - ratio) + b.Red() * ratio))
    g = int(round(a.Green() * (1 - ratio) + b.Green() * ratio))
    bl = int(round(a.Blue() * (1 - ratio) + b.Blue() * ratio))
    return wx.Colour(r, g, bl)


class ListHeaderBar(wx.Panel):
    """Theme-safe, clickable, width-synced replacement for Win32 SysHeader32."""

    def __init__(
        self,
        parent: wx.Window,
        columns: List[Tuple[str, int]],
        theme: Dict[str, str],
        on_column_click: Optional[Callable[[int], None]] = None,
    ):
        super().__init__(parent, style=wx.FULL_REPAINT_ON_RESIZE)
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self._columns = list(columns)
        self._t = theme
        self._on_column_click = on_column_click
        self._sort_col: Optional[int] = None
        self._sort_asc: bool = True
        self._hover_col: Optional[int] = None
        self.SetMinSize((-1, 26))
        if on_column_click is not None:
            self.SetCursor(wx.Cursor(wx.CURSOR_HAND))
        self.Bind(wx.EVT_PAINT, self._on_paint)
        self.Bind(wx.EVT_LEFT_UP, self._on_left_up)
        self.Bind(wx.EVT_MOTION, self._on_motion)
        self.Bind(wx.EVT_LEAVE_WINDOW, self._on_leave)

    def set_theme(self, theme: Dict[str, str]) -> None:
        self._t = theme
        self.Refresh()

    def set_column_widths(self, widths: List[int]) -> None:
        updated = []
        for idx, (label, old_w) in enumerate(self._columns):
            updated.append((label, widths[idx] if idx < len(widths) else old_w))
        if updated != self._columns:
            self._columns = updated
            self.Refresh()

    def set_sort_indicator(self, col: Optional[int], ascending: bool) -> None:
        self._sort_col = col
        self._sort_asc = ascending
        self.Refresh()

    def _hit_test(self, x_pos: int) -> Optional[int]:
        w, _ = self.GetClientSize()
        x = 0
        for idx, (_, col_w) in enumerate(self._columns):
            draw_w = max(0, w - x) if idx == len(self._columns) - 1 else col_w
            if x <= x_pos < x + draw_w:
                return idx
            x += draw_w
        return None

    def _on_motion(self, evt: wx.MouseEvent) -> None:
        if self._on_column_click is None:
            evt.Skip()
            return
        col = self._hit_test(evt.GetX())
        if col != self._hover_col:
            self._hover_col = col
            self.Refresh()
        evt.Skip()

    def _on_leave(self, evt: wx.MouseEvent) -> None:
        if self._hover_col is not None:
            self._hover_col = None
            self.Refresh()
        evt.Skip()

    def _on_left_up(self, evt: wx.MouseEvent) -> None:
        if self._on_column_click is None:
            evt.Skip()
            return
        col = self._hit_test(evt.GetX())
        if col is not None:
            self._on_column_click(col)
        evt.Skip()

    def _on_paint(self, _evt: wx.PaintEvent) -> None:
        dc = wx.AutoBufferedPaintDC(self)
        w, h = self.GetClientSize()
        if w <= 0 or h <= 0:
            return

        bg = wx.Colour(self._t["header_bg"])
        hover_bg = wx.Colour(self._t["btn_hover"])
        fg = wx.Colour(self._t["header_text"])
        accent = wx.Colour(self._t["auth"])
        border = wx.Colour(self._t["border"])

        dc.SetBrush(wx.Brush(bg))
        dc.SetPen(wx.TRANSPARENT_PEN)
        dc.DrawRectangle(0, 0, w, h)

        dc.SetBackgroundMode(wx.TRANSPARENT)
        dc.SetFont(self.GetFont())

        x = 0
        for idx, (label, col_w) in enumerate(self._columns):
            draw_w = max(0, w - x) if idx == len(self._columns) - 1 else col_w
            if self._hover_col == idx and self._on_column_click is not None:
                dc.SetBrush(wx.Brush(hover_bg))
                dc.SetPen(wx.TRANSPARENT_PEN)
                dc.DrawRectangle(x, 0, draw_w, h - 1)

            display_label = label
            if self._sort_col == idx:
                display_label = f"{label} {'▲' if self._sort_asc else '▼'}"
                dc.SetTextForeground(accent)
            else:
                dc.SetTextForeground(fg)

            _, th = dc.GetTextExtent(display_label)
            dc.DrawText(display_label, x + 8, (h - th) // 2)
            if idx < len(self._columns) - 1:
                dc.SetPen(wx.Pen(border, 1))
                dc.DrawLine(x + draw_w, 4, x + draw_w, h - 4)
            x += draw_w

        dc.SetPen(wx.Pen(border, 1))
        dc.DrawLine(0, h - 1, w, h - 1)


class ThemedCard(wx.Panel):
    """Drop-in replacement for wx.StaticBox with a subtle rounded gray border."""

    def __init__(self, parent: wx.Window, title: str, theme: Dict[str, str]):
        super().__init__(parent, style=wx.FULL_REPAINT_ON_RESIZE)
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self._title = title
        self._t = theme
        self.SetBackgroundColour(wx.Colour(theme["card_bg"]))

        self.content = wx.Panel(self)
        self.content.SetBackgroundColour(wx.Colour(theme["card_bg"]))
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.AddSpacer(22)
        outer.Add(self.content, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.SetSizer(outer)

        self.Bind(wx.EVT_PAINT, self._on_paint)

    def set_theme(self, theme: Dict[str, str]) -> None:
        self._t = theme
        bg = wx.Colour(theme["card_bg"])
        self.SetBackgroundColour(bg)
        self.content.SetBackgroundColour(bg)
        self.Refresh()

    def _on_paint(self, _evt: wx.PaintEvent) -> None:
        dc = wx.AutoBufferedPaintDC(self)
        w, h = self.GetClientSize()
        if w <= 2 or h <= 10:
            return

        parent_bg = self.GetParent().GetBackgroundColour()
        card_bg = wx.Colour(self._t["card_bg"])
        border_col = wx.Colour(self._t["border"])
        title_col = wx.Colour(self._t["muted"])

        dc.SetBrush(wx.Brush(parent_bg))
        dc.SetPen(wx.TRANSPARENT_PEN)
        dc.DrawRectangle(0, 0, w, h)

        top_y = 9
        gc = wx.GraphicsContext.Create(dc)
        if gc:
            gc.SetBrush(wx.Brush(card_bg))
            gc.SetPen(wx.Pen(border_col, 1))
            gc.DrawRoundedRectangle(0.5, top_y + 0.5, w - 1, h - top_y - 1, 6)
            del gc

        dc.SetFont(self.GetFont())
        tw, th = dc.GetTextExtent(self._title)
        tx = 12
        dc.SetBrush(wx.Brush(card_bg))
        dc.SetPen(wx.TRANSPARENT_PEN)
        dc.DrawRectangle(tx - 4, top_y - 2, tw + 8, 5)
        dc.SetTextForeground(title_col)
        dc.DrawText(self._title, tx, top_y - th // 2)


class FlatButton(wx.Panel):
    """Rounded flat button supporting variants: 'default', 'accent', 'danger', 'danger_solid', plus subtle highlight."""

    def __init__(
        self,
        parent: wx.Window,
        label: str,
        theme: Dict[str, str],
        variant: str = "default",
        pad_x: int = 12,
        pad_y: int = 5,
    ):
        super().__init__(parent, style=wx.FULL_REPAINT_ON_RESIZE | wx.TAB_TRAVERSAL)
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self._label = label
        self._t = theme
        self._variant = variant
        self._pad_x = pad_x
        self._pad_y = pad_y
        self._hover = False
        self._pressed = False
        self._highlighted = False
        self.SetCursor(wx.Cursor(wx.CURSOR_HAND))

        self.Bind(wx.EVT_PAINT, self._on_paint)
        self.Bind(wx.EVT_ENTER_WINDOW, self._on_enter)
        self.Bind(wx.EVT_LEAVE_WINDOW, self._on_leave)
        self.Bind(wx.EVT_LEFT_DOWN, self._on_down)
        self.Bind(wx.EVT_LEFT_DCLICK, self._on_down)
        self.Bind(wx.EVT_LEFT_UP, self._on_up)
        self.Bind(wx.EVT_MOUSE_CAPTURE_LOST, self._on_capture_lost)
        self.Bind(wx.EVT_KEY_DOWN, self._on_key)

    def GetLabel(self) -> str:
        return self._label

    def SetLabel(self, label: str) -> None:
        if label != self._label:
            self._label = label
            self.InvalidateBestSize()
            self.Refresh()

    def set_highlight(self, highlighted: bool) -> None:
        """Apply or clear a subtle accent highlight suggesting the recommended next action."""
        val = bool(highlighted)
        if val != self._highlighted:
            self._highlighted = val
            self.Refresh()

    def Enable(self, enable: bool = True) -> bool:
        res = super().Enable(enable)
        self.SetCursor(wx.Cursor(wx.CURSOR_HAND if enable else wx.CURSOR_ARROW))
        if not enable:
            self._hover = False
            self._pressed = False
        self.Refresh()
        return res

    def set_theme(self, theme: Dict[str, str]) -> None:
        self._t = theme
        self.Refresh()

    def DoGetBestSize(self) -> wx.Size:
        dc = wx.ClientDC(self)
        dc.SetFont(self.GetFont())
        tw, th = dc.GetTextExtent(self._label)
        return wx.Size(tw + self._pad_x * 2, max(28, th + self._pad_y * 2))

    def _fire(self) -> None:
        evt = wx.CommandEvent(wx.wxEVT_BUTTON, self.GetId())
        evt.SetEventObject(self)
        wx.PostEvent(self, evt)

    def _on_enter(self, evt: wx.MouseEvent) -> None:
        if self.IsEnabled():
            self._hover = True
            self.Refresh()
        evt.Skip()

    def _on_leave(self, evt: wx.MouseEvent) -> None:
        self._hover = False
        self._pressed = False
        self.Refresh()
        evt.Skip()

    def _on_down(self, evt: wx.MouseEvent) -> None:
        if self.IsEnabled():
            self._pressed = True
            self.CaptureMouse()
            self.Refresh()
        evt.Skip()

    def _on_up(self, evt: wx.MouseEvent) -> None:
        was_pressed = self._pressed
        self._pressed = False
        if self.HasCapture():
            self.ReleaseMouse()
        self.Refresh()
        if was_pressed and self.IsEnabled() and self.GetClientRect().Contains(evt.GetPosition()):
            self._fire()

    def _on_capture_lost(self, _evt: wx.MouseCaptureLostEvent) -> None:
        self._pressed = False
        self.Refresh()

    def _on_key(self, evt: wx.KeyEvent) -> None:
        if self.IsEnabled() and evt.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_SPACE):
            self._fire()
        else:
            evt.Skip()

    def _on_paint(self, _evt: wx.PaintEvent) -> None:
        dc = wx.AutoBufferedPaintDC(self)
        w, h = self.GetClientSize()
        if w <= 2 or h <= 2:
            return

        parent_bg = self.GetParent().GetBackgroundColour()
        dc.SetBrush(wx.Brush(parent_bg))
        dc.SetPen(wx.TRANSPARENT_PEN)
        dc.DrawRectangle(0, 0, w, h)

        t = self._t
        is_light = t.get("bg", "").upper().startswith("#F")
        pen_width = 1
        if not self.IsEnabled():
            bg = wx.Colour(t["disabled_bg"])
            fg = wx.Colour(t["disabled_text"])
            border: Optional[wx.Colour] = wx.Colour(t["border"])
        elif self._variant == "danger_solid":
            bg = wx.Colour("#B91C1C" if self._pressed else ("#DC2626" if self._hover else "#EF4444"))
            fg = wx.Colour("#FFFFFF")
            border = None
        elif self._variant == "accent":
            bg_hex = t["accent_press"] if self._pressed else (t["accent_hover"] if self._hover else t["accent"])
            bg = wx.Colour(bg_hex)
            fg = wx.Colour(t["accent_text"])
            if self._highlighted:
                border = wx.Colour("#000000") if is_light else _blend_hex(t["accent"], "#FFFFFF", 0.35)
                pen_width = 2
            else:
                border = None
        else:
            bg_hex = t["btn_press"] if self._pressed else (t["btn_hover"] if self._hover else t["btn_bg"])
            if self._highlighted and not self._pressed:
                if is_light:
                    bg = _blend_hex(bg_hex, "#000000", 0.12 if self._hover else 0.06)
                    border = wx.Colour("#000000")
                else:
                    bg = _blend_hex(bg_hex, t["accent"], 0.22 if self._hover else 0.14)
                    border = wx.Colour(t["accent"])
                pen_width = 2
            else:
                bg = wx.Colour(bg_hex)
                border = wx.Colour(t["btn_border"])
            fg = wx.Colour(t["err"] if self._variant == "danger" else t["fg"])

        gc = wx.GraphicsContext.Create(dc)
        if gc:
            gc.SetBrush(wx.Brush(bg))
            gc.SetPen(wx.Pen(border, pen_width) if border else wx.TRANSPARENT_PEN)
            offset = pen_width / 2.0 if border else 0
            inset = pen_width if border else 0
            gc.DrawRoundedRectangle(offset, offset, w - inset, h - inset, 5)
            del gc

        dc.SetFont(self.GetFont())
        tw, th = dc.GetTextExtent(self._label)
        dc.SetTextForeground(fg)
        dc.DrawText(self._label, (w - tw) // 2, (h - th) // 2)


class ThemedCheckBox(wx.Panel):
    """Checkbox paired with a clickable StaticText so labels stay legible in dark mode on Windows."""

    def __init__(self, parent: wx.Window, label: str = ""):
        super().__init__(parent)
        sizer = wx.BoxSizer(wx.HORIZONTAL)
        self._cb = wx.CheckBox(self, label="")
        self._lbl = wx.StaticText(self, label=label)
        sizer.Add(self._cb, 0, wx.ALIGN_CENTER_VERTICAL)
        sizer.Add(self._lbl, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 4)
        self.SetSizer(sizer)
        self._cb.Bind(wx.EVT_CHECKBOX, self._on_checkbox)
        self._lbl.Bind(wx.EVT_LEFT_UP, self._on_label_click)

    def SetToolTip(self, tip) -> None:
        super().SetToolTip(tip)
        if isinstance(tip, str):
            self._cb.SetToolTip(tip)
            self._lbl.SetToolTip(tip)
        elif tip is None:
            self._cb.SetToolTip(None)
            self._lbl.SetToolTip(None)

    def _emit(self) -> None:
        evt = wx.CommandEvent(wx.wxEVT_CHECKBOX, self.GetId())
        evt.SetInt(1 if self._cb.GetValue() else 0)
        evt.SetEventObject(self)
        wx.PostEvent(self, evt)

    def _on_checkbox(self, _event: wx.CommandEvent) -> None:
        self._emit()

    def _on_label_click(self, event: wx.MouseEvent) -> None:
        if self.IsEnabled():
            self._cb.SetValue(not self._cb.GetValue())
            self._emit()
        event.Skip()

    def GetValue(self) -> bool:
        return bool(self._cb.GetValue())

    def SetValue(self, value: bool) -> None:
        self._cb.SetValue(bool(value))

    def set_theme(self, theme: Dict[str, str], surface_hex: str) -> None:
        self.SetBackgroundColour(wx.Colour(surface_hex))
        bg = wx.Colour(surface_hex)
        fg = wx.Colour(theme["fg"])
        self._cb.SetBackgroundColour(bg)
        self._cb.SetForegroundColour(fg)
        self._lbl.SetBackgroundColour(bg)
        self._lbl.SetForegroundColour(fg)
        self._lbl.SetFont(self.GetFont())
        self._cb.Refresh()
        self._lbl.Refresh()
        self.Refresh()

    def Enable(self, enable: bool = True) -> bool:
        changed = super().Enable(enable)
        self._cb.Enable(enable)
        self._lbl.Enable(enable)
        return changed


class ThemedCheckList(wx.ScrolledWindow):
    """100% theme-safe scrollable checklist (avoids white rows in Win32 wx.CheckListBox)."""

    def __init__(
        self,
        parent: wx.Window,
        theme: Dict[str, str],
        on_change: Optional[Callable[[], None]] = None,
    ):
        super().__init__(parent, style=wx.VSCROLL | wx.BORDER_NONE)
        self._t = theme
        self._on_change = on_change
        self._items: List[ThemedCheckBox] = []
        self._empty_lbl = wx.StaticText(self, label="No settings files found yet.")
        self._sizer = wx.BoxSizer(wx.VERTICAL)
        self._sizer.Add(self._empty_lbl, 0, wx.ALL, 8)
        self.SetSizer(self._sizer)
        self.SetScrollRate(0, 12)
        self.SetBackgroundColour(wx.Colour(theme["surface"]))
        self._empty_lbl.SetForegroundColour(wx.Colour(theme["muted"]))
        self._empty_lbl.SetBackgroundColour(wx.Colour(theme["surface"]))

    def set_items(self, labels: List[str], checked_indices: Optional[set] = None) -> None:
        """Replace all checklist rows while keeping theme colors crisp."""
        checked = checked_indices or set()
        self.Freeze()
        try:
            for cb in self._items:
                cb.Destroy()
            self._items = []
            self._sizer.Clear(False)
            if not labels:
                self._empty_lbl.Show()
                self._sizer.Add(self._empty_lbl, 0, wx.ALL, 8)
            else:
                self._empty_lbl.Hide()
                for idx, lbl in enumerate(labels):
                    cb = ThemedCheckBox(self, label=lbl)
                    cb.SetValue(idx in checked)
                    cb.set_theme(self._t, self._t["surface"])
                    cb.Bind(wx.EVT_CHECKBOX, self._handle_toggle)
                    self._items.append(cb)
                    self._sizer.Add(cb, 0, wx.LEFT | wx.RIGHT | wx.TOP | wx.EXPAND, 6)
                self._sizer.AddSpacer(6)
            self.FitInside()
            self.Layout()
        finally:
            self.Thaw()
        self.Refresh()

    def _handle_toggle(self, _event: wx.CommandEvent) -> None:
        if self._on_change:
            self._on_change()

    def get_checked_indices(self) -> List[int]:
        return [idx for idx, cb in enumerate(self._items) if cb.GetValue()]

    def set_all_checked(self, value: bool) -> None:
        for cb in self._items:
            cb.SetValue(value)
        if self._on_change:
            self._on_change()

    def set_theme(self, theme: Dict[str, str]) -> None:
        self._t = theme
        bg = wx.Colour(theme["surface"])
        self.SetBackgroundColour(bg)
        self._empty_lbl.SetBackgroundColour(bg)
        self._empty_lbl.SetForegroundColour(wx.Colour(theme["muted"]))
        for cb in self._items:
            cb.set_theme(theme, theme["surface"])
        self.Refresh()

    def Enable(self, enable: bool = True) -> bool:
        res = super().Enable(enable)
        for cb in self._items:
            cb.Enable(enable)
        return res


class ThemedConfirmDialog(wx.Dialog):
    """Theme-matched confirmation dialog with optional solid red danger button."""

    def __init__(
        self,
        parent: wx.Window,
        title: str,
        message: str,
        mode: str,
        confirm_label: str = "Confirm",
        cancel_label: str = "Cancel",
        danger: bool = False,
    ):
        super().__init__(parent, title=title, style=wx.DEFAULT_DIALOG_STYLE)
        from fcss.theme import apply_theme

        t = THEMES[mode]
        root = wx.Panel(self)
        sizer = wx.BoxSizer(wx.VERTICAL)
        lbl = wx.StaticText(root, label=message)
        lbl.Wrap(420)
        sizer.Add(lbl, 0, wx.ALL, 16)

        btn_row = wx.BoxSizer(wx.HORIZONTAL)
        btn_row.AddStretchSpacer(1)
        cancel_btn = FlatButton(root, cancel_label, t, pad_x=14, pad_y=6)
        cancel_btn.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(wx.ID_NO))
        confirm_btn = FlatButton(
            root,
            confirm_label,
            t,
            variant="danger_solid" if danger else "accent",
            pad_x=14,
            pad_y=6,
        )
        confirm_btn.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(wx.ID_YES))
        btn_row.Add(cancel_btn, 0, wx.RIGHT, 8)
        btn_row.Add(confirm_btn, 0)
        sizer.Add(btn_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 14)

        root.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(root, 1, wx.EXPAND)
        self.SetSizerAndFit(outer)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char)
        apply_theme(self, mode)
        self.CentreOnParent()

    def _on_char(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            self.EndModal(wx.ID_NO)
            return
        event.Skip()


class UpdateAvailableDialog(wx.Dialog):
    """Minimal theme-matched dialog shown when a newer GitHub release is available."""

    ACTION_UPDATE = 1
    ACTION_SKIP = 2
    ACTION_OPEN_PAGE = 3

    def __init__(
        self,
        parent: wx.Window,
        current_version: str,
        latest_tag: str,
        has_asset: bool,
        mode: str,
    ):
        super().__init__(parent, title="Update Available", style=wx.DEFAULT_DIALOG_STYLE)
        from fcss.theme import apply_theme

        t = THEMES[mode]
        self.SetIcon(create_app_icon(32))
        root = wx.Panel(self)
        sizer = wx.BoxSizer(wx.VERTICAL)

        msg = (
            f"A newer version of FortniteSettingsCopier is available\n\n"
            f"Current version: {current_version}\n"
            f"Latest version: {latest_tag}"
        )
        lbl = wx.StaticText(root, label=msg)
        lbl.Wrap(400)
        sizer.Add(lbl, 0, wx.ALL, 16)

        btn_row = wx.BoxSizer(wx.HORIZONTAL)
        open_btn = FlatButton(root, "Open Release Page", t, pad_x=12, pad_y=6)
        open_btn.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(self.ACTION_OPEN_PAGE))
        skip_btn = FlatButton(root, "Skip", t, pad_x=14, pad_y=6)
        skip_btn.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(self.ACTION_SKIP))
        btn_row.Add(open_btn, 0, wx.RIGHT, 8)
        btn_row.AddStretchSpacer(1)
        btn_row.Add(skip_btn, 0, wx.RIGHT, 8)

        if has_asset:
            update_btn = FlatButton(root, "Update Now", t, variant="accent", pad_x=14, pad_y=6)
            update_btn.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(self.ACTION_UPDATE))
            btn_row.Add(update_btn, 0)

        sizer.Add(btn_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 14)

        root.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(root, 1, wx.EXPAND)
        self.SetSizerAndFit(outer)
        self.SetMinSize((420, 160))
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char)
        apply_theme(self, mode)
        self.CentreOnParent()

    def _on_char(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            self.EndModal(self.ACTION_SKIP)
            return
        event.Skip()


class ThemedChoiceDialog(wx.Dialog):
    """Theme-matched 3-button popup (e.g. Back Up & Continue / Skip Backup / Cancel)."""

    CHOICE_PRIMARY = 1
    CHOICE_SECONDARY = 2
    CHOICE_CANCEL = 0

    def __init__(
        self,
        parent: wx.Window,
        title: str,
        message: str,
        mode: str,
        primary_label: str = "Yes",
        secondary_label: str = "No",
        cancel_label: str = "Cancel",
    ):
        super().__init__(parent, title=title, style=wx.DEFAULT_DIALOG_STYLE)
        from fcss.theme import apply_theme

        t = THEMES[mode]
        root = wx.Panel(self)
        sizer = wx.BoxSizer(wx.VERTICAL)
        lbl = wx.StaticText(root, label=message)
        lbl.Wrap(420)
        sizer.Add(lbl, 0, wx.ALL, 16)

        btn_row = wx.BoxSizer(wx.HORIZONTAL)
        btn_row.AddStretchSpacer(1)
        cancel_btn = FlatButton(root, cancel_label, t, pad_x=12, pad_y=6)
        cancel_btn.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(self.CHOICE_CANCEL))
        sec_btn = FlatButton(root, secondary_label, t, pad_x=12, pad_y=6)
        sec_btn.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(self.CHOICE_SECONDARY))
        pri_btn = FlatButton(root, primary_label, t, variant="accent", pad_x=14, pad_y=6)
        pri_btn.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(self.CHOICE_PRIMARY))
        btn_row.Add(cancel_btn, 0, wx.RIGHT, 8)
        btn_row.Add(sec_btn, 0, wx.RIGHT, 8)
        btn_row.Add(pri_btn, 0)
        sizer.Add(btn_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 14)

        root.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(root, 1, wx.EXPAND)
        self.SetSizerAndFit(outer)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char)
        apply_theme(self, mode)
        self.CentreOnParent()

    def _on_char(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            self.EndModal(self.CHOICE_CANCEL)
            return
        event.Skip()


class ThemedSyncOptionsDialog(wx.Dialog):
    """Theme-matched popup asking backup & save-preset choices before Copy Settings to Target."""

    def __init__(
        self,
        parent: wx.Window,
        target_label: str,
        default_preset_name: str,
        mode: str,
    ):
        super().__init__(parent, title="Copy Settings to Target", style=wx.DEFAULT_DIALOG_STYLE)
        from fcss.theme import apply_theme, border_wrap

        t = THEMES[mode]
        root = wx.Panel(self)
        sizer = wx.BoxSizer(wx.VERTICAL)

        lbl = wx.StaticText(root, label=f"Before copying settings to {target_label}:")
        lbl.Wrap(440)
        sizer.Add(lbl, 0, wx.ALL, 14)

        self.backup_cb = ThemedCheckBox(root, label="Back up target files before replacing (Recommended)")
        self.backup_cb.SetValue(True)
        sizer.Add(self.backup_cb, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 14)

        self.preset_cb = ThemedCheckBox(root, label="Save this setup as a preset")
        self.preset_cb.SetValue(False)
        self.preset_cb.Bind(wx.EVT_CHECKBOX, self._on_preset_toggle)
        sizer.Add(self.preset_cb, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 14)

        self._name_row = wx.Panel(root)
        nr_sizer = wx.BoxSizer(wx.HORIZONTAL)
        nr_lbl = wx.StaticText(self._name_row, label="Preset name")
        self.preset_name_input = wx.TextCtrl(
            self._name_row, value=default_preset_name, style=wx.TE_PROCESS_ENTER | wx.BORDER_NONE
        )
        self.preset_name_input.Bind(wx.EVT_TEXT_ENTER, lambda _e: self.EndModal(wx.ID_OK))
        nr_sizer.Add(nr_lbl, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        nr_sizer.Add(border_wrap(self._name_row, self.preset_name_input), 1, wx.ALIGN_CENTER_VERTICAL)
        self._name_row.SetSizer(nr_sizer)
        self._name_row.Hide()
        sizer.Add(self._name_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 14)

        btn_row = wx.BoxSizer(wx.HORIZONTAL)
        btn_row.AddStretchSpacer(1)
        cancel_btn = FlatButton(root, "Cancel", t, pad_x=14, pad_y=6)
        cancel_btn.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(wx.ID_CANCEL))
        ok_btn = FlatButton(root, "Copy Now", t, variant="accent", pad_x=18, pad_y=6)
        ok_btn.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(wx.ID_OK))
        btn_row.Add(cancel_btn, 0, wx.RIGHT, 8)
        btn_row.Add(ok_btn, 0)
        sizer.Add(btn_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 14)

        root.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(root, 1, wx.EXPAND)
        self._outer_root = root
        self.SetSizerAndFit(outer)
        self.SetMinSize((460, 200))
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char)
        bind_themed_text_context_menus(self, lambda: mode)
        apply_theme(self, mode)
        self.CentreOnParent()

    def _on_preset_toggle(self, _evt: wx.CommandEvent) -> None:
        show = self.preset_cb.GetValue()
        self._name_row.Show(show)
        self._outer_root.Layout()
        self.Fit()
        self.CentreOnParent()

    def get_options(self) -> Tuple[bool, bool, str]:
        return (
            bool(self.backup_cb.GetValue()),
            bool(self.preset_cb.GetValue()),
            self.preset_name_input.GetValue().strip(),
        )

    def _on_char(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            self.EndModal(wx.ID_CANCEL)
            return
        event.Skip()


class ThemedTextPromptDialog(wx.Dialog):
    """Theme-matched text input dialog replacing native OS wx.TextEntryDialog."""

    def __init__(
        self,
        parent: wx.Window,
        title: str,
        message: str,
        default_value: str,
        mode: str,
        ok_label: str = "Save",
    ):
        super().__init__(parent, title=title, size=(460, 210), style=wx.DEFAULT_DIALOG_STYLE)
        from fcss.theme import apply_theme, border_wrap

        t = THEMES[mode]
        root = wx.Panel(self)
        sizer = wx.BoxSizer(wx.VERTICAL)
        lbl = wx.StaticText(root, label=message)
        lbl.Wrap(420)
        sizer.Add(lbl, 0, wx.ALL, 14)

        self.input_ctrl = wx.TextCtrl(root, value=default_value, style=wx.TE_PROCESS_ENTER | wx.BORDER_NONE)
        self.input_ctrl.Bind(wx.EVT_TEXT_ENTER, lambda _e: self.EndModal(wx.ID_OK))
        sizer.Add(border_wrap(root, self.input_ctrl), 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 14)

        btn_row = wx.BoxSizer(wx.HORIZONTAL)
        btn_row.AddStretchSpacer(1)
        cancel_btn = FlatButton(root, "Cancel", t, pad_x=14, pad_y=6)
        cancel_btn.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(wx.ID_CANCEL))
        ok_btn = FlatButton(root, ok_label, t, variant="accent", pad_x=14, pad_y=6)
        ok_btn.Bind(wx.EVT_BUTTON, lambda _e: self.EndModal(wx.ID_OK))
        btn_row.Add(cancel_btn, 0, wx.RIGHT, 8)
        btn_row.Add(ok_btn, 0)
        sizer.Add(btn_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 14)

        root.SetSizer(sizer)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(root, 1, wx.EXPAND)
        self.SetSizerAndFit(outer)
        self.SetMinSize((420, 175))
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char)
        bind_themed_text_context_menus(self, lambda: mode)
        apply_theme(self, mode)
        self.CentreOnParent()
        self.input_ctrl.SetFocus()
        self.input_ctrl.SelectAll()

    def GetValue(self) -> str:
        return self.input_ctrl.GetValue()

    def _on_char(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            self.EndModal(wx.ID_CANCEL)
            return
        event.Skip()


class ThemedTextContextMenu(wx.PopupTransientWindow):
    """Theme-aware context menu for text controls (rebuilt per open so states are never stale)."""

    def __init__(self, parent: wx.Window, ctrl: wx.TextCtrl, mode: str):
        super().__init__(parent, wx.BORDER_SIMPLE)
        self.ctrl = ctrl
        self._mode = mode
        theme = THEMES[mode]
        self.SetBackgroundColour(wx.Colour(theme["card_bg"]))

        sizer = wx.BoxSizer(wx.VERTICAL)
        start, end = ctrl.GetSelection()
        has_selection = start != end
        editable = ctrl.IsEditable()
        actions = [
            ("Undo", ctrl.Undo, editable and ctrl.CanUndo()),
            ("Redo", ctrl.Redo, editable and ctrl.CanRedo()),
            ("Cut", ctrl.Cut, editable and has_selection),
            ("Copy", ctrl.Copy, has_selection),
            ("Paste", ctrl.Paste, editable),
            ("Delete", lambda: ctrl.Remove(*ctrl.GetSelection()), editable and has_selection),
            ("Select All", ctrl.SelectAll, bool(ctrl.GetValue())),
        ]
        for label, action, enabled in actions:
            button = FlatButton(self, label, theme, pad_x=12, pad_y=4)
            button.SetMinSize((150, 26))
            button.Enable(enabled)
            button.Bind(wx.EVT_BUTTON, lambda _event, fn=action: self._run_action(fn))
            sizer.Add(button, 0, wx.EXPAND | wx.ALL, 2)
        self.SetSizer(sizer)
        self.Fit()

    def _run_action(self, action) -> None:
        self.Dismiss()
        action()


def _show_themed_text_context_menu(ctrl: wx.TextCtrl, mode: str, event: wx.ContextMenuEvent) -> None:
    """Create a fresh context menu on each right-click so Cut/Copy/Undo/Select All states are accurate."""
    old_popup = getattr(ctrl, "_themed_context_popup", None)
    if old_popup is not None:
        try:
            old_popup.Dismiss()
            old_popup.Destroy()
        except RuntimeError:
            pass
    popup = ThemedTextContextMenu(ctrl.GetTopLevelParent(), ctrl, mode)
    ctrl._themed_context_popup = popup  # type: ignore[attr-defined]
    position = event.GetPosition()
    if position == wx.DefaultPosition or position.x < 0 or position.y < 0:
        position = ctrl.ClientToScreen(wx.Point(4, ctrl.GetSize().height))
    popup.SetPosition(position)
    popup.Popup(ctrl)


def bind_themed_text_context_menus(window: wx.Window, get_mode: Callable[[], str]) -> None:
    """Replace native light text menus with custom menus that follow the app theme."""
    def _walk(parent: wx.Window) -> None:
        for child in parent.GetChildren():
            if isinstance(child, wx.TextCtrl):
                child.Bind(
                    wx.EVT_CONTEXT_MENU,
                    lambda event, ctrl=child: _show_themed_text_context_menu(
                        ctrl, get_mode(), event
                    ),
                )
            _walk(child)

    _walk(window)


class ThemedTooltipPopup(wx.PopupWindow):
    """Custom-painted theme-matched tooltip popup with crisp 1px border."""

    def __init__(self, parent: wx.Window, text: str, mode: str):
        super().__init__(parent, wx.BORDER_NONE)
        self._t = THEMES[mode]
        self._text = text
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        font = wx.SystemSettings.GetFont(wx.SYS_DEFAULT_GUI_FONT)
        self.SetFont(font)

        lbl = wx.StaticText(self, label=text)
        lbl.SetFont(font)
        lbl.SetForegroundColour(wx.Colour(self._t["fg"]))
        lbl.SetBackgroundColour(wx.Colour(self._t["header_bg"]))
        lbl.Wrap(340)
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(lbl, 0, wx.ALL, 8)
        self.SetSizer(sizer)
        self.Fit()
        self.Bind(wx.EVT_PAINT, self._on_paint)

    def _on_paint(self, _evt: wx.PaintEvent) -> None:
        dc = wx.AutoBufferedPaintDC(self)
        w, h = self.GetClientSize()
        dc.SetBrush(wx.Brush(wx.Colour(self._t["header_bg"])))
        dc.SetPen(wx.Pen(wx.Colour(self._t["border"]), 1))
        dc.DrawRectangle(0, 0, w, h)


def create_app_icon(size: int = 32) -> wx.Icon:
    """Create a crisp modern vector app icon (rounded indigo badge with overlapping sync arrows)."""
    bmp = wx.Bitmap(size, size, 32)
    dc = wx.MemoryDC(bmp)
    dc.SetBackground(wx.Brush(wx.Colour(0, 0, 0, 0), wx.BRUSHSTYLE_TRANSPARENT))
    dc.Clear()
    gc = wx.GraphicsContext.Create(dc)
    if gc:
        # Rounded badge background
        grad = gc.CreateLinearGradientBrush(0, 0, size, size, wx.Colour("#6366F1"), wx.Colour("#4338CA"))
        gc.SetBrush(grad)
        gc.SetPen(wx.Pen(wx.Colour("#818CF8"), max(1, int(round(size * 0.04)))))
        margin = size * 0.06
        radius = size * 0.24
        gc.DrawRoundedRectangle(margin, margin, size - margin * 2, size - margin * 2, radius)

        # Two clean overlapping copy/sync chevrons in white
        pen = wx.GraphicsPenInfo(wx.Colour("#FFFFFF")).Width(max(1.8, size * 0.09)).Cap(wx.CAP_ROUND).Join(wx.JOIN_ROUND)
        gc.SetPen(gc.CreatePen(pen))
        gc.SetBrush(wx.TRANSPARENT_BRUSH)

        # Top-right arrow
        path1 = gc.CreatePath()
        path1.MoveToPoint(size * 0.28, size * 0.39)
        path1.AddLineToPoint(size * 0.68, size * 0.39)
        path1.MoveToPoint(size * 0.56, size * 0.27)
        path1.AddLineToPoint(size * 0.69, size * 0.39)
        path1.AddLineToPoint(size * 0.56, size * 0.51)
        gc.StrokePath(path1)

        # Bottom-left arrow
        path2 = gc.CreatePath()
        path2.MoveToPoint(size * 0.72, size * 0.63)
        path2.AddLineToPoint(size * 0.32, size * 0.63)
        path2.MoveToPoint(size * 0.44, size * 0.51)
        path2.AddLineToPoint(size * 0.31, size * 0.63)
        path2.AddLineToPoint(size * 0.44, size * 0.75)
        gc.StrokePath(path2)
        del gc
    dc.SelectObject(wx.NullBitmap)
    icon = wx.Icon()
    icon.CopyFromBitmap(bmp)
    return icon


class ThemedTooltipManager:
    """Reliable hover tooltip manager: shows only when mouse is still, hides immediately when moving."""

    POLL_MS = 90
    SHOW_DELAY_MS = 500

    def __init__(self, top_window: wx.Window, tips: List[Tuple[wx.Window, str]], get_mode: Callable[[], str]):
        self._top = top_window
        self._tips: Dict[wx.Window, str] = {ctrl: text for ctrl, text in tips}
        self._get_mode = get_mode
        self._timer = wx.Timer(top_window)
        self._hover_ctrl: Optional[wx.Window] = None
        self._hover_text: str = ""
        self._still_elapsed: int = 0
        self._last_pt: Optional[wx.Point] = None
        self._popup: Optional[ThemedTooltipPopup] = None

        top_window.Bind(wx.EVT_TIMER, self._on_tick, self._timer)
        top_window.Bind(wx.EVT_ACTIVATE, self._on_activate)
        top_window.Bind(wx.EVT_WINDOW_DESTROY, self._on_destroy)
        self._timer.Start(self.POLL_MS)

    def set_tip(self, ctrl: wx.Window, text: str) -> None:
        """Update or clear a tooltip without re-enabling native OS white tooltips."""
        if text:
            self._tips[ctrl] = text
        else:
            self._tips.pop(ctrl, None)
        if self._hover_ctrl is ctrl:
            self._hover_text = text
            if not text:
                self._hide()

    def _on_activate(self, evt: wx.ActivateEvent) -> None:
        if not evt.GetActive():
            self._reset()
        evt.Skip()

    def _on_destroy(self, evt: wx.WindowDestroyEvent) -> None:
        try:
            if evt.GetWindow() is self._top:
                self._timer.Stop()
                self._hide()
        except Exception:
            pass
        evt.Skip()

    def _find_target_at(self, screen_pt: wx.Point) -> Tuple[Optional[wx.Window], str]:
        if not self._top or not self._top.IsShownOnScreen():
            return None, ""
        best_ctrl: Optional[wx.Window] = None
        best_text = ""
        best_area = 10**12
        for ctrl, text in list(self._tips.items()):
            try:
                if not ctrl or not ctrl.IsShownOnScreen():
                    continue
                rect = ctrl.GetScreenRect()
                if rect.Contains(screen_pt):
                    area = rect.width * rect.height
                    if area < best_area:
                        best_area = area
                        best_ctrl = ctrl
                        best_text = text
            except RuntimeError:
                self._tips.pop(ctrl, None)
        return best_ctrl, best_text

    def _on_tick(self, _evt: wx.TimerEvent) -> None:
        try:
            if not self._top or not self._top.IsShownOnScreen() or not self._top.IsActive():
                self._reset()
                return
            if wx.GetMouseState().LeftIsDown() or wx.GetMouseState().RightIsDown():
                self._reset()
                return
            pt = wx.GetMousePosition()
            if not self._top.GetScreenRect().Contains(pt):
                self._reset()
                return
        except RuntimeError:
            self._reset()
            return

        # Hide immediately whenever the mouse moves; only show while stationary
        if self._last_pt is not None and (abs(pt.x - self._last_pt.x) > 1 or abs(pt.y - self._last_pt.y) > 1):
            self._last_pt = wx.Point(pt.x, pt.y)
            self._still_elapsed = 0
            self._hide()
            self._hover_ctrl = None
            return
        self._last_pt = wx.Point(pt.x, pt.y)

        ctrl, text = self._find_target_at(pt)
        if ctrl is not self._hover_ctrl:
            self._hide()
            self._hover_ctrl = ctrl
            self._hover_text = text
            self._still_elapsed = 0
            return

        if ctrl is not None and text:
            self._still_elapsed += self.POLL_MS
            if self._still_elapsed >= self.SHOW_DELAY_MS and self._popup is None:
                self._show(ctrl, self._hover_text, pt)

    def _show(self, ctrl: wx.Window, text: str, mouse_pt: wx.Point) -> None:
        self._hide()
        try:
            popup = ThemedTooltipPopup(self._top, text, self._get_mode())
            self._popup = popup
            size = popup.GetSize()
            x = mouse_pt.x + 12
            y = mouse_pt.y + 18
            disp_idx = wx.Display.GetFromWindow(ctrl)
            if disp_idx != wx.NOT_FOUND:
                area = wx.Display(disp_idx).GetClientArea()
                if x + size.width > area.x + area.width:
                    x = max(area.x, area.x + area.width - size.width - 4)
                if y + size.height > area.y + area.height:
                    y = max(area.y, mouse_pt.y - size.height - 8)
            popup.SetPosition(wx.Point(x, y))
            popup.Show()
            popup.Raise()
        except Exception:
            self._popup = None

    def _hide(self) -> None:
        if self._popup is not None:
            try:
                self._popup.Hide()
                self._popup.Destroy()
            except RuntimeError:
                pass
            self._popup = None

    def _reset(self) -> None:
        self._hover_ctrl = None
        self._hover_text = ""
        self._still_elapsed = 0
        self._hide()


def update_tooltip(top_window: wx.Window, ctrl: wx.Window, text: str) -> None:
    """Safely update a control's themed tooltip without triggering native OS white tooltips."""
    mgr = getattr(top_window, "_tooltip_manager", None)
    if mgr is not None:
        mgr.set_tip(ctrl, text)
        ctrl.SetToolTip(None)
    else:
        ctrl.SetToolTip(text)


class StepTab(wx.Panel):
    """Fixed-width clickable rounded tab pill for Sync Guide navigation (never shifts layout!)."""

    def __init__(self, parent: wx.Window, label: str, theme: Dict[str, str], on_click: Callable[[], None]):
        super().__init__(parent, style=wx.FULL_REPAINT_ON_RESIZE)
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self._base_label = label
        self._label = label
        self._t = theme
        self._on_click = on_click
        self._state = "locked"  # "active", "done", "ready", "locked"
        self._hover = False
        # Compute constant width ONCE using widest possible label ("✓ " + bold)
        dc = wx.ClientDC(self)
        font = self.GetFont()
        font.SetWeight(wx.FONTWEIGHT_BOLD)
        dc.SetFont(font)
        tw, th = dc.GetTextExtent(f"✓ {label}")
        self._fixed_size = wx.Size(tw + 26, max(30, th + 12))
        self.SetMinSize(self._fixed_size)
        self.SetMaxSize(self._fixed_size)

        self.Bind(wx.EVT_PAINT, self._on_paint)
        self.Bind(wx.EVT_ENTER_WINDOW, self._on_enter)
        self.Bind(wx.EVT_LEAVE_WINDOW, self._on_leave)
        self.Bind(wx.EVT_LEFT_UP, self._on_up)

    def set_state(self, state: str, label: Optional[str] = None) -> None:
        if label is not None:
            self._label = label
        self._state = state
        clickable = state in ("done", "ready")
        self.SetCursor(wx.Cursor(wx.CURSOR_HAND if clickable else wx.CURSOR_ARROW))
        self.Refresh()

    def set_theme(self, theme: Dict[str, str]) -> None:
        self._t = theme
        self.Refresh()

    def DoGetBestSize(self) -> wx.Size:
        return self._fixed_size

    def _on_enter(self, evt: wx.MouseEvent) -> None:
        self._hover = True
        self.Refresh()
        evt.Skip()

    def _on_leave(self, evt: wx.MouseEvent) -> None:
        self._hover = False
        self.Refresh()
        evt.Skip()

    def _on_up(self, evt: wx.MouseEvent) -> None:
        if self._state in ("done", "ready"):
            self._on_click()
        evt.Skip()

    def _on_paint(self, _evt: wx.PaintEvent) -> None:
        dc = wx.AutoBufferedPaintDC(self)
        w, h = self.GetClientSize()
        if w <= 2 or h <= 2:
            return
        parent_bg = self.GetParent().GetBackgroundColour()
        dc.SetBrush(wx.Brush(parent_bg))
        dc.SetPen(wx.TRANSPARENT_PEN)
        dc.DrawRectangle(0, 0, w, h)

        t = self._t
        font = self.GetFont()
        if self._state == "active":
            bg = wx.Colour(t["accent"])
            fg = wx.Colour(t["accent_text"])
            border = None
            font.SetWeight(wx.FONTWEIGHT_BOLD)
        elif self._state == "done":
            bg = _blend_hex(t["btn_bg"], t["ok"], 0.16 if self._hover else 0.08)
            fg = wx.Colour(t["ok"])
            border = wx.Colour(t["ok"] if self._hover else t["border"])
            font.SetWeight(wx.FONTWEIGHT_NORMAL)
        elif self._state == "ready":
            bg = wx.Colour(t["btn_hover"] if self._hover else t["btn_bg"])
            fg = wx.Colour(t["fg"])
            border = wx.Colour(t["accent"] if self._hover else t["btn_border"])
            font.SetWeight(wx.FONTWEIGHT_NORMAL)
        else:
            bg = wx.Colour(t["disabled_bg"])
            fg = wx.Colour(t["disabled_text"])
            border = wx.Colour(t["border"])
            font.SetWeight(wx.FONTWEIGHT_NORMAL)

        gc = wx.GraphicsContext.Create(dc)
        if gc:
            gc.SetBrush(wx.Brush(bg))
            gc.SetPen(wx.Pen(border, 1) if border else wx.TRANSPARENT_PEN)
            gc.DrawRoundedRectangle(0.5 if border else 0, 0.5 if border else 0, w - (1 if border else 0), h - (1 if border else 0), 6)
            del gc

        dc.SetFont(font)
        tw, th = dc.GetTextExtent(self._label)
        dc.SetTextForeground(fg)
        dc.DrawText(self._label, (w - tw) // 2, (h - th) // 2)


def bind_themed_tooltips(window: wx.Window, get_mode: Callable[[], str]) -> None:
    """Collect every control tooltip under window and hand them to a single reliable ThemedTooltipManager."""
    collected: List[Tuple[wx.Window, str]] = []

    def _walk(parent: wx.Window) -> None:
        for child in parent.GetChildren():
            tooltip = child.GetToolTip()
            if tooltip is not None:
                text = tooltip.GetTip()
                if text:
                    collected.append((child, text))
                    child.SetToolTip(None)
            _walk(child)

    _walk(window)
    old = getattr(window, "_tooltip_manager", None)
    if old is not None:
        old._reset()
        try:
            old._timer.Stop()
        except Exception:
            pass
    window._tooltip_manager = ThemedTooltipManager(window, collected, get_mode)  # type: ignore[attr-defined]
