"""Theme engine: Windows dark title bar, UxTheme helpers, recursive theming, and colored logs."""

import ctypes
import sys
from typing import Dict, List, Optional, Tuple

import wx

from fcss.constants import MAX_LOG_HISTORY, THEMES

try:
    import winreg
except ImportError:
    winreg = None


def make_log_font() -> wx.Font:
    """Create a clean monospace font for status/guide logs."""
    return wx.Font(
        9,
        wx.FONTFAMILY_TELETYPE,
        wx.FONTSTYLE_NORMAL,
        wx.FONTWEIGHT_NORMAL,
        faceName="Consolas" if sys.platform == "win32" else "",
    )


def is_windows_dark_mode() -> bool:
    """Return True if Windows app theme is currently set to Dark."""
    if sys.platform != "win32" or winreg is None:
        return False
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return val == 0
    except OSError:
        return False


def set_dark_titlebar(window: wx.TopLevelWindow, dark: bool) -> None:
    """Enable or disable immersive dark mode on Windows title bars."""
    if sys.platform != "win32":
        return
    try:
        from ctypes import wintypes

        hwnd = wintypes.HWND(window.GetHandle())
        val = ctypes.c_int(1 if dark else 0)
        dwm = ctypes.WinDLL("dwmapi", use_last_error=True)
        dwm.DwmSetWindowAttribute.argtypes = [
            wintypes.HWND,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        dwm.DwmSetWindowAttribute.restype = ctypes.c_long
        if dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val)) != 0:
            dwm.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(val), ctypes.sizeof(val))

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.SetWindowPos.argtypes = [
            wintypes.HWND,
            wintypes.HWND,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
        ]
        user32.SetWindowPos.restype = wintypes.BOOL
        user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0020)
    except OSError:
        pass


def set_window_theme(hwnd: int, theme_name: Optional[str]) -> None:
    """Apply a Win32 UxTheme class (e.g., DarkMode_Explorer) to a control."""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        from ctypes import wintypes

        uxtheme = ctypes.WinDLL("uxtheme", use_last_error=True)
        uxtheme.SetWindowTheme.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
        uxtheme.SetWindowTheme.restype = ctypes.c_long
        uxtheme.SetWindowTheme(wintypes.HWND(hwnd), theme_name, None)
    except OSError:
        pass


def border_wrap(parent: wx.Window, ctrl: wx.Window) -> wx.Panel:
    """Wrap a wx.BORDER_NONE control inside a 1px theme-colored frame."""
    wrap = wx.Panel(parent)
    wrap._is_border_wrap = True  # type: ignore[attr-defined]
    ctrl.Reparent(wrap)
    s = wx.BoxSizer(wx.VERTICAL)
    s.Add(ctrl, 1, wx.EXPAND | wx.ALL, 1)
    wrap.SetSizer(s)
    return wrap


def style_list_ctrl(lst: wx.ListCtrl, t: Dict[str, str], dark: bool) -> None:
    """Harmonize list body colors with the active theme."""
    surface = wx.Colour(t["surface"])
    fg = wx.Colour(t["fg"])
    lst.SetBackgroundColour(surface)
    lst.SetForegroundColour(fg)
    lst.SetTextColour(fg)

    if sys.platform == "win32":
        set_window_theme(lst.GetHandle(), "DarkMode_Explorer" if dark else "Explorer")

    for i in range(lst.GetItemCount()):
        lst.SetItemTextColour(i, fg)
        lst.SetItemBackgroundColour(i, surface)

    lst.Refresh()
    lst.Update()


def apply_theme(window: wx.Window, mode: str) -> None:
    """Recursively apply the selected color theme across a window and its children."""
    from fcss.widgets import FlatButton, ListHeaderBar, StepTab, ThemedCard, ThemedCheckBox, ThemedCheckList

    t = THEMES[mode]
    dark = mode == "dark"

    if isinstance(window, wx.TopLevelWindow):
        set_dark_titlebar(window, dark)

    def _walk(win: wx.Window, surface_hex: str) -> None:
        if getattr(win, "_is_border_wrap", False):
            win.SetBackgroundColour(wx.Colour(t["border"]))
            win.Refresh()
            for child in win.GetChildren():
                _walk(child, t["surface"])
            return

        if isinstance(win, ThemedCard):
            win.set_theme(t)
            for child in win.content.GetChildren():
                _walk(child, t["card_bg"])
            return

        if isinstance(win, FlatButton):
            win.set_theme(t)
            return

        if isinstance(win, StepTab):
            win.set_theme(t)
            return

        if isinstance(win, ListHeaderBar):
            win.set_theme(t)
            return

        if isinstance(win, wx.ListCtrl):
            style_list_ctrl(win, t, dark)
            return

        if isinstance(win, (wx.Choice, wx.ComboBox)):
            win.SetBackgroundColour(wx.Colour(t["btn_bg"]))
            win.SetForegroundColour(wx.Colour(t["fg"]))
            set_window_theme(win.GetHandle(), "DarkMode_CFD" if dark else "Explorer")
            win.Refresh()
            return

        if isinstance(win, ThemedCheckBox):
            win.set_theme(t, surface_hex)
            return

        if isinstance(win, ThemedCheckList):
            win.set_theme(t)
            return

        if isinstance(win, wx.Gauge):
            win.SetBackgroundColour(wx.Colour(surface_hex))
            win.Refresh()
            return

        if isinstance(win, (wx.TextCtrl, wx.ListBox, wx.CheckListBox)):
            win.SetBackgroundColour(wx.Colour(t["surface"]))
            win.SetForegroundColour(wx.Colour(t["fg"]))
            set_window_theme(win.GetHandle(), "DarkMode_Explorer" if dark else "Explorer")
            win.Refresh()
            return

        if isinstance(win, (wx.StaticText, wx.CheckBox)):
            win.SetBackgroundColour(wx.Colour(surface_hex))
            win.SetForegroundColour(wx.Colour(t["fg"]))
            win.Refresh()
            return

        win.SetBackgroundColour(wx.Colour(surface_hex))
        win.SetForegroundColour(wx.Colour(t["fg"]))
        for child in win.GetChildren():
            _walk(child, surface_hex)
        win.Refresh()

    _walk(window, t["bg"])
    window.Refresh()
    window.Update()


def append_log_entry(
    history: List[Tuple[str, str, str, str]],
    ctrl: wx.TextCtrl,
    ts: str,
    tag: str,
    level: str,
    body: str,
    mode: str,
) -> None:
    """Append a timestamped entry to bounded history and render it in the TextCtrl."""
    history.append((ts, tag, level, body))
    if len(history) > MAX_LOG_HISTORY:
        del history[:-MAX_LOG_HISTORY]
        rerender_colored_log(ctrl, history, mode)
        return
    append_colored_log(ctrl, ts, tag, level, body, mode)


def append_colored_log(
    ctrl: wx.TextCtrl,
    ts: str,
    tag: str,
    level: str,
    body: str,
    mode: str,
) -> None:
    """Append a single timestamped, color-coded log entry to a TE_RICH2 TextCtrl."""
    t = THEMES[mode]
    surface = wx.Colour(t["surface"])
    ctrl.SetInsertionPointEnd()
    ctrl.SetDefaultStyle(wx.TextAttr(wx.Colour(t["muted"]), surface))
    ctrl.AppendText(f"[{ts}] ")
    if tag:
        ctrl.SetDefaultStyle(wx.TextAttr(wx.Colour(t[level]), surface))
        ctrl.AppendText(f"{tag} ")
        body_color = t[level] if level in ("err", "warn") else t["fg"]
        ctrl.SetDefaultStyle(wx.TextAttr(wx.Colour(body_color), surface))
    else:
        body_color = t[level] if level != "info" else t["fg"]
        ctrl.SetDefaultStyle(wx.TextAttr(wx.Colour(body_color), surface))
    ctrl.AppendText(body + "\n")
    ctrl.ShowPosition(ctrl.GetLastPosition())


def rerender_colored_log(
    ctrl: wx.TextCtrl,
    history: List[Tuple[str, str, str, str]],
    mode: str,
) -> None:
    """Re-render all stored log lines so foreground/background spans match the active theme."""
    ctrl.Freeze()
    try:
        ctrl.Clear()
        for entry in history:
            append_colored_log(ctrl, *entry, mode=mode)
    finally:
        ctrl.Thaw()
