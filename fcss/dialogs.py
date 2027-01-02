"""Backup/Restore Manager dialog and Optional Saved Shortcuts dialog."""

import os
from pathlib import Path
import subprocess
import sys
from typing import Dict, List, Optional, TYPE_CHECKING

import wx

from fcss.constants import DEFAULT_PROFILE_TTL_DAYS, THEMES
from fcss.theme import apply_theme, border_wrap
from fcss.utils import (
    format_account_label,
    format_api_date,
    format_settings_file_label,
    format_size,
    format_time_remaining,
    get_backups_dir,
    scan_backups,
)
from fcss.widgets import (
    FlatButton,
    ListHeaderBar,
    ThemedCard,
    ThemedCheckBox,
    ThemedConfirmDialog,
    bind_themed_text_context_menus,
    bind_themed_tooltips,
    create_app_icon,
)

if TYPE_CHECKING:
    from fcss.app import FortniteCloudApp


REASON_LABELS = {
    "before_sync": "Before Sync",
    "before_manual_upload": "Before Upload",
    "before_restore": "Before Restore",
    "manual_backup": "Manual Backup",
    "source_snapshot": "Source Copy",
    "legacy_backup": "Older Backup",
}


def open_folder_in_explorer(folder: Path) -> None:
    """Open a local directory in the OS file manager."""
    folder.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(str(folder))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(folder)])
    else:
        subprocess.Popen(["xdg-open", str(folder)])


class BackupRestoreDialog(wx.Dialog):
    """Browse local backups with full source/target account names and restore safely."""

    COL_SPECS = [
        ("Filename", 210),
        ("Restores To", 180),
        ("Replaced By", 170),
        ("Reason", 110),
        ("Date", 150),
        ("Size", 80),
    ]

    def __init__(self, app_frame: "FortniteCloudApp"):
        super().__init__(
            app_frame,
            title="Backup & Restore",
            size=(950, 590),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.app = app_frame
        self.SetIcon(create_app_icon(32))
        self._records: List[Dict] = []
        self._filtered_records: List[Dict] = []
        self._sort_col: int = 4
        self._sort_asc: bool = False

        self._build_ui()
        bind_themed_text_context_menus(self, lambda: self.app.theme_mode)
        bind_themed_tooltips(self, lambda: self.app.theme_mode)
        self.SetMinSize((820, 480))
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self.Bind(wx.EVT_SIZE, self._on_size)
        self.Bind(wx.EVT_CLOSE, self._on_close)
        self.apply_theme_mode(self.app.theme_mode)
        self.refresh_backups()
        self.CentreOnParent()

    def _on_close(self, _event: wx.CloseEvent) -> None:
        self.app._backup_dlg = None
        self.Destroy()

    def _build_ui(self) -> None:
        t = THEMES[self.app.theme_mode]
        root = wx.Panel(self)
        self._root = root
        sizer = wx.BoxSizer(wx.VERTICAL)

        top_bar = wx.BoxSizer(wx.HORIZONTAL)
        search_lbl = wx.StaticText(root, label="Search:")
        self.search_input = wx.TextCtrl(root, style=wx.BORDER_NONE)
        self.search_input.SetToolTip("Filter backups by filename, account name, or folder.")
        self.search_input.Bind(wx.EVT_TEXT, lambda _e: self._apply_filter_and_render())
        self.refresh_btn = FlatButton(root, "Refresh", t)
        self.refresh_btn.SetToolTip("Reload the list of saved backups from disk.")
        self.refresh_btn.Bind(wx.EVT_BUTTON, lambda _e: self.refresh_backups())
        self.open_folder_btn = FlatButton(root, "Open Backups Folder", t)
        self.open_folder_btn.SetToolTip("Open the folder where backups are saved in File Explorer.")
        self.open_folder_btn.Bind(wx.EVT_BUTTON, self._on_open_folder)
        self.backup_now_btn = FlatButton(root, "Back Up Active Account", t)
        self.backup_now_btn.SetToolTip("Save a snapshot of all current settings files on the signed-in account.")
        self.backup_now_btn.Bind(wx.EVT_BUTTON, self._on_backup_now)

        top_bar.Add(search_lbl, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        top_bar.Add(border_wrap(root, self.search_input), 1, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 10)
        top_bar.Add(self.refresh_btn, 0, wx.RIGHT, 8)
        top_bar.Add(self.open_folder_btn, 0, wx.RIGHT, 8)
        top_bar.Add(self.backup_now_btn, 0)
        sizer.Add(top_bar, 0, wx.ALL | wx.EXPAND, 12)

        list_wrap = wx.Panel(root)
        list_wrap._is_border_wrap = True  # type: ignore[attr-defined]
        lw_sizer = wx.BoxSizer(wx.VERTICAL)
        self.header = ListHeaderBar(list_wrap, self.COL_SPECS, t, on_column_click=self._on_col_click)
        self.header.set_sort_indicator(self._sort_col, self._sort_asc)
        self.list_ctrl = wx.ListCtrl(
            list_wrap,
            style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.LC_NO_HEADER | wx.BORDER_NONE,
        )
        for idx, (label, width) in enumerate(self.COL_SPECS):
            self.list_ctrl.InsertColumn(idx, label, width=width)
        self.list_ctrl.SetToolTip("Click a backup to see which accounts it came from and click Restore.")
        self.list_ctrl.Bind(wx.EVT_LIST_ITEM_SELECTED, self._on_selection_changed)
        self.list_ctrl.Bind(wx.EVT_LIST_ITEM_DESELECTED, self._on_selection_changed)
        self.list_ctrl.Bind(wx.EVT_LIST_COL_END_DRAG, lambda _e: self._sync_header_widths())
        lw_sizer.Add(self.header, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 1)
        lw_sizer.Add(self.list_ctrl, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 1)
        list_wrap.SetSizer(lw_sizer)
        sizer.Add(list_wrap, 1, wx.LEFT | wx.RIGHT | wx.EXPAND, 12)

        detail_card = ThemedCard(root, "Selected Backup Details", t)
        d_sizer = wx.BoxSizer(wx.VERTICAL)
        self.detail_target_lbl = wx.StaticText(detail_card.content, label="Restores to: -")
        self.detail_source_lbl = wx.StaticText(detail_card.content, label="Was replaced by settings from: -")
        self.detail_path_lbl = wx.StaticText(detail_card.content, label="Where backup is saved: -")
        for lbl in (self.detail_target_lbl, self.detail_source_lbl, self.detail_path_lbl):
            d_sizer.Add(lbl, 0, wx.BOTTOM | wx.EXPAND, 4)
        self.backup_before_restore_cb = ThemedCheckBox(
            detail_card.content,
            label="Save another backup before restoring (Recommended)",
        )
        self.backup_before_restore_cb.SetToolTip("Saves your current cloud settings first in case you change your mind.")
        self.backup_before_restore_cb.SetValue(True)
        d_sizer.Add(self.backup_before_restore_cb, 0, wx.TOP, 4)
        detail_card.content.SetSizer(d_sizer)
        sizer.Add(detail_card, 0, wx.ALL | wx.EXPAND, 12)

        bottom = wx.BoxSizer(wx.HORIZONTAL)
        self.status_lbl = wx.StaticText(root, label="")
        self.restore_btn = FlatButton(root, "Restore Selected Backup", t, variant="accent", pad_x=14, pad_y=6)
        self.restore_btn.SetToolTip("Upload this backup back to the currently signed-in Epic account.")
        self.restore_btn.Bind(wx.EVT_BUTTON, self._on_restore)
        self.close_btn = FlatButton(root, "Close", t, pad_x=14, pad_y=6)
        self.close_btn.SetToolTip("Close this window (Esc).")
        self.close_btn.Bind(wx.EVT_BUTTON, lambda _e: self.Close())

        bottom.Add(self.status_lbl, 1, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 10)
        bottom.Add(self.restore_btn, 0, wx.RIGHT, 8)
        bottom.Add(self.close_btn, 0)
        sizer.Add(bottom, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 12)

        root.SetSizer(sizer)
        self._update_buttons()

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            self.Close()
            return
        event.Skip()

    def _on_size(self, event: wx.SizeEvent) -> None:
        event.Skip()
        wx.CallAfter(self._sync_header_widths)

    def _sync_header_widths(self) -> None:
        if not self or not self.list_ctrl:
            return
        widths = [self.list_ctrl.GetColumnWidth(i) for i in range(len(self.COL_SPECS))]
        self.header.set_column_widths(widths)

    def apply_theme_mode(self, mode: str) -> None:
        apply_theme(self, mode)
        self.Refresh()

    def refresh_backups(self) -> None:
        self._records = scan_backups()
        self._apply_filter_and_render()

    def _on_col_click(self, col: int) -> None:
        if self._sort_col == col:
            self._sort_asc = not self._sort_asc
        else:
            self._sort_col = col
            self._sort_asc = col != 4
        self.header.set_sort_indicator(self._sort_col, self._sort_asc)
        self._apply_filter_and_render()

    def _format_target(self, rec: Dict) -> str:
        tid = rec.get("target_account_id")
        tname = rec.get("target_display_name")
        if tid and tname:
            return f"{tname} ({tid})"
        return tname or tid or "Unknown"

    def _format_source(self, rec: Dict) -> str:
        sid = rec.get("source_account_id")
        sname = rec.get("source_display_name")
        if sid and sname:
            return f"{sname} ({sid})"
        return sname or sid or "—"

    def _apply_filter_and_render(self) -> None:
        query = self.search_input.GetValue().strip().lower()
        filtered = []
        for rec in self._records:
            if query:
                hay = " ".join(
                    str(rec.get(k) or "")
                    for k in (
                        "filename",
                        "target_display_name",
                        "target_account_id",
                        "source_display_name",
                        "source_account_id",
                        "folder",
                        "backup_reason",
                    )
                ).lower()
                if query not in hay:
                    continue
            filtered.append(rec)

        key_funcs = {
            0: lambda r: str(r.get("filename") or "").lower(),
            1: lambda r: self._format_target(r).lower(),
            2: lambda r: self._format_source(r).lower(),
            3: lambda r: str(r.get("backup_reason") or "").lower(),
            4: lambda r: str(r.get("created_at") or ""),
            5: lambda r: int(r.get("size") or 0),
        }
        filtered.sort(key=key_funcs.get(self._sort_col, key_funcs[4]), reverse=not self._sort_asc)
        self._filtered_records = filtered

        t = THEMES[self.app.theme_mode]
        fg = wx.Colour(t["fg"])
        surface = wx.Colour(t["surface"])
        self.list_ctrl.Freeze()
        try:
            self.list_ctrl.DeleteAllItems()
            for idx, rec in enumerate(filtered):
                item_idx = self.list_ctrl.InsertItem(idx, str(rec.get("filename") or ""))
                self.list_ctrl.SetItem(item_idx, 1, self._format_target(rec))
                self.list_ctrl.SetItem(item_idx, 2, self._format_source(rec))
                reason = REASON_LABELS.get(str(rec.get("backup_reason") or ""), str(rec.get("backup_reason") or ""))
                self.list_ctrl.SetItem(item_idx, 3, reason)
                self.list_ctrl.SetItem(item_idx, 4, format_api_date(rec.get("created_at")))
                self.list_ctrl.SetItem(item_idx, 5, format_size(rec.get("size")))
                self.list_ctrl.SetItemTextColour(item_idx, fg)
                self.list_ctrl.SetItemBackgroundColour(item_idx, surface)
        finally:
            self.list_ctrl.Thaw()

        self.status_lbl.SetLabel(f"{len(filtered)} backup(s) shown ({len(self._records)} total)")
        self._update_details()
        self._update_buttons()

    def _get_selected_record(self) -> Optional[Dict]:
        sel = self.list_ctrl.GetFirstSelected()
        if 0 <= sel < len(self._filtered_records):
            return self._filtered_records[sel]
        return None

    def _on_selection_changed(self, event: wx.ListEvent) -> None:
        self._update_details()
        self._update_buttons()
        event.Skip()

    def _update_details(self) -> None:
        rec = self._get_selected_record()
        if not rec:
            self.detail_target_lbl.SetLabel("Restores to: -")
            self.detail_source_lbl.SetLabel("Was replaced by settings from: -")
            self.detail_path_lbl.SetLabel("Where backup is saved: -")
            return
        self.detail_target_lbl.SetLabel(f"Restores to: {self._format_target(rec)}")
        self.detail_source_lbl.SetLabel(f"Was replaced by settings from: {self._format_source(rec)}")
        self.detail_path_lbl.SetLabel(f"Where backup is saved: {rec.get('path')}")

    def _update_buttons(self) -> None:
        rec = self._get_selected_record()
        busy = self.app._busy
        authed = self.app.auth.is_authenticated()
        can_restore = (not busy) and rec is not None and authed
        self.restore_btn.Enable(can_restore)
        self.restore_btn.set_highlight(can_restore)
        self.backup_now_btn.Enable((not busy) and authed)
        self.refresh_btn.Enable(not busy)

    def _on_open_folder(self, _event) -> None:
        try:
            open_folder_in_explorer(get_backups_dir())
        except OSError as err:
            self.app.log_status(f"⚠️ Could not open backups folder: {err}")

    def _on_backup_now(self, _event) -> None:
        if self.app._busy or not self.app.auth.is_authenticated():
            return
        self.app.start_manual_backup_all(on_done=self.refresh_backups)

    def _on_restore(self, _event) -> None:
        rec = self._get_selected_record()
        if not rec or self.app._busy:
            return
        backup_path = str(rec.get("path") or "")
        filename = str(rec.get("filename") or "")
        if not backup_path or not os.path.isfile(backup_path):
            with ThemedConfirmDialog(
                self, "Missing Backup", "That backup file no longer exists on this PC.", self.app.theme_mode,
                confirm_label="OK", cancel_label="Close",
            ) as dlg:
                dlg.ShowModal()
            self.refresh_backups()
            return

        snap = self.app.auth.get_session_snapshot()
        active_id = snap.get("account_id")
        active_label = format_account_label(active_id, snap.get("display_name"))
        recorded_target_id = rec.get("target_account_id")
        recorded_target_label = self._format_target(rec)

        warning = ""
        danger = False
        if recorded_target_id and active_id != recorded_target_id:
            warning = (
                f"\n\nHeads up: This backup belonged to:\n  {recorded_target_label}\n"
                f"You are currently signed in to:\n  {active_label}\n\n"
                "Restore to the currently signed-in account anyway?"
            )
            danger = True

        source_info = self._format_source(rec)
        msg = (
            f"Restore '{filename}' back to:\n  {active_label}\n\n"
            f"Backup belongs to: {recorded_target_label}\n"
            f"Was replaced by settings from: {source_info}"
            f"{warning}"
        )
        with ThemedConfirmDialog(
            self, "Confirm Restore", msg, self.app.theme_mode,
            confirm_label="Restore Now", cancel_label="Cancel", danger=danger,
        ) as dlg:
            if dlg.ShowModal() != wx.ID_YES:
                return

        self.app.start_restore_backup(
            local_path=backup_path,
            filename=filename,
            backup_current=bool(self.backup_before_restore_cb.GetValue()),
            source_account_id=rec.get("source_account_id"),
            source_display_name=rec.get("source_display_name"),
            on_done=self.refresh_backups,
        )


class SyncProfilesDialog(wx.Dialog):
    """Optional saved Source to Target sync presets with automatic expiry tracking."""

    COL_SPECS = [
        ("Preset Name", 170),
        ("Copy From", 150),
        ("Copy To", 150),
        ("Files", 130),
        ("Status", 110),
        ("Expires", 150),
    ]

    def __init__(self, app_frame: "FortniteCloudApp"):
        super().__init__(
            app_frame,
            title="Saved Presets",
            size=(920, 520),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.app = app_frame
        self.SetIcon(create_app_icon(32))
        self._profiles: List[Dict] = []

        self._build_ui()
        bind_themed_tooltips(self, lambda: self.app.theme_mode)
        self.SetMinSize((780, 420))
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self.Bind(wx.EVT_SIZE, self._on_size)
        self.Bind(wx.EVT_CLOSE, self._on_close)
        self.apply_theme_mode(self.app.theme_mode)
        self.refresh_profiles()
        self.CentreOnParent()

    def _on_close(self, _event: wx.CloseEvent) -> None:
        self.app._profiles_dlg = None
        self.Destroy()

    def _build_ui(self) -> None:
        t = THEMES[self.app.theme_mode]
        root = wx.Panel(self)
        sizer = wx.BoxSizer(wx.VERTICAL)

        info = wx.StaticText(
            root,
            label="Optional presets remember your accounts and settings files. They expire when either account login expires",
        )
        sizer.Add(info, 0, wx.ALL | wx.EXPAND, 12)

        list_wrap = wx.Panel(root)
        list_wrap._is_border_wrap = True  # type: ignore[attr-defined]
        lw_sizer = wx.BoxSizer(wx.VERTICAL)
        self.header = ListHeaderBar(list_wrap, self.COL_SPECS, t)
        self.list_ctrl = wx.ListCtrl(
            list_wrap,
            style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.LC_NO_HEADER | wx.BORDER_NONE,
        )
        for idx, (label, width) in enumerate(self.COL_SPECS):
            self.list_ctrl.InsertColumn(idx, label, width=width)
        self.list_ctrl.SetToolTip("Select a preset to open it in the Sync Guide, extend its time, or delete it")
        self.list_ctrl.Bind(wx.EVT_LIST_ITEM_SELECTED, self._on_selection_changed)
        self.list_ctrl.Bind(wx.EVT_LIST_ITEM_DESELECTED, self._on_selection_changed)
        self.list_ctrl.Bind(wx.EVT_LIST_COL_END_DRAG, lambda _e: self._sync_header_widths())
        lw_sizer.Add(self.header, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 1)
        lw_sizer.Add(self.list_ctrl, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 1)
        list_wrap.SetSizer(lw_sizer)
        sizer.Add(list_wrap, 1, wx.LEFT | wx.RIGHT | wx.EXPAND, 12)

        detail_card = ThemedCard(root, "Selected Preset Status", t)
        d_sizer = wx.BoxSizer(wx.VERTICAL)
        self.detail_status_lbl = wx.StaticText(detail_card.content, label="Select a preset to view details")
        self.detail_files_lbl = wx.StaticText(detail_card.content, label="Files: -")
        d_sizer.Add(self.detail_status_lbl, 0, wx.BOTTOM | wx.EXPAND, 4)
        d_sizer.Add(self.detail_files_lbl, 0, wx.EXPAND)
        detail_card.content.SetSizer(d_sizer)
        sizer.Add(detail_card, 0, wx.ALL | wx.EXPAND, 12)

        btns = wx.BoxSizer(wx.HORIZONTAL)
        self.prune_btn = FlatButton(root, "Clean Up Expired", t)
        self.prune_btn.SetToolTip("Remove all saved presets whose accounts expired or were removed")
        self.prune_btn.Bind(wx.EVT_BUTTON, self._on_prune)
        self.delete_btn = FlatButton(root, "Delete Preset", t, variant="danger")
        self.delete_btn.SetToolTip("Delete only this preset. Your Epic accounts are not affected")
        self.delete_btn.Bind(wx.EVT_BUTTON, self._on_delete)
        self.renew_btn = FlatButton(root, "Extend Time", t)
        self.renew_btn.SetToolTip("Keep this preset active for another 7 days after both accounts are signed in")
        self.renew_btn.Bind(wx.EVT_BUTTON, self._on_renew)
        self.load_btn = FlatButton(root, "Open in Sync Guide", t, variant="accent", pad_x=14, pad_y=6)
        self.load_btn.SetToolTip("Open the Sync Guide with these accounts and files ready")
        self.load_btn.Bind(wx.EVT_BUTTON, self._on_load)
        self.close_btn = FlatButton(root, "Close", t, pad_x=14, pad_y=6)
        self.close_btn.SetToolTip("Close this window (Esc).")
        self.close_btn.Bind(wx.EVT_BUTTON, lambda _e: self.Close())

        btns.Add(self.prune_btn, 0, wx.RIGHT, 8)
        btns.Add(self.delete_btn, 0, wx.RIGHT, 8)
        btns.Add(self.renew_btn, 0, wx.RIGHT, 8)
        btns.AddStretchSpacer(1)
        btns.Add(self.load_btn, 0, wx.RIGHT, 8)
        btns.Add(self.close_btn, 0)
        sizer.Add(btns, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 12)

        root.SetSizer(sizer)

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            self.Close()
            return
        event.Skip()

    def _on_size(self, event: wx.SizeEvent) -> None:
        event.Skip()
        wx.CallAfter(self._sync_header_widths)

    def _sync_header_widths(self) -> None:
        if not self or not self.list_ctrl:
            return
        self.header.set_column_widths([self.list_ctrl.GetColumnWidth(i) for i in range(len(self.COL_SPECS))])

    def apply_theme_mode(self, mode: str) -> None:
        apply_theme(self, mode)
        self._update_details()

    def refresh_profiles(self) -> None:
        self._profiles = self.app.profiles.list_profiles()
        t = THEMES[self.app.theme_mode]
        surface = wx.Colour(t["surface"])
        self.list_ctrl.Freeze()
        try:
            self.list_ctrl.DeleteAllItems()
            for idx, prof in enumerate(self._profiles):
                status_code, _ = self.app.profiles.evaluate_status(prof, self.app.store)
                src = prof.get("source_display_name") or prof.get("source_account_id") or "?"
                tgt = prof.get("target_display_name") or prof.get("target_account_id") or "?"
                mode = prof.get("mode", "single")
                files = prof.get("filenames") or []
                if mode == "all":
                    files_str = "All .Sav files"
                elif len(files) == 1:
                    files_str = format_settings_file_label(files[0])
                else:
                    files_str = f"{len(files)} selected file(s)"

                status_label = {"valid": "Ready", "expiring_soon": "Expiring Soon", "expired": "Expired"}.get(status_code, status_code)
                status_col = wx.Colour(t["ok"] if status_code == "valid" else (t["warn"] if status_code == "expiring_soon" else t["err"]))
                exp_str = format_time_remaining(prof.get("expires_at"))

                i = self.list_ctrl.InsertItem(idx, str(prof.get("name") or "Shortcut"))
                self.list_ctrl.SetItem(i, 1, str(src))
                self.list_ctrl.SetItem(i, 2, str(tgt))
                self.list_ctrl.SetItem(i, 3, files_str)
                self.list_ctrl.SetItem(i, 4, status_label)
                self.list_ctrl.SetItem(i, 5, exp_str)
                self.list_ctrl.SetItemTextColour(i, status_col)
                self.list_ctrl.SetItemBackgroundColour(i, surface)
        finally:
            self.list_ctrl.Thaw()
        self._update_details()

    def _selected_profile(self) -> Optional[Dict]:
        sel = self.list_ctrl.GetFirstSelected()
        if 0 <= sel < len(self._profiles):
            return self._profiles[sel]
        return None

    def _on_selection_changed(self, event: wx.ListEvent) -> None:
        self._update_details()
        event.Skip()

    def _update_details(self) -> None:
        t = THEMES[self.app.theme_mode]
        prof = self._selected_profile()
        has_any_expired = any(
            self.app.profiles.evaluate_status(p, self.app.store)[0] == "expired"
            for p in self._profiles
        )
        self.prune_btn.Enable(has_any_expired)
        if not prof:
            self.detail_status_lbl.SetLabel("Select a shortcut to view status.")
            self.detail_status_lbl.SetForegroundColour(wx.Colour(t["muted"]))
            self.detail_files_lbl.SetLabel("Files: -")
            self.delete_btn.Enable(False)
            self.renew_btn.Enable(False)
            self.load_btn.Enable(False)
            self.load_btn.set_highlight(False)
            return

        status_code, reason = self.app.profiles.evaluate_status(prof, self.app.store)
        color = t["ok"] if status_code == "valid" else (t["warn"] if status_code == "expiring_soon" else t["err"])
        self.detail_status_lbl.SetLabel(f"{reason} (Expires: {format_api_date(prof.get('expires_at'))})")
        self.detail_status_lbl.SetForegroundColour(wx.Colour(color))
        files = prof.get("filenames") or []
        if prof.get("mode") == "all":
            files_desc = "All device settings files"
        else:
            files_desc = ", ".join(format_settings_file_label(f) for f in files) or "None"
        self.detail_files_lbl.SetLabel(
            f"Files: {files_desc} | Backup target: {'Yes' if prof.get('backup_target', True) else 'No'}"
        )
        self.delete_btn.Enable(True)
        src_state = self.app.store.get_account_token_status(str(prof.get("source_account_id") or ""))
        tgt_state = self.app.store.get_account_token_status(str(prof.get("target_account_id") or ""))
        can_renew = src_state in ("valid", "refreshable") and tgt_state in ("valid", "refreshable")
        self.renew_btn.Enable(can_renew)
        can_load = status_code != "expired" and not self.app._busy
        self.load_btn.Enable(can_load)
        self.load_btn.set_highlight(can_load)

    def _on_load(self, _event) -> None:
        prof = self._selected_profile()
        if not prof:
            return
        status_code, reason = self.app.profiles.evaluate_status(prof, self.app.store)
        if status_code == "expired":
            with ThemedConfirmDialog(
                self, "Shortcut Expired", reason, self.app.theme_mode,
                confirm_label="OK", cancel_label="Close",
            ) as dlg:
                dlg.ShowModal()
            self.refresh_profiles()
            return
        self.app.profiles.mark_used(str(prof["id"]))
        self.app.open_sync_guide_with_profile(prof)
        self.Close()

    def _on_renew(self, _event) -> None:
        prof = self._selected_profile()
        if not prof:
            return
        src = self.app.store.get_account(str(prof.get("source_account_id") or ""))
        tgt = self.app.store.get_account(str(prof.get("target_account_id") or ""))
        if not src or not tgt:
            with ThemedConfirmDialog(
                self, "Cannot Extend Time", "Both accounts must be signed in before extending this shortcut.",
                self.app.theme_mode, confirm_label="OK", cancel_label="Close",
            ) as dlg:
                dlg.ShowModal()
            return
        ok, err = self.app.profiles.renew_profile(
            str(prof["id"]),
            ttl_days=DEFAULT_PROFILE_TTL_DAYS,
            source_refresh_expires_at=src.get("refresh_expires_at"),
            target_refresh_expires_at=tgt.get("refresh_expires_at"),
        )
        if not ok and err:
            self.app.log_status(f"⚠️ {err}")
        self.refresh_profiles()

    def _on_delete(self, _event) -> None:
        prof = self._selected_profile()
        if not prof:
            return
        with ThemedConfirmDialog(
            self,
            "Delete Preset",
            f"Delete saved preset '{prof.get('name')}'?",
            self.app.theme_mode,
            confirm_label="Delete",
            cancel_label="Cancel",
            danger=True,
        ) as dlg:
            if dlg.ShowModal() != wx.ID_YES:
                return
        self.app.profiles.delete_profile(str(prof["id"]))
        self.app._update_optional_buttons()
        self.refresh_profiles()

    def _on_prune(self, _event) -> None:
        count, err = self.app.profiles.prune_expired(self.app.store)
        if err:
            self.app.log_status(f"⚠️ {err}")
        elif count > 0:
            self.app.log_status(f"🗑️ Cleaned up {count} expired preset(s)")
        self.app._update_optional_buttons()
        self.refresh_profiles()
