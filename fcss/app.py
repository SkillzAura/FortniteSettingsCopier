"""Main application frame for FortniteSettingsCopier."""

from datetime import datetime
import os
from pathlib import Path
import threading
from typing import Callable, Dict, List, Optional, Set, Tuple
import webbrowser

import wx

from fcss import __app_name__
from fcss.cloud_storage import FortniteCloudStorage
from fcss.constants import APP_VERSION, SESSION_EXPIRED_STATUS, THEMES
from fcss.dialogs import BackupRestoreDialog, SyncProfilesDialog
from fcss.epic_auth import EpicGamesAuth
from fcss.store import AccountStore, PreferencesStore, SyncProfileStore
from fcss.sync_wizard import MainToAltSyncDialog
from fcss.theme import (
    append_log_entry,
    apply_theme,
    border_wrap,
    is_windows_dark_mode,
    make_log_font,
    rerender_colored_log,
)
from fcss.updater import (
    check_latest_release,
    download_and_replace_script,
    get_running_script_path,
    relaunch_script,
)
from fcss.utils import (
    ensure_stdio_streams,
    extract_code_from_input,
    file_matches_cloud_entry,
    format_account_label,
    format_api_date,
    format_local_time,
    format_settings_file_label,
    format_size,
    get_backups_dir,
    get_file_modified,
    hide_own_console,
    init_locale_once,
    is_auth_expired_error,
    make_backup_path,
    migrate_legacy_root_files,
    parse_log_message,
    safe_join_directory,
    sanitize_local_filename,
    scan_backups,
    write_backup_metadata,
)
from fcss.widgets import (
    FlatButton,
    ListHeaderBar,
    ThemedCard,
    ThemedCheckBox,
    ThemedChoiceDialog,
    ThemedConfirmDialog,
    UpdateAvailableDialog,
    bind_themed_text_context_menus,
    bind_themed_tooltips,
    create_app_icon,
)


class FortniteCloudApp(wx.Frame):
    """Main application window."""

    FILE_COLS = [("Filename", 420), ("Size", 110), ("Modified (Local)", 220)]

    def __init__(self):
        self._migrated_files = migrate_legacy_root_files()
        self.prefs = PreferencesStore()
        saved_w = max(900, int(self.prefs.get("window_width", 980)))
        saved_h = max(680, int(self.prefs.get("window_height", 770)))
        super().__init__(None, title=f"{__app_name__} {APP_VERSION}", size=(saved_w, saved_h))

        self.store = AccountStore()
        self.profiles = SyncProfileStore()
        self.auth = EpicGamesAuth()
        self.cloud = FortniteCloudStorage(self.auth)
        self.cloud_files: List[Dict] = []
        self._visible_files: List[Dict] = []
        self.filter_restricted: bool = bool(self.prefs.get("filter_restricted", True))
        self.auto_update: bool = bool(self.prefs.get("auto_update", True))
        self._skipped_update_tags: Set[str] = set()
        self.backup_on_upload: bool = bool(self.prefs.get("backup_on_manual_upload", True))
        self._sort_col: int = 0
        self._sort_asc: bool = True
        self._busy = False
        self._closing = False
        self._choice_account_ids: List[str] = []
        self._updating_choice = False
        self._wizard: Optional[MainToAltSyncDialog] = None
        self._backup_dlg: Optional[BackupRestoreDialog] = None
        self._profiles_dlg: Optional[SyncProfilesDialog] = None
        self._main_panel: Optional[wx.Panel] = None

        saved_theme = self.prefs.get("theme_mode")
        if saved_theme in ("dark", "light"):
            self.theme_mode: str = saved_theme
        else:
            self.theme_mode = "dark" if is_windows_dark_mode() else "light"
        self._log_history: List[Tuple[str, str, str, str]] = []

        self.SetIcon(create_app_icon(32))

        self.create_ui()
        self.SetMinSize((900, 680))
        self.Bind(wx.EVT_CLOSE, self.on_close)
        self.Bind(wx.EVT_SIZE, self._on_frame_size)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self.Centre()
        self.Show()

        wx.CallAfter(self.start_auto_load)
        if self.auto_update:
            threading.Thread(target=self._check_for_updates_worker, daemon=True).start()

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        """Keyboard shortcuts (intentionally NO Delete keybind to prevent misclicks)."""
        key = event.GetKeyCode()
        ctrl = event.ControlDown()
        if key == wx.WXK_F5 and not self._busy and self.auth.is_authenticated():
            self.on_refresh_files(None)
            return
        if ctrl and key in (ord("S"), ord("s")) and not self._busy and self.auth.is_authenticated():
            self.on_download(None)
            return
        if ctrl and key in (ord("U"), ord("u")) and not self._busy and self.auth.is_authenticated():
            self.on_upload(None)
            return
        event.Skip()

    def _on_frame_size(self, event: wx.SizeEvent) -> None:
        event.Skip()
        wx.CallAfter(self._sync_files_header_widths)

    def _sync_files_header_widths(self) -> None:
        if not self or self._closing or not hasattr(self, "files_list"):
            return
        widths = [self.files_list.GetColumnWidth(i) for i in range(len(self.FILE_COLS))]
        self.files_header.set_column_widths(widths)

    def create_ui(self) -> None:
        t = THEMES[self.theme_mode]
        panel = wx.Panel(self)
        self._main_panel = panel
        main_sizer = wx.BoxSizer(wx.VERTICAL)

        # Top header bar with Backup / Restore and Theme toggle on the top right
        header_row = wx.BoxSizer(wx.HORIZONTAL)
        description = wx.StaticText(
            panel,
            label=(
                "Copy Fortnite cloud settings between Epic accounts safely  "
                "F5 Refresh · Ctrl+S Download · Ctrl+U Upload"
            ),
        )
        self.backup_restore_btn = FlatButton(panel, "Backup / Restore", t, pad_x=12, pad_y=4)
        self.backup_restore_btn.SetToolTip(
            "View saved backups and restore if you copied to the wrong account"
        )
        self.backup_restore_btn.Bind(wx.EVT_BUTTON, self.on_open_backup_restore)

        self.theme_btn = FlatButton(
            panel,
            "Light Mode" if self.theme_mode == "dark" else "Dark Mode",
            t,
            pad_x=12,
            pad_y=4,
        )
        self.theme_btn.Bind(wx.EVT_BUTTON, self.on_toggle_theme)
        header_row.Add(description, 1, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 12)
        header_row.Add(self.backup_restore_btn, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        header_row.Add(self.theme_btn, 0, wx.ALIGN_CENTER_VERTICAL)
        main_sizer.Add(header_row, 0, wx.LEFT | wx.RIGHT | wx.TOP | wx.EXPAND, 12)

        login_card = ThemedCard(panel, "Epic Games Sign-In", t)
        login_sizer = wx.BoxSizer(wx.VERTICAL)

        login_sizer.Add(
            wx.StaticText(
                login_card.content,
                label="Signed-in accounts are saved securely on this PC so you can switch back in one click.",
            ),
            0,
            wx.BOTTOM,
            10,
        )

        # Row 1: Primary sign-in and Sync Guide actions with generous spacing
        self.login_btn = FlatButton(login_card.content, "Login with Epic (Current)", t, pad_x=12, pad_y=6)
        self.login_btn.SetToolTip("Sign in using the Epic account already open in your web browser.")
        self.login_btn.Bind(wx.EVT_BUTTON, self.on_login)

        self.switch_account_btn = FlatButton(login_card.content, "Switch Account (Browser)", t, pad_x=12, pad_y=6)
        self.switch_account_btn.SetToolTip("Open Epic Games in your browser to choose a different account.")
        self.switch_account_btn.Bind(wx.EVT_BUTTON, self.on_switch_browser_account)

        self.profiles_btn = FlatButton(login_card.content, "Saved Presets", t, pad_x=12, pad_y=6)
        self.profiles_btn.SetToolTip("Optional saved presets to repeat a copy between two accounts")
        self.profiles_btn.Bind(wx.EVT_BUTTON, self.on_open_profiles)

        self.sync_guide_btn = FlatButton(
            login_card.content,
            "Sync Guide",
            t,
            variant="accent",
            pad_x=16,
            pad_y=7,
        )
        self.sync_guide_btn.SetToolTip(
            "Step-by-step guide to copy settings from one Epic account to another"
        )
        self.sync_guide_btn.Bind(wx.EVT_BUTTON, self.on_open_sync_guide)

        login_bar = wx.BoxSizer(wx.HORIZONTAL)
        login_bar.Add(self.login_btn, 0, wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 10)
        login_bar.Add(self.switch_account_btn, 0, wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 10)
        login_bar.AddStretchSpacer(1)
        login_bar.Add(self.profiles_btn, 0, wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 10)
        login_bar.Add(self.sync_guide_btn, 0, wx.ALIGN_CENTER_VERTICAL)
        login_sizer.Add(login_bar, 0, wx.BOTTOM | wx.EXPAND, 10)

        # Row 2: Active account + clear timer + Remove Selected Account right after timer (more to the left)
        self.active_account_label = wx.StaticText(login_card.content, label="Active account: Checking session...")
        self.remove_selected_account_btn = FlatButton(
            login_card.content, "Remove Selected Account", t, pad_x=10, pad_y=4
        )
        self.remove_selected_account_btn.SetToolTip(
            "Removes the selected saved account from this app and signs it out. "
            "Your Epic account and cloud files are not deleted."
        )
        self.remove_selected_account_btn.Bind(wx.EVT_BUTTON, self.on_remove_account)

        active_row = wx.BoxSizer(wx.HORIZONTAL)
        active_row.Add(self.active_account_label, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 14)
        active_row.Add(self.remove_selected_account_btn, 0, wx.ALIGN_CENTER_VERTICAL)
        active_row.AddStretchSpacer(1)
        login_sizer.Add(active_row, 0, wx.BOTTOM | wx.EXPAND, 10)

        # Row 3: Saved accounts dropdown + Load from PC
        switch_bar = wx.BoxSizer(wx.HORIZONTAL)
        switch_label = wx.StaticText(login_card.content, label="Saved accounts:")
        self.account_choice = wx.Choice(login_card.content, size=(320, -1))
        self.account_choice.SetToolTip("Pick a saved account to switch to it immediately.")
        self.account_choice.Bind(wx.EVT_CHOICE, self.on_switch_account)

        self.load_pc_btn = FlatButton(login_card.content, "Load from PC", t, pad_x=12, pad_y=5)
        self.load_pc_btn.SetToolTip(
            "Check this PC for an already signed-in launcher session (Legendary, Rare, or Heroic). "
            "This also runs automatically once when the app starts."
        )
        self.load_pc_btn.Bind(wx.EVT_BUTTON, self.on_load_legendary)

        switch_bar.Add(switch_label, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        switch_bar.Add(self.account_choice, 1, wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 12)
        switch_bar.Add(self.load_pc_btn, 0, wx.ALIGN_CENTER_VERTICAL)
        login_sizer.Add(switch_bar, 0, wx.BOTTOM | wx.EXPAND, 10)

        # Row 4: Paste authorization code (instantly highlights Authenticate when valid!)
        auth_code_sizer = wx.BoxSizer(wx.HORIZONTAL)
        auth_code_label = wx.StaticText(login_card.content, label="Authorization Code")
        self.auth_code_input = wx.TextCtrl(
            login_card.content,
            size=(400, -1),
            style=wx.TE_PROCESS_ENTER | wx.BORDER_NONE,
        )
        self.auth_code_input.SetHint("Insert authorizationCode here")
        self.auth_code_input.Bind(wx.EVT_TEXT_ENTER, self.on_authenticate)
        self.auth_code_input.Bind(wx.EVT_TEXT, lambda _e: self._update_action_highlights())
        self.auth_code_input.SetToolTip("Copy the text in quotes after authorizationCode in your browser and paste it here")
        self.auth_btn = FlatButton(login_card.content, "Authenticate", t, pad_x=14, pad_y=5)
        self.auth_btn.SetToolTip("Sign in using the authorization code pasted in the box")
        self.auth_btn.Bind(wx.EVT_BUTTON, self.on_authenticate)
        auth_code_sizer.Add(auth_code_label, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        auth_code_sizer.Add(border_wrap(login_card.content, self.auth_code_input), 1, wx.ALIGN_CENTER_VERTICAL)
        auth_code_sizer.Add(self.auth_btn, 0, wx.LEFT | wx.ALIGN_CENTER_VERTICAL, 10)
        login_sizer.Add(auth_code_sizer, 0, wx.BOTTOM | wx.EXPAND, 5)

        self.auth_hint_lbl = wx.StaticText(
            login_card.content,
            label="After signing in through your browser, copy the text in quotes after authorizationCode and paste it above",
        )
        hint_font = self.auth_hint_lbl.GetFont()
        hint_font.SetPointSize(max(7, hint_font.GetPointSize() - 1))
        self.auth_hint_lbl.SetFont(hint_font)
        login_sizer.Add(self.auth_hint_lbl, 0)
        login_card.content.SetSizer(login_sizer)

        files_card = ThemedCard(panel, "Cloud Files", t)
        files_sizer = wx.BoxSizer(wx.VERTICAL)

        filter_sizer = wx.BoxSizer(wx.HORIZONTAL)
        self.filter_check = ThemedCheckBox(files_card.content, label="Hide restricted files")
        self.filter_check.SetToolTip(
            "When checked, restricted files are hidden and skipped by Copy All Device Settings"
        )
        self.filter_check.SetValue(self.filter_restricted)
        self.filter_check.Bind(wx.EVT_CHECKBOX, self.on_filter_toggle)
        search_lbl = wx.StaticText(files_card.content, label="Search:")
        self.search_input = wx.TextCtrl(files_card.content, size=(180, -1), style=wx.BORDER_NONE)
        self.search_input.SetToolTip("Filter the file list by name or platform")
        self.search_input.Bind(wx.EVT_TEXT, lambda _e: self._apply_file_filter_and_sort())
        filter_sizer.Add(self.filter_check, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 16)
        filter_sizer.AddStretchSpacer(1)
        filter_sizer.Add(search_lbl, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        filter_sizer.Add(border_wrap(files_card.content, self.search_input), 0, wx.ALIGN_CENTER_VERTICAL)

        list_wrap = wx.Panel(files_card.content)
        list_wrap._is_border_wrap = True  # type: ignore[attr-defined]
        list_wrap_sizer = wx.BoxSizer(wx.VERTICAL)

        self.files_header = ListHeaderBar(
            list_wrap,
            self.FILE_COLS,
            t,
            on_column_click=self._on_file_col_click,
        )
        self.files_header.set_sort_indicator(self._sort_col, self._sort_asc)
        self.files_list = wx.ListCtrl(
            list_wrap,
            style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.LC_NO_HEADER | wx.BORDER_NONE,
        )
        for idx, (label, width) in enumerate(self.FILE_COLS):
            self.files_list.InsertColumn(idx, label, width=width)
        self.files_list.Bind(wx.EVT_LIST_ITEM_SELECTED, self.on_list_select)
        self.files_list.Bind(wx.EVT_LIST_ITEM_DESELECTED, self.on_list_deselect)
        self.files_list.Bind(wx.EVT_LIST_COL_END_DRAG, lambda _e: self._sync_files_header_widths())
        self.files_list.SetToolTip(
            "Cloud files for the signed-in account. Click column headers to sort."
        )

        list_wrap_sizer.Add(self.files_header, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 1)
        list_wrap_sizer.Add(self.files_list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 1)
        list_wrap.SetSizer(list_wrap_sizer)

        self.progress_gauge = wx.Gauge(files_card.content, range=100, size=(-1, 8))
        self.progress_gauge.Hide()

        file_buttons = wx.BoxSizer(wx.HORIZONTAL)
        self.refresh_btn = FlatButton(files_card.content, "Refresh List", t, pad_x=12, pad_y=5)
        self.refresh_btn.Bind(wx.EVT_BUTTON, self.on_refresh_files)
        self.download_btn = FlatButton(files_card.content, "Download", t, pad_x=12, pad_y=5)
        self.download_btn.Bind(wx.EVT_BUTTON, self.on_download)
        self.download_all_btn = FlatButton(files_card.content, "Download All", t, pad_x=12, pad_y=5)
        self.download_all_btn.Bind(wx.EVT_BUTTON, self.on_download_all)
        self.upload_btn = FlatButton(files_card.content, "Upload File(s)", t, pad_x=12, pad_y=5)
        self.upload_btn.Bind(wx.EVT_BUTTON, self.on_upload)
        self.delete_btn = FlatButton(files_card.content, "Delete", t, variant="danger", pad_x=12, pad_y=5)
        self.delete_btn.SetToolTip("Permanently delete the selected cloud file")
        self.delete_btn.Bind(wx.EVT_BUTTON, self.on_delete)

        file_buttons.AddStretchSpacer(1)
        file_buttons.Add(self.refresh_btn, 0, wx.RIGHT, 8)
        file_buttons.Add(self.download_btn, 0, wx.RIGHT, 8)
        file_buttons.Add(self.download_all_btn, 0, wx.RIGHT, 8)
        file_buttons.Add(self.upload_btn, 0, wx.RIGHT, 8)
        file_buttons.Add(self.delete_btn, 0)

        files_sizer.Add(filter_sizer, 0, wx.BOTTOM | wx.EXPAND, 8)
        files_sizer.Add(list_wrap, 1, wx.BOTTOM | wx.EXPAND, 8)
        files_sizer.Add(self.progress_gauge, 0, wx.BOTTOM | wx.EXPAND, 8)
        files_sizer.Add(file_buttons, 0, wx.EXPAND)
        files_card.content.SetSizer(files_sizer)

        status_card = ThemedCard(panel, "Activity Log", t)
        status_sizer = wx.BoxSizer(wx.VERTICAL)
        self.status_text = wx.TextCtrl(
            status_card.content,
            size=(-1, 130),
            style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2 | wx.BORDER_NONE,
        )
        self.status_text.SetFont(make_log_font())
        self.status_text.SetToolTip("Shows sign-in status, file updates, and any error messages.")
        status_sizer.Add(border_wrap(status_card.content, self.status_text), 1, wx.EXPAND)
        status_card.content.SetSizer(status_sizer)

        # Deliberate, isolated footer row for Auto-update toggle and "Remove All Saved Accounts"
        footer_row = wx.BoxSizer(wx.HORIZONTAL)
        self.backup_hint_lbl = wx.StaticText(panel, label=f"Where backups are saved: {get_backups_dir()}")
        self.auto_update_check = ThemedCheckBox(panel, label="Auto-update")
        self.auto_update_check.SetValue(self.auto_update)
        self.auto_update_check.Bind(wx.EVT_CHECKBOX, self._on_auto_update_toggle)
        self.remove_all_accounts_btn = FlatButton(
            panel, "Remove All Saved Accounts", t, variant="danger", pad_x=10, pad_y=4
        )
        self.remove_all_accounts_btn.SetToolTip(
            "Removes every saved sign-in from this app (asks for confirmation first). "
            "Your Epic accounts and cloud files are not deleted."
        )
        self.remove_all_accounts_btn.Bind(wx.EVT_BUTTON, self.on_remove_all_accounts)
        footer_row.Add(self.backup_hint_lbl, 1, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 12)
        footer_row.Add(self.auto_update_check, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 14)
        footer_row.Add(self.remove_all_accounts_btn, 0, wx.ALIGN_CENTER_VERTICAL)

        main_sizer.Add(login_card, 0, wx.ALL | wx.EXPAND, 10)
        main_sizer.Add(files_card, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)
        main_sizer.Add(status_card, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)
        main_sizer.Add(footer_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 12)

        panel.SetSizer(main_sizer)
        panel.Layout()

        bind_themed_text_context_menus(self, lambda: self.theme_mode)
        bind_themed_tooltips(self, lambda: self.theme_mode)
        self._refresh_account_choice(selected_id=self.store.active_account_id)
        self._update_optional_buttons()
        self._update_button_states()
        self._apply_current_theme()

        if self._migrated_files:
            self.log_status(f"ℹ️ Imported existing files into config folder: {', '.join(self._migrated_files)}")
        if self.store.last_error:
            self.log_status(f"⚠️ {self.store.last_error}")
        self.log_status(f"Saved accounts file: {self.store.path}")
        self.log_status("Note: Uploading a file with the exact same name replaces that cloud file")

    def _set_progress(self, current: int, total: int) -> None:
        if total <= 0:
            self.progress_gauge.Hide()
        else:
            self.progress_gauge.SetRange(total)
            self.progress_gauge.SetValue(min(current, total))
            self.progress_gauge.Show()
        if self._main_panel is not None:
            self._main_panel.Layout()
        self._notify_wizard("progress", {"current": current, "total": total})

    def _apply_current_theme(self) -> None:
        t = THEMES[self.theme_mode]
        apply_theme(self, self.theme_mode)
        self.theme_btn.SetLabel("Light Mode" if self.theme_mode == "dark" else "Dark Mode")
        self.backup_hint_lbl.SetForegroundColour(wx.Colour(t["muted"]))
        self.auth_hint_lbl.SetForegroundColour(wx.Colour(t["muted"]))
        rerender_colored_log(self.status_text, self._log_history, self.theme_mode)
        if self._main_panel is not None:
            self._main_panel.Layout()

    def on_toggle_theme(self, _event) -> None:
        self.theme_mode = "light" if self.theme_mode == "dark" else "dark"
        self.prefs.set("theme_mode", self.theme_mode)
        self._apply_current_theme()
        for dlg in (self._wizard, self._backup_dlg, self._profiles_dlg):
            if dlg is not None and not self._closing:
                try:
                    dlg.apply_theme_mode(self.theme_mode)
                except RuntimeError:
                    pass

    def _update_optional_buttons(self) -> None:
        """Only show Backup / Restore and Saved Presets when backups or presets exist in config/."""
        has_backups = bool(scan_backups())
        has_presets = bool(self.profiles.list_profiles())
        self.backup_restore_btn.Show(has_backups)
        self.profiles_btn.Show(has_presets)
        if self._wizard is not None:
            try:
                self._wizard.backup_restore_btn.Show(has_backups)
                self._wizard._root_panel.Layout()
            except RuntimeError:
                pass
        if self._main_panel is not None:
            self._main_panel.Layout()

    def _on_auto_update_toggle(self, _event) -> None:
        self.auto_update = bool(self.auto_update_check.GetValue())
        self.prefs.set("auto_update", self.auto_update)

    def _check_for_updates_worker(self) -> None:
        update_info = check_latest_release(current_version=APP_VERSION)
        if not update_info:
            return
        self._call_ui(self._prompt_update_if_needed, update_info)

    def _prompt_update_if_needed(self, update_info: Dict) -> None:
        if self._closing:
            return
        tag = str(update_info.get("tag_name") or "").strip()
        if not tag or tag in self._skipped_update_tags:
            return
        has_asset = bool(update_info.get("asset_kind") and update_info.get("asset_url"))
        with UpdateAvailableDialog(
            self,
            current_version=APP_VERSION,
            latest_tag=tag,
            has_asset=has_asset,
            mode=self.theme_mode,
        ) as dlg:
            action = dlg.ShowModal()

        if action == UpdateAvailableDialog.ACTION_OPEN_PAGE:
            webbrowser.open(str(update_info.get("html_url")))
            return
        if action == UpdateAvailableDialog.ACTION_SKIP:
            self._skipped_update_tags.add(tag)
            return
        if action == UpdateAvailableDialog.ACTION_UPDATE and has_asset:
            target = get_running_script_path()
            if target is None:
                webbrowser.open(str(update_info.get("html_url")))
                return
            self.log_status(f"🔄 Downloading update {tag}...")
            self._set_busy(True)
            threading.Thread(
                target=self._do_apply_update,
                args=(str(update_info["asset_kind"]), str(update_info["asset_url"]), target, tag),
                daemon=True,
            ).start()

    def _do_apply_update(self, asset_kind: str, asset_url: str, target: Path, tag: str) -> None:
        ok, msg = download_and_replace_script(asset_kind, asset_url, target)
        self._call_ui(self._after_apply_update, ok, msg, target, tag)

    def _after_apply_update(self, ok: bool, msg: str, target: Path, tag: str) -> None:
        self._set_busy(False)
        if not ok:
            self.log_status(f"❌ Update to {tag} failed: {msg}")
            return
        try:
            relaunch_script(target)
        except Exception as err:
            self.log_status(f"⚠️ Updated to {tag}, please relaunch manually ({err})")
            return
        self.Close()

    def _on_backup_upload_toggle(self, _event) -> None:
        pass

    def _call_ui(self, func, *args) -> None:
        if self._closing:
            return
        try:
            wx.CallAfter(self._run_ui_callback, func, args)
        except RuntimeError:
            pass

    def _run_ui_callback(self, func, args) -> None:
        if not self or self._closing:
            return
        func(*args)

    def _notify_wizard(self, kind: str, payload: Optional[Dict] = None) -> None:
        if self._wizard is not None and not self._closing:
            try:
                self._wizard.on_app_event(kind, payload)
            except RuntimeError:
                pass

    def _on_wizard_closed(self) -> None:
        self._wizard = None

    def on_open_sync_guide(self, _event) -> None:
        if self._wizard is not None:
            self._wizard.Raise()
            return
        self._wizard = MainToAltSyncDialog(self)
        self._wizard.Show()

    def open_sync_guide_with_profile(self, profile: Dict) -> None:
        if self._wizard is not None:
            try:
                self._wizard.Destroy()
            except RuntimeError:
                pass
            self._wizard = None
        self._wizard = MainToAltSyncDialog(self, initial_profile=profile)
        self._wizard.Show()

    def on_open_backup_restore(self, _event) -> None:
        if self._backup_dlg is not None:
            try:
                if self._backup_dlg.IsShown():
                    self._backup_dlg.refresh_backups()
                    self._backup_dlg.Raise()
                    return
                self._backup_dlg.Destroy()
            except RuntimeError:
                pass
            self._backup_dlg = None
        self._backup_dlg = BackupRestoreDialog(self)
        self._backup_dlg.Show()

    def on_open_profiles(self, _event) -> None:
        if self._profiles_dlg is not None:
            try:
                if self._profiles_dlg.IsShown():
                    self._profiles_dlg.refresh_profiles()
                    self._profiles_dlg.Raise()
                    return
                self._profiles_dlg.Destroy()
            except RuntimeError:
                pass
            self._profiles_dlg = None
        self._profiles_dlg = SyncProfilesDialog(self)
        self._profiles_dlg.Show()

    def _refresh_account_choice(self, selected_id: Optional[str] = None) -> None:
        self._updating_choice = True
        try:
            accounts = self.store.list_accounts()
            self.account_choice.Clear()
            self._choice_account_ids = []

            if not accounts:
                self.account_choice.Append("(No saved accounts yet)")
                self.account_choice.SetSelection(0)
                return

            selected_idx = wx.NOT_FOUND
            for idx, entry in enumerate(accounts):
                acc_id = entry.get("account_id") or ""
                label = format_account_label(acc_id, entry.get("display_name"))
                self.account_choice.Append(label)
                self._choice_account_ids.append(acc_id)
                if selected_id and acc_id == selected_id:
                    selected_idx = idx

            self.account_choice.SetSelection(selected_idx if selected_idx != wx.NOT_FOUND else wx.NOT_FOUND)
        finally:
            self._updating_choice = False

    def _get_selected_choice_account_id(self) -> Optional[str]:
        idx = self.account_choice.GetSelection()
        if 0 <= idx < len(self._choice_account_ids):
            return self._choice_account_ids[idx]
        return None

    def _set_active_label(self, text: str) -> None:
        self.active_account_label.SetLabel(f"Active account: {text}")
        if self._main_panel is not None:
            self._main_panel.Layout()
        else:
            self.active_account_label.GetParent().Layout()

    def _update_action_highlights(self) -> None:
        can_act = not self._busy
        authed = self.auth.is_authenticated()
        code_ready = extract_code_from_input(self.auth_code_input.GetValue()) is not None
        self.auth_btn.set_highlight(can_act and code_ready)
        self.login_btn.set_highlight(can_act and (not authed) and (not code_ready))
        self.sync_guide_btn.set_highlight(authed and (not code_ready))

    def _update_button_states(self) -> None:
        authed = self.auth.is_authenticated()
        selected = self.files_list.GetFirstSelected()
        has_valid_selection = 0 <= selected < len(self._visible_files)
        has_saved_accounts = bool(self._choice_account_ids)
        active_id = self.auth.get_credentials()[1]
        selected_account_id = self._get_selected_choice_account_id()
        has_removable_account = bool(
            (selected_account_id and self.store.get_account(selected_account_id))
            or (active_id and self.store.get_account(active_id))
        )
        can_act = not self._busy

        self.login_btn.Enable(can_act)
        self.switch_account_btn.Enable(can_act)
        self.profiles_btn.Enable(True)
        self.sync_guide_btn.Enable(True)
        self.backup_restore_btn.Enable(True)
        self.auth_btn.Enable(can_act)
        self.load_pc_btn.Enable(can_act)
        self.account_choice.Enable(can_act and has_saved_accounts)
        self.remove_selected_account_btn.Enable(can_act and has_removable_account)
        self.remove_all_accounts_btn.Enable(can_act and has_saved_accounts)
        self.filter_check.Enable(can_act)
        self.refresh_btn.Enable(can_act and authed)
        self.upload_btn.Enable(can_act and authed)
        self.download_all_btn.Enable(can_act and authed and bool(self._visible_files))
        self.download_btn.Enable(can_act and authed and has_valid_selection)
        self.delete_btn.Enable(can_act and authed and has_valid_selection)
        self._update_action_highlights()

        if self._backup_dlg is not None:
            try:
                self._backup_dlg._update_buttons()
            except RuntimeError:
                self._backup_dlg = None

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._update_button_states()
        self._notify_wizard("busy_changed", {"busy": busy})

    def _run_cloud_with_silent_refresh(self, fn: Callable):
        """Run a cloud call; on HTTP 401 attempt one silent refresh and retry once."""
        result = fn()
        success = bool(result[0])
        message = str(result[1])
        if not success and is_auth_expired_error(message):
            refreshed, _ = self.auth.try_refresh_current_session()
            if refreshed:
                self._persist_current_session()
                self._call_ui(self.log_status, "ℹ️ Session refreshed automatically, retrying")
                return fn()
        return result

    @staticmethod
    def _is_network_failure(message: str) -> bool:
        """Return True if an auth error looks like a temporary network outage rather than token expiry."""
        lower = (message or "").lower()
        return any(tok in lower for tok in ("network error", "timed out", "timeout", "connection", "dns"))

    def _remove_expired_account(self, account_id: Optional[str]) -> Optional[str]:
        """Remove an expired account from disk store and return its display label."""
        if not account_id:
            return None
        removed, _ = self.store.remove_account(account_id)
        if removed:
            return format_account_label(account_id, removed.get("display_name"))
        return None

    def _refresh_account_views(self, selected_id: Optional[str] = None) -> None:
        """Keep main dropdown, Sync Guide dropdowns, and Saved Presets in sync after removals."""
        self._refresh_account_choice(selected_id=selected_id)
        self._notify_wizard("accounts_changed")
        if self._profiles_dlg is not None:
            try:
                self._profiles_dlg.refresh_profiles()
            except RuntimeError:
                self._profiles_dlg = None

    def _handle_mid_session_expiry(self) -> None:
        expired_id = self.auth.get_credentials()[1]
        self.auth.clear_session()
        removed_label = self._remove_expired_account(expired_id)
        if removed_label:
            self.log_status(f"🗑️ Removed expired account: {removed_label}")
        self.cloud_files = []
        self.update_files_list([])
        self._set_active_label(SESSION_EXPIRED_STATUS)
        self._refresh_account_views(selected_id=None)
        self._notify_wizard("session_expired")

    def _persist_current_session(self) -> None:
        snap = self.auth.get_session_snapshot()
        account_id = snap.get("account_id")
        if not account_id:
            return
        ok, err = self.store.upsert_account(
            account_id=account_id,
            display_name=snap.get("display_name"),
            access_token=snap.get("access_token"),
            refresh_token=snap.get("refresh_token"),
            make_active=True,
            expires_at=snap.get("expires_at"),
            refresh_expires_at=snap.get("refresh_expires_at"),
        )
        if not ok and err:
            self._call_ui(self.log_status, f"⚠️ {err}")

    def log_status(self, message: str) -> None:
        timestamp = format_local_time()
        tag, level, body = parse_log_message(message)
        append_log_entry(self._log_history, self.status_text, timestamp, tag, level, body, self.theme_mode)

    def on_close(self, event) -> None:
        self._closing = True
        try:
            w, h = self.GetSize()
            if w >= 900 and h >= 680:
                self.prefs.update(window_width=int(w), window_height=int(h))
        except Exception:
            pass
        for dlg in (self._wizard, self._backup_dlg, self._profiles_dlg):
            if dlg is not None:
                try:
                    dlg.Destroy()
                except RuntimeError:
                    pass
        self._wizard = None
        self._backup_dlg = None
        self._profiles_dlg = None
        self.auth.close()
        self.cloud.close()
        event.Skip()

    # ── Authentication & Account Management ──────────────────────────────────

    def start_auto_load(self) -> None:
        if self._closing or self._busy:
            return
        active_record = self.store.get_active_account()
        self.log_status("🔄 Checking for an active account on this PC...")
        self._set_active_label("Checking session...")
        self._set_busy(True)
        threading.Thread(target=self.do_auto_load, args=(active_record,), daemon=True).start()

    def do_auto_load(self, active_record: Optional[Dict[str, Optional[str]]]) -> None:
        notes: List[str] = []
        removed_expired: List[str] = []
        active_id = active_record.get("account_id") if active_record else None
        activated = False
        activated_msg = ""
        activated_updated = False

        # Validate active account first
        if active_record is not None and active_id:
            try:
                ok, msg, updated = self.auth.restore_saved_account(active_record)
                if ok:
                    activated = True
                    activated_msg = msg
                    activated_updated = updated
                else:
                    notes.append(msg)
                    if not self._is_network_failure(msg):
                        lbl = self._remove_expired_account(active_id)
                        if lbl:
                            removed_expired.append(lbl)
            except Exception as err:
                notes.append(f"Saved session check failed: {err}")

        # Validate any other saved accounts so expired entries from old accounts.json are removed too
        checker = EpicGamesAuth(timeout=self.auth.timeout)
        try:
            for rec in self.store.list_accounts():
                rec_id = rec.get("account_id")
                if not rec_id or rec_id == active_id:
                    continue
                ok, msg, updated = checker.restore_saved_account(rec)
                if ok:
                    if updated:
                        snap = checker.get_session_snapshot()
                        self.store.upsert_account(
                            account_id=rec_id,
                            display_name=snap.get("display_name"),
                            access_token=snap.get("access_token"),
                            refresh_token=snap.get("refresh_token"),
                            make_active=False,
                            expires_at=snap.get("expires_at"),
                            refresh_expires_at=snap.get("refresh_expires_at"),
                        )
                    if not activated:
                        self.auth.load_session(
                            account_id=rec_id,
                            access_token=checker.access_token or "",
                            refresh_token=checker.refresh_token,
                            display_name=checker.display_name,
                            expires_at=checker.expires_at,
                            refresh_expires_at=checker.refresh_expires_at,
                        )
                        activated = True
                        activated_msg = msg
                        activated_updated = False
                        active_id = rec_id
                elif not self._is_network_failure(msg):
                    lbl = self._remove_expired_account(rec_id)
                    if lbl:
                        removed_expired.append(lbl)
        finally:
            checker.close()

        if activated:
            if removed_expired:
                self._call_ui(
                    self.log_status,
                    f"🗑️ Removed {len(removed_expired)} expired account(s): {', '.join(removed_expired)}",
                )
            self._call_ui(self.after_account_activated, True, activated_msg, activated_updated, active_id)
            return

        try:
            ok_pc, msg_pc, status_kind = self.auth.import_from_pc()
            if ok_pc:
                if removed_expired:
                    self._call_ui(
                        self.log_status,
                        f"🗑️ Removed {len(removed_expired)} expired account(s): {', '.join(removed_expired)}",
                    )
                self._call_ui(self.after_account_activated, True, msg_pc, True, None)
                return
            if status_kind != "missing":
                notes.append(msg_pc)
        except Exception as err:
            notes.append(f"PC session check failed: {err}")

        self._call_ui(self.after_auto_load_failed, notes, active_record, removed_expired)

    def after_auto_load_failed(
        self,
        notes: List[str],
        active_record: Optional[Dict[str, Optional[str]]],
        removed_expired: Optional[List[str]] = None,
    ) -> None:
        self.auth.clear_session()
        removed = removed_expired or []
        if removed:
            self.log_status(f"🗑️ Removed {len(removed)} expired account(s): {', '.join(removed)}")
        for note in notes:
            self.log_status(f"⚠️ {note}")
        if not notes and not removed:
            if not self.store.has_accounts():
                self.log_status(
                    "No saved accounts yet. Click 'Login with Epic (Current)' or open the Sync Guide"
                )
            else:
                self.log_status(
                    "No active session found. Pick a saved account or click 'Switch Account (Browser)'"
                )

        # Show "Account login expired" if accounts expired/were removed; otherwise "Not signed in"
        if removed or self.store.has_accounts():
            self._set_active_label(SESSION_EXPIRED_STATUS)
            self._notify_wizard("session_expired")
        else:
            self._set_active_label("Not signed in")
        self._refresh_account_views(selected_id=None)
        self.cloud_files = []
        self.update_files_list([])
        self._set_busy(False)

    def after_account_activated(
        self,
        success: bool,
        message: str,
        persist: bool,
        fallback_account_id: Optional[str],
    ) -> None:
        if success:
            self.log_status(f"✅ {message}")
            if persist:
                self._persist_current_session()
            else:
                snap = self.auth.get_session_snapshot()
                if snap.get("account_id"):
                    self.store.set_active(snap["account_id"])
            snap = self.auth.get_session_snapshot()
            label = format_account_label(snap.get("account_id"), snap.get("display_name"))
            self._set_active_label(label)
            self._refresh_account_views(selected_id=snap.get("account_id"))
            self.cloud_files = []
            self.update_files_list([])
            self._set_busy(False)
            self._notify_wizard("auth_succeeded", {"account_id": snap.get("account_id")})
            self.on_refresh_files(None)
        else:
            self.log_status(f"❌ {message}")
            self.auth.clear_session()
            removed_label = None
            if fallback_account_id and not self._is_network_failure(message):
                removed_label = self._remove_expired_account(fallback_account_id)
                if removed_label:
                    self.log_status(f"🗑️ Removed expired account: {removed_label}")
            self.cloud_files = []
            self.update_files_list([])
            self._set_active_label(SESSION_EXPIRED_STATUS)
            self._refresh_account_views(
                selected_id=None if removed_label else (fallback_account_id if fallback_account_id else self.store.active_account_id)
            )
            self._set_busy(False)
            self._notify_wizard("auth_failed", {"message": message})

    def switch_to_saved_account_by_id(self, account_id: str) -> None:
        if self._busy or not account_id:
            return
        record = self.store.get_account(account_id)
        if not record:
            self.log_status("❌ Selected account could not be found in saved accounts.")
            self._notify_wizard("auth_failed", {"message": "Selected account not found."})
            return

        label = format_account_label(account_id, record.get("display_name"))
        self.log_status(f"🔄 Switching to {label}...")
        self._set_active_label(f"Switching to {label}...")
        self._set_busy(True)
        threading.Thread(target=self.do_switch_account, args=(record,), daemon=True).start()

    def on_switch_account(self, _event) -> None:
        if self._updating_choice or self._busy:
            return
        account_id = self._get_selected_choice_account_id()
        if not account_id:
            return
        if self.auth.get_credentials()[1] == account_id and self.auth.is_authenticated():
            return
        self.switch_to_saved_account_by_id(account_id)

    def do_switch_account(self, record: Dict[str, Optional[str]]) -> None:
        try:
            ok, msg, updated = self.auth.restore_saved_account(record)
        except Exception as err:
            ok, msg, updated = False, f"Failed to restore saved session: {err}", False
        self._call_ui(self.after_account_activated, ok, msg, updated, record.get("account_id"))

    def on_load_legendary(self, _event) -> None:
        if self._busy:
            return
        self.log_status("🔄 Checking this PC for an active launcher session (read-only)...")
        self._set_busy(True)
        threading.Thread(target=self.do_load_legendary, daemon=True).start()

    def do_load_legendary(self) -> None:
        try:
            ok, msg, _ = self.auth.import_from_pc()
        except Exception as err:
            ok, msg = False, f"PC session check failed: {err}"
        if ok:
            self._call_ui(self.after_account_activated, True, msg, True, None)
        else:
            self._call_ui(self.after_load_legendary_failed, msg)

    def after_load_legendary_failed(self, message: str) -> None:
        self.log_status(f"⚠️ {message}")
        self._set_busy(False)

    # PRESERVED exact on_remove_account mechanism per user requirement
    def on_remove_account(self, event) -> None:
        if self._busy:
            return
        account_id = self._get_selected_choice_account_id() or self.auth.get_credentials()[1]
        if not account_id:
            self.log_status("❌ Select a saved account to remove.")
            return
        record = self.store.get_account(account_id)
        if not record:
            return
        label = format_account_label(account_id, record.get("display_name"))

        with wx.MessageDialog(
            self,
            f"Remove '{label}' from this app and revoke its saved session?\n"
            "This does not delete the Epic account or its cloud files.",
            "Confirm Account Removal",
            wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION,
        ) as dlg:
            if dlg.ShowModal() != wx.ID_YES:
                return

        self.log_status(f"🗑️ Removing saved account {label}...")
        self._set_busy(True)
        threading.Thread(target=self.do_remove_account, args=(account_id,), daemon=True).start()

    def do_remove_account(self, account_id: str) -> None:
        removed, save_err = self.store.remove_account(account_id)
        token_to_revoke = removed.get("access_token") if removed else None
        if self.auth.get_credentials()[1] == account_id:
            current_token = self.auth.get_credentials()[0]
            self.auth.clear_session()
            token_to_revoke = token_to_revoke or current_token
        if token_to_revoke:
            self.auth.revoke_token(token_to_revoke)
        self._call_ui(self.after_remove_account, account_id, removed, save_err)

    def after_remove_account(
        self,
        account_id: str,
        removed: Optional[Dict[str, Optional[str]]],
        save_err: Optional[str],
    ) -> None:
        if save_err:
            self.log_status(f"⚠️ {save_err}")
        label = format_account_label(account_id, removed.get("display_name") if removed else None)
        self.log_status(f"✅ Removed {label} from saved accounts.")

        if not self.auth.is_authenticated():
            self._set_active_label("Not signed in")
            self.cloud_files = []
            self.update_files_list([])

        self._refresh_account_choice(selected_id=self.auth.get_credentials()[1])
        self._set_busy(False)

    def on_remove_all_accounts(self, _event) -> None:
        if self._busy or not self.store.has_accounts():
            return
        with ThemedConfirmDialog(
            self,
            title="Remove All Saved Accounts",
            message=(
                "Remove every saved account from this app and sign them out?\n\n"
                "Your Epic accounts and cloud settings files will NOT be deleted."
            ),
            mode=self.theme_mode,
            confirm_label="Remove All",
            cancel_label="Cancel",
            danger=True,
        ) as dlg:
            if dlg.ShowModal() != wx.ID_YES:
                return

        self.log_status("🗑️ Removing all saved accounts...")
        self._set_busy(True)
        threading.Thread(target=self.do_remove_all_accounts, daemon=True).start()

    def do_remove_all_accounts(self) -> None:
        removed, save_err = self.store.remove_all_accounts()
        active_token, active_id = self.auth.get_credentials()
        removed_ids = {record.get("account_id") for record in removed}
        if active_id in removed_ids:
            self.auth.clear_session()

        tokens = {record.get("access_token") for record in removed if record.get("access_token")}
        if active_id in removed_ids and active_token:
            tokens.add(active_token)
        self.auth.revoke_tokens_parallel(t for t in tokens if t)

        self._call_ui(self.after_remove_all_accounts, len(removed), save_err, active_id in removed_ids)

    def after_remove_all_accounts(
        self,
        removed_count: int,
        save_err: Optional[str],
        active_removed: bool,
    ) -> None:
        if save_err:
            self.log_status(f"⚠️ {save_err}")
        self.log_status(f"✅ Removed {removed_count} saved account(s) from this app.")
        if active_removed:
            self._set_active_label("Not signed in")
            self.cloud_files = []
            self.update_files_list([])
        self._refresh_account_choice(selected_id=self.auth.get_credentials()[1])
        self._set_busy(False)

    def on_login(self, _event) -> None:
        url = self.auth.get_authorization_url(mode="login")
        self.log_status("Opening Epic Games sign-in page...")
        webbrowser.open(url)

    def on_switch_browser_account(self, _event) -> None:
        url = self.auth.get_authorization_url(mode="switch_account")
        self.log_status("Opening Epic Games account switcher...")
        webbrowser.open(url)

    def on_filter_toggle(self, _event) -> None:
        self.filter_restricted = self.filter_check.GetValue()
        self.prefs.set("filter_restricted", self.filter_restricted)
        self.log_status(f"{'Hiding' if self.filter_restricted else 'Showing'} restricted files.")
        if self.auth.is_authenticated() and not self._busy:
            self.on_refresh_files(None)

    def authenticate_with_raw_input(self, url_or_code: str) -> bool:
        if self._busy:
            return False
        auth_code = extract_code_from_input(url_or_code)
        if not auth_code:
            self.log_status("❌ No sign-in code found. Paste the link, code, or text from your browser.")
            return False

        masked = f"{auth_code[:6]}...{auth_code[-4:]}" if len(auth_code) > 10 else "***"
        self.log_status(f"🔑 Sign-in code found: {masked}")
        self.log_status("🔄 Signing in to Epic Games...")

        self._set_busy(True)
        threading.Thread(target=self.do_authenticate, args=(auth_code,), daemon=True).start()
        return True

    def on_authenticate(self, _event) -> None:
        self.authenticate_with_raw_input(self.auth_code_input.GetValue().strip())

    def do_authenticate(self, auth_code: str) -> None:
        # Single-use authorization code: NEVER auto-retry
        try:
            success, message = self.auth.exchange_code_login(auth_code)
        except Exception as err:
            success, message = False, f"Unexpected error during sign-in: {err}"
        self._call_ui(self.after_authenticate, success, message)

    def after_authenticate(self, success: bool, message: str) -> None:
        self.log_status(message if success else f"❌ {message}")
        if success:
            self.auth_code_input.Clear()
            self._persist_current_session()
            snap = self.auth.get_session_snapshot()
            self._set_active_label(format_account_label(snap.get("account_id"), snap.get("display_name")))
            self._refresh_account_choice(selected_id=snap.get("account_id"))
            self.cloud_files = []
            self.update_files_list([])
            self._set_busy(False)
            self._notify_wizard("auth_succeeded", {"account_id": snap.get("account_id")})
            self.on_refresh_files(None)
        else:
            self._set_busy(False)
            self._notify_wizard("auth_failed", {"message": message})

    # ── Sync Guide Workers ───────────────────────────────────────────────────

    def start_wizard_bulk_download(
        self,
        source_account_id: str,
        filenames: List[str],
        source_hint: str,
        batch_kind: str = "all",
        allow_restricted: bool = False,
        backups_root: Optional[Path] = None,
    ) -> None:
        if self._busy:
            return
        self._set_busy(True)
        self._set_progress(0, len(filenames))
        threading.Thread(
            target=self._do_wizard_bulk_download,
            args=(source_account_id, list(filenames), source_hint, batch_kind, allow_restricted, backups_root),
            daemon=True,
        ).start()

    def _do_wizard_bulk_download(
        self,
        source_account_id: str,
        filenames: List[str],
        source_hint: str,
        batch_kind: str,
        allow_restricted: bool,
        backups_root: Optional[Path],
    ) -> None:
        snap = self.auth.get_session_snapshot()
        if snap.get("account_id") != source_account_id:
            self._call_ui(
                self._after_wizard_bulk_download,
                False,
                "Wrong account active. Switch back to the source account and try again.",
                [],
                batch_kind,
            )
            return

        eligible = sorted(
            {
                fn for fn in filenames
                if fn.lower().endswith(".sav")
                and self.cloud.is_file_allowed(fn, allow_restricted=allow_restricted)
            },
            key=str.lower,
        )
        if not eligible:
            self._call_ui(self._after_wizard_bulk_download, False, "No settings files available to copy.", [], batch_kind)
            return

        root_dir = backups_root if backups_root is not None else get_backups_dir()
        folder_tag = "all_settings" if batch_kind == "all" else "selected_settings"
        folder_name = f"{sanitize_local_filename(source_hint, fallback='source')}_{folder_tag}_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        staging_dir = root_dir / folder_name
        try:
            staging_dir.mkdir(parents=True, exist_ok=False)
        except OSError as err:
            self._call_ui(
                self._after_wizard_bulk_download,
                False,
                f"Could not create backup folder: {err}",
                [],
                batch_kind,
            )
            return

        staged: List[Tuple[str, str]] = []
        failures: List[str] = []
        total = len(eligible)
        for idx, filename in enumerate(eligible, start=1):
            self._call_ui(self._set_progress, idx, total)
            try:
                save_path = safe_join_directory(str(staging_dir), filename)
            except ValueError as err:
                failures.append(f"{filename}: {err}")
                continue
            success, message = self._run_cloud_with_silent_refresh(
                lambda fn=filename, sp=str(save_path): self.cloud.download_file(
                    fn, sp, allow_restricted=allow_restricted
                )
            )
            if success:
                staged.append((str(save_path), filename))
                write_backup_metadata(
                    save_path,
                    filename=filename,
                    target_account_id=snap.get("account_id"),
                    target_display_name=snap.get("display_name"),
                    backup_reason="source_snapshot",
                )
            else:
                failures.append(f"{filename}: {message}")
                if is_auth_expired_error(message):
                    break

        if failures:
            details = "; ".join(failures[:3])
            if len(failures) > 3:
                details += f"; and {len(failures) - 3} more"
            for staged_path, _ in staged:
                try:
                    Path(staged_path).unlink(missing_ok=True)
                except OSError:
                    pass
            try:
                (staging_dir / "backup_meta.json").unlink(missing_ok=True)
                staging_dir.rmdir()
            except OSError:
                pass
            self._call_ui(
                self._after_wizard_bulk_download,
                False,
                f"Could not prepare all files. Nothing was copied. {details}",
                [],
                batch_kind,
            )
            return

        self._call_ui(
            self._after_wizard_bulk_download,
            True,
            f"Prepared {len(staged)} settings file(s) from {source_hint}.",
            staged,
            batch_kind,
        )

    def _after_wizard_bulk_download(
        self,
        success: bool,
        message: str,
        staged_files: List[Tuple[str, str]],
        batch_kind: str,
    ) -> None:
        self._set_progress(0, 0)
        self.log_status(f"✅ [Sync Guide] {message}" if success else f"❌ [Sync Guide] {message}")
        if not success and is_auth_expired_error(message):
            self._handle_mid_session_expiry()
        self._set_busy(False)
        self._notify_wizard(
            "wizard_bulk_download_done",
            {"success": success, "message": message, "files": staged_files, "batch_kind": batch_kind},
        )

    def start_wizard_sync_upload(
        self,
        main_account_id: str,
        alt_account_id: str,
        alt_hint: str,
        local_path: Optional[str],
        local_filename: str,
        alt_existing_name: Optional[str],
        backup_alt: bool,
        bulk_files: Optional[List[Tuple[str, str]]] = None,
        source_label: str = "Source account",
        target_label: str = "Target account",
        source_display_name: Optional[str] = None,
        target_display_name: Optional[str] = None,
        skip_identical: bool = True,
        allow_restricted: bool = False,
        backups_root: Optional[Path] = None,
    ) -> None:
        if self._busy:
            return
        self._set_busy(True)
        threading.Thread(
            target=self._do_wizard_sync_upload,
            args=(
                main_account_id,
                alt_account_id,
                alt_hint,
                local_path,
                local_filename,
                alt_existing_name,
                backup_alt,
                list(bulk_files or []),
                source_label,
                target_label,
                source_display_name,
                target_display_name,
                skip_identical,
                allow_restricted,
                backups_root,
            ),
            daemon=True,
        ).start()

    def _make_backup_file(self, root_dir: Path, account_hint: str, filename: str, suffix: str) -> Path:
        base = make_backup_path(account_hint, filename, suffix=suffix)
        return root_dir / base.parent.name / base.name

    def _do_wizard_sync_upload(
        self,
        main_account_id: str,
        alt_account_id: str,
        alt_hint: str,
        local_path: Optional[str],
        local_filename: str,
        alt_existing_name: Optional[str],
        backup_alt: bool,
        bulk_files: List[Tuple[str, str]],
        source_label: str,
        target_label: str,
        source_display_name: Optional[str],
        target_display_name: Optional[str],
        skip_identical: bool,
        allow_restricted: bool,
        backups_root: Optional[Path],
    ) -> None:
        _, current_id = self.auth.get_credentials()
        if not current_id or current_id != alt_account_id or current_id == main_account_id:
            self._call_ui(
                self._after_wizard_sync_upload,
                False,
                "Wrong account active. Copy stopped to protect your source account.",
                None,
                local_filename,
            )
            return

        root_dir = backups_root if backups_root is not None else get_backups_dir()
        if bulk_files:
            self._do_wizard_bulk_sync_upload(
                main_account_id,
                alt_account_id,
                alt_hint,
                bulk_files,
                backup_alt,
                source_label,
                target_label,
                source_display_name,
                target_display_name,
                skip_identical,
                allow_restricted,
                root_dir,
            )
            return

        if not local_path:
            self._call_ui(self._after_wizard_sync_upload, False, "File path is missing.", None, local_filename)
            return

        detected_alt_exact: Optional[str] = alt_existing_name
        detected_entry: Optional[Dict] = None
        existing_filenames = None
        list_ok, list_msg, all_files = self._run_cloud_with_silent_refresh(
            lambda: self.cloud.list_files(filter_restricted=False)
        )
        if not list_ok:
            if is_auth_expired_error(list_msg):
                self._call_ui(self._after_wizard_sync_upload, False, list_msg, None, local_filename)
                return
            if backup_alt:
                self._call_ui(
                    self._after_wizard_sync_upload,
                    False,
                    f"Could not check target files before backup. Nothing was changed. {list_msg}",
                    None,
                    local_filename,
                )
                return
            self._call_ui(self.log_status, f"⚠️ Could not check target files ({list_msg}). Continuing without backup.")
        else:
            existing_filenames = {
                str(f.get("uniqueFilename", "")).lower() for f in all_files if f.get("uniqueFilename")
            }
            detected_entry = next(
                (fi for fi in all_files if str(fi.get("uniqueFilename", "")).lower() == local_filename.lower()),
                None,
            )
            if detected_entry and detected_entry.get("uniqueFilename"):
                detected_alt_exact = str(detected_entry["uniqueFilename"])

        target_name = (
            detected_alt_exact
            if detected_alt_exact and detected_alt_exact.lower() == local_filename.lower()
            else local_filename
        )

        if skip_identical and detected_entry and file_matches_cloud_entry(local_path, detected_entry) is True:
            self._call_ui(
                self._after_wizard_sync_upload,
                True,
                f"Skipped {target_name}: already the same on {target_label}.",
                None,
                target_name,
                True,
            )
            return

        backup_path_str: Optional[str] = None
        if backup_alt and detected_alt_exact:
            backup_path = self._make_backup_file(root_dir, alt_hint, detected_alt_exact, "_before_sync")
            b_ok, b_msg = self._run_cloud_with_silent_refresh(
                lambda: self.cloud.download_file(detected_alt_exact, str(backup_path), allow_restricted=allow_restricted)
            )
            if not b_ok:
                self._call_ui(
                    self._after_wizard_sync_upload,
                    False,
                    f"Target backup failed. Nothing was changed. ({b_msg})",
                    None,
                    target_name,
                )
                return
            write_backup_metadata(
                backup_path,
                filename=detected_alt_exact,
                target_account_id=alt_account_id,
                target_display_name=target_display_name,
                source_account_id=main_account_id,
                source_display_name=source_display_name,
                backup_reason="before_sync",
            )
            backup_path_str = str(backup_path)
            self._call_ui(self.log_status, f"💾 Backed up target's {detected_alt_exact} to: {backup_path_str}")

        u_ok, u_msg = self._run_cloud_with_silent_refresh(
            lambda: self.cloud.upload_file(
                local_path, target_name, existing_filenames=existing_filenames, allow_restricted=allow_restricted
            )
        )
        if u_ok:
            result_message = f"Copied {target_name} from {source_label} to {target_label}.\n{u_msg}"
        else:
            result_message = f"Failed to copy {target_name} to {target_label}.\n{u_msg}"
        self._call_ui(self._after_wizard_sync_upload, u_ok, result_message, backup_path_str, target_name)

    def _do_wizard_bulk_sync_upload(
        self,
        main_account_id: str,
        alt_account_id: str,
        alt_hint: str,
        bulk_files: List[Tuple[str, str]],
        backup_alt: bool,
        source_label: str,
        target_label: str,
        source_display_name: Optional[str],
        target_display_name: Optional[str],
        skip_identical: bool,
        allow_restricted: bool,
        root_dir: Path,
    ) -> None:
        list_ok, list_message, target_files = self._run_cloud_with_silent_refresh(
            lambda: self.cloud.list_files(filter_restricted=False)
        )
        if not list_ok and (backup_alt or is_auth_expired_error(list_message)):
            self._call_ui(
                self._after_wizard_sync_upload,
                False,
                f"Could not check target files. Nothing was copied. {list_message}",
                None,
                "Settings files",
            )
            return

        target_entries: Dict[str, Dict] = {}
        if list_ok:
            target_entries = {
                str(entry.get("uniqueFilename", "")).lower(): entry
                for entry in target_files
                if entry.get("uniqueFilename")
            }
        else:
            self._call_ui(self.log_status, f"⚠️ Could not check target files ({list_message}). Continuing without backups.")

        copied: List[str] = []
        skipped: List[str] = []
        failures: List[str] = []
        backup_paths: List[str] = []
        total = len(bulk_files)
        self._call_ui(self._set_progress, 0, total)

        for index, (local_path, filename) in enumerate(bulk_files, start=1):
            self._call_ui(self._set_progress, index, total)
            self._call_ui(
                self.log_status,
                f"[Sync Guide] Copying {index}/{total}: {format_settings_file_label(filename)}",
            )
            if (
                not filename.lower().endswith(".sav")
                or not self.cloud.is_file_allowed(filename, allow_restricted=allow_restricted)
                or not os.path.isfile(local_path)
            ):
                failures.append(f"{format_settings_file_label(filename)}: skipped (restricted or missing)")
                continue

            entry = target_entries.get(filename.lower())
            existing_name = str(entry["uniqueFilename"]) if entry and entry.get("uniqueFilename") else None

            if skip_identical and entry and file_matches_cloud_entry(local_path, entry) is True:
                skipped.append(filename)
                continue

            if backup_alt and existing_name:
                backup_path = self._make_backup_file(root_dir, alt_hint, existing_name, "_before_sync")
                backup_ok, backup_message = self._run_cloud_with_silent_refresh(
                    lambda en=existing_name, bp=str(backup_path): self.cloud.download_file(
                        en, bp, allow_restricted=allow_restricted
                    )
                )
                if not backup_ok:
                    failures.append(f"{format_settings_file_label(filename)}: backup failed ({backup_message})")
                    if is_auth_expired_error(backup_message):
                        break
                    continue
                write_backup_metadata(
                    backup_path,
                    filename=existing_name,
                    target_account_id=alt_account_id,
                    target_display_name=target_display_name,
                    source_account_id=main_account_id,
                    source_display_name=source_display_name,
                    backup_reason="before_sync",
                )
                backup_paths.append(str(backup_path))
                self._call_ui(self.log_status, f"💾 Backed up {format_settings_file_label(filename)} to {backup_path}")

            upload_name = existing_name or filename
            upload_ok, upload_message = self._run_cloud_with_silent_refresh(
                lambda lp=local_path, un=upload_name: self.cloud.upload_file(
                    lp, un, existing_filenames=set(target_entries), allow_restricted=allow_restricted
                )
            )
            if upload_ok:
                copied.append(filename)
                target_entries[filename.lower()] = {"uniqueFilename": upload_name}
            else:
                failures.append(f"{format_settings_file_label(filename)}: {upload_message}")
                if is_auth_expired_error(upload_message):
                    break

        lines = [
            f"Copied {len(copied)} of {total} settings file(s) from {source_label} to {target_label}"
            + (f" ({len(skipped)} already the same)." if skipped else ".")
        ]
        if copied:
            lines.append("Copied: " + ", ".join(format_settings_file_label(name) for name in copied))
        if skipped:
            lines.append("Already the same (skipped): " + ", ".join(format_settings_file_label(name) for name in skipped))
        if failures:
            lines.append("Needs attention: " + "; ".join(failures[:3]))
            if len(failures) > 3:
                lines.append(f"And {len(failures) - 3} more failed.")
        if backup_paths:
            lines.append(f"Backups saved: {len(backup_paths)} file(s).")
        completed_message = "\n".join(lines)
        self._call_ui(
            self._after_wizard_sync_upload,
            bool(copied or skipped) and not failures,
            completed_message,
            backup_paths[0] if backup_paths else None,
            "Settings files",
            True,
        )

    def _after_wizard_sync_upload(
        self,
        success: bool,
        message: str,
        backup_path: Optional[str],
        target_name: str,
        completed: bool = False,
    ) -> None:
        self._set_progress(0, 0)
        if completed:
            self.log_status(f"{'✅' if success else '⚠️'} [Sync Guide] {message}")
        else:
            self.log_status(f"✅ [Sync Guide] {message}" if success else f"❌ [Sync Guide] {message}")
        if not success and is_auth_expired_error(message):
            self._handle_mid_session_expiry()
        self._update_optional_buttons()
        self._set_busy(False)
        self._notify_wizard(
            "wizard_upload_done",
            {
                "success": success,
                "completed": completed or success,
                "message": message,
                "backup_path": backup_path,
                "target_name": target_name,
            },
        )
        if (success or completed) and self.auth.is_authenticated():
            self.on_refresh_files(None)

    # ── Backup & Restore Workers ─────────────────────────────────────────────

    def start_manual_backup_all(self, on_done: Optional[Callable[[], None]] = None) -> None:
        if self._busy or not self.auth.is_authenticated():
            return
        self.log_status("💾 Saving backup of the signed-in account...")
        self._set_busy(True)
        threading.Thread(target=self._do_manual_backup_all, args=(on_done,), daemon=True).start()

    def _do_manual_backup_all(self, on_done: Optional[Callable[[], None]]) -> None:
        snap = self.auth.get_session_snapshot()
        allow_restricted = not self.filter_restricted
        ok, msg, files = self._run_cloud_with_silent_refresh(
            lambda: self.cloud.list_files(filter_restricted=self.filter_restricted)
        )
        if not ok:
            self._call_ui(self._after_manual_backup_all, False, msg, 0, on_done)
            return
        if not files:
            self._call_ui(self._after_manual_backup_all, True, "No files to back up.", 0, on_done)
            return

        hint = snap.get("display_name") or snap.get("account_id") or "account"
        folder_name = f"{sanitize_local_filename(hint, fallback='account')}_manual_backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        backup_dir = get_backups_dir() / folder_name
        backup_dir.mkdir(parents=True, exist_ok=True)
        saved_count = 0
        total = len(files)
        self._call_ui(self._set_progress, 0, total)
        for idx, entry in enumerate(files, start=1):
            self._call_ui(self._set_progress, idx, total)
            fname = str(entry.get("uniqueFilename") or "")
            if not fname:
                continue
            target = safe_join_directory(str(backup_dir), fname)
            d_ok, d_msg = self._run_cloud_with_silent_refresh(
                lambda fn=fname, tp=str(target): self.cloud.download_file(
                    fn, tp, allow_restricted=allow_restricted
                )
            )
            if d_ok:
                saved_count += 1
                write_backup_metadata(
                    target,
                    filename=fname,
                    target_account_id=snap.get("account_id"),
                    target_display_name=snap.get("display_name"),
                    backup_reason="manual_backup",
                )
            else:
                self._call_ui(self.log_status, f"⚠️ Backup failed for {fname}: {d_msg}")
        self._call_ui(
            self._after_manual_backup_all,
            saved_count > 0,
            f"Backed up {saved_count}/{total} file(s) to {backup_dir}",
            saved_count,
            on_done,
        )

    def _after_manual_backup_all(
        self,
        success: bool,
        message: str,
        _saved_count: int,
        on_done: Optional[Callable[[], None]],
    ) -> None:
        self._set_progress(0, 0)
        self.log_status(f"💾 {message}" if success else f"❌ {message}")
        self._set_busy(False)
        if on_done:
            on_done()

    def start_restore_backup(
        self,
        *,
        local_path: str,
        filename: str,
        backup_current: bool,
        source_account_id: Optional[str] = None,
        source_display_name: Optional[str] = None,
        on_done: Optional[Callable[[], None]] = None,
    ) -> None:
        if self._busy or not self.auth.is_authenticated():
            return
        self.log_status(f"⬆️ Restoring {filename} from backup...")
        self._set_busy(True)
        threading.Thread(
            target=self._do_restore_backup,
            args=(local_path, filename, backup_current, source_account_id, source_display_name, on_done),
            daemon=True,
        ).start()

    def _do_restore_backup(
        self,
        local_path: str,
        filename: str,
        backup_current: bool,
        source_account_id: Optional[str],
        source_display_name: Optional[str],
        on_done: Optional[Callable[[], None]],
    ) -> None:
        snap = self.auth.get_session_snapshot()
        allow_restricted = not self.filter_restricted
        list_ok, list_msg, all_files = self._run_cloud_with_silent_refresh(
            lambda: self.cloud.list_files(filter_restricted=False)
        )
        if not list_ok and (backup_current or is_auth_expired_error(list_msg)):
            self._call_ui(
                self._after_restore_backup,
                False,
                f"Restore cancelled because current file could not be backed up: {list_msg}",
                on_done,
            )
            return

        existing_names = {
            str(f.get("uniqueFilename", "")).lower(): str(f["uniqueFilename"])
            for f in all_files
            if f.get("uniqueFilename")
        } if list_ok else {}
        exact_name = existing_names.get(filename.lower(), filename)

        if backup_current and filename.lower() in existing_names:
            hint = snap.get("display_name") or snap.get("account_id") or "account"
            bpath = make_backup_path(hint, exact_name, suffix="_before_restore")
            b_ok, b_msg = self._run_cloud_with_silent_refresh(
                lambda: self.cloud.download_file(exact_name, str(bpath), allow_restricted=allow_restricted)
            )
            if not b_ok:
                self._call_ui(
                    self._after_restore_backup,
                    False,
                    f"Pre-restore backup failed. Restore cancelled: {b_msg}",
                    on_done,
                )
                return
            write_backup_metadata(
                bpath,
                filename=exact_name,
                target_account_id=snap.get("account_id"),
                target_display_name=snap.get("display_name"),
                source_account_id=source_account_id,
                source_display_name=source_display_name,
                backup_reason="before_restore",
            )
            self._call_ui(self.log_status, f"💾 Saved backup before restoring to: {bpath}")

        u_ok, u_msg = self._run_cloud_with_silent_refresh(
            lambda: self.cloud.upload_file(
                local_path, exact_name, existing_filenames=set(existing_names), allow_restricted=allow_restricted
            )
        )
        self._call_ui(self._after_restore_backup, u_ok, u_msg, on_done)

    def _after_restore_backup(
        self,
        success: bool,
        message: str,
        on_done: Optional[Callable[[], None]],
    ) -> None:
        self.log_status(f"✅ Restore complete: {message}" if success else f"❌ Restore failed: {message}")
        if not success and is_auth_expired_error(message):
            self._handle_mid_session_expiry()
        self._set_busy(False)
        if on_done:
            on_done()
        if success and self.auth.is_authenticated():
            self.on_refresh_files(None)

    # ── Cloud File Operations ────────────────────────────────────────────────

    def on_refresh_files(self, _event) -> None:
        if self._busy:
            return
        if not self.auth.is_authenticated():
            self.log_status("❌ Please sign in first.")
            self._update_button_states()
            return

        self.log_status("🔄 Fetching cloud files...")
        self._set_busy(True)
        threading.Thread(target=self.do_list_files, args=(self.filter_restricted,), daemon=True).start()

    def do_list_files(self, filter_restricted: bool) -> None:
        success, message, files = self._run_cloud_with_silent_refresh(
            lambda: self.cloud.list_files(filter_restricted=filter_restricted)
        )
        self._call_ui(self.after_list_files, success, message, files)

    def after_list_files(self, success: bool, message: str, files: List[Dict]) -> None:
        self.log_status(message if success else f"❌ {message}")
        if success:
            self.cloud_files = files
            self.update_files_list(files)
            snap = self.auth.get_session_snapshot()
            self._set_active_label(format_account_label(snap.get("account_id"), snap.get("display_name")))
        elif is_auth_expired_error(message):
            self._handle_mid_session_expiry()
        else:
            self.cloud_files = []
            self.update_files_list([])
        self._set_busy(False)
        self._notify_wizard("list_files_done", {"success": success, "message": message})

    def _on_file_col_click(self, col: int) -> None:
        if self._sort_col == col:
            self._sort_asc = not self._sort_asc
        else:
            self._sort_col = col
            self._sort_asc = col == 0
        self.files_header.set_sort_indicator(self._sort_col, self._sort_asc)
        self._apply_file_filter_and_sort()

    def update_files_list(self, files: List[Dict]) -> None:
        self.cloud_files = list(files)
        self._apply_file_filter_and_sort()

    def _apply_file_filter_and_sort(self) -> None:
        query = self.search_input.GetValue().strip().lower() if hasattr(self, "search_input") else ""
        visible = []
        for fi in self.cloud_files:
            raw_name = str(fi.get("uniqueFilename", "Unknown"))
            display_name = format_settings_file_label(raw_name)
            if query and query not in display_name.lower() and query not in raw_name.lower():
                continue
            visible.append(fi)

        key_funcs = {
            0: lambda f: str(f.get("uniqueFilename", "")).lower(),
            1: lambda f: int(f.get("length") or 0),
            2: lambda f: get_file_modified(f),
        }
        visible.sort(key=key_funcs.get(self._sort_col, key_funcs[0]), reverse=not self._sort_asc)
        self._visible_files = visible

        t = THEMES[self.theme_mode]
        fg = wx.Colour(t["fg"])
        surface = wx.Colour(t["surface"])
        self.files_list.Freeze()
        try:
            self.files_list.DeleteAllItems()
            for i, file_info in enumerate(visible):
                filename = str(file_info.get("uniqueFilename", "Unknown"))
                size_str = format_size(file_info.get("length", 0))
                modified = get_file_modified(file_info)
                index = self.files_list.InsertItem(i, format_settings_file_label(filename))
                self.files_list.SetItem(index, 1, size_str)
                self.files_list.SetItem(index, 2, format_api_date(modified))
                self.files_list.SetItemTextColour(index, fg)
                self.files_list.SetItemBackgroundColour(index, surface)
        finally:
            self.files_list.Thaw()
        self._update_button_states()

    def on_list_select(self, event) -> None:
        self._update_button_states()
        event.Skip()

    def on_list_deselect(self, event) -> None:
        self._update_button_states()
        event.Skip()

    def start_refresh_source_and_target(
        self,
        source_id: Optional[str],
        target_id: Optional[str],
    ) -> None:
        if self._busy:
            return
        self._set_busy(True)
        threading.Thread(
            target=self._do_refresh_source_and_target,
            args=(source_id, target_id),
            daemon=True,
        ).start()

    def _do_refresh_source_and_target(
        self,
        source_id: Optional[str],
        target_id: Optional[str],
    ) -> None:
        # Check source account validity without disrupting current active target session
        src_note = ""
        if source_id:
            src_rec = self.store.get_account(source_id)
            if not src_rec:
                src_note = "Source account is no longer saved."
            else:
                checker = EpicGamesAuth(timeout=self.auth.timeout)
                try:
                    ok, msg, updated = checker.restore_saved_account(src_rec)
                    if ok:
                        if updated:
                            snap = checker.get_session_snapshot()
                            self.store.upsert_account(
                                account_id=source_id,
                                display_name=snap.get("display_name"),
                                access_token=snap.get("access_token"),
                                refresh_token=snap.get("refresh_token"),
                                make_active=False,
                                expires_at=snap.get("expires_at"),
                                refresh_expires_at=snap.get("refresh_expires_at"),
                            )
                        src_note = "Source account ready."
                    elif not self._is_network_failure(msg):
                        self._remove_expired_account(source_id)
                        src_note = "Source account login expired and was removed."
                    else:
                        src_note = f"Source check failed: {msg}"
                finally:
                    checker.close()

        # Refresh currently active target account file list
        list_ok, list_msg, files = self._run_cloud_with_silent_refresh(
            lambda: self.cloud.list_files(filter_restricted=self.filter_restricted)
        )
        full_msg = f"{src_note} | {list_msg}" if src_note else list_msg
        self._call_ui(self.after_list_files, list_ok, full_msg, files)

    def on_download(self, _event) -> None:
        if self._busy:
            return
        selected = self.files_list.GetFirstSelected()
        if selected < 0 or selected >= len(self._visible_files):
            self.log_status("❌ Select a file first")
            self._update_button_states()
            return

        filename = str(self._visible_files[selected].get("uniqueFilename", "Unknown"))
        default_save_name = sanitize_local_filename(filename)
        default_dir = str(self.prefs.get("last_dir") or "")

        with wx.FileDialog(
            self,
            f"Save {filename} as",
            defaultDir=default_dir,
            wildcard="All files (*.*)|*.*",
            style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT,
        ) as file_dialog:
            file_dialog.SetFilename(default_save_name)
            if file_dialog.ShowModal() == wx.ID_CANCEL:
                return
            save_path = file_dialog.GetPath()

        with ThemedChoiceDialog(
            self,
            title="Backup Option",
            message=f"Also save a backup copy of '{filename}' in your backups folder?",
            mode=self.theme_mode,
            primary_label="Download & Back Up",
            secondary_label="Download Only",
            cancel_label="Cancel",
        ) as choice_dlg:
            res = choice_dlg.ShowModal()
            if res == ThemedChoiceDialog.CHOICE_CANCEL:
                return
            also_backup = res == ThemedChoiceDialog.CHOICE_PRIMARY

        self.prefs.set("last_dir", str(Path(save_path).parent))
        self.log_status(f"⬇️ Downloading {filename}...")
        self._set_busy(True)
        threading.Thread(
            target=self.do_download_file,
            args=(filename, save_path, not self.filter_restricted, also_backup),
            daemon=True,
        ).start()

    def on_download_all(self, _event) -> None:
        if self._busy:
            return
        if not self._visible_files:
            self.log_status("❌ No files available to download")
            return

        default_dir = str(self.prefs.get("last_dir") or "")
        with wx.DirDialog(
            self,
            "Choose a folder to save all visible files",
            defaultPath=default_dir,
            style=wx.DD_DEFAULT_STYLE,
        ) as dir_dialog:
            if dir_dialog.ShowModal() == wx.ID_CANCEL:
                return
            save_dir = dir_dialog.GetPath()

        with ThemedChoiceDialog(
            self,
            title="Backup Option",
            message=f"Also save backup copies of all {len(self._visible_files)} files in your backups folder?",
            mode=self.theme_mode,
            primary_label="Download & Back Up",
            secondary_label="Download Only",
            cancel_label="Cancel",
        ) as choice_dlg:
            res = choice_dlg.ShowModal()
            if res == ThemedChoiceDialog.CHOICE_CANCEL:
                return
            also_backup = res == ThemedChoiceDialog.CHOICE_PRIMARY

        self.prefs.set("last_dir", save_dir)
        files_snapshot = [dict(f) for f in self._visible_files]
        self.log_status(f"⬇️ Downloading {len(files_snapshot)} file(s)...")
        self._set_busy(True)
        self._set_progress(0, len(files_snapshot))
        threading.Thread(
            target=self.do_download_all_files,
            args=(save_dir, files_snapshot, not self.filter_restricted, also_backup),
            daemon=True,
        ).start()

    def do_download_file(self, filename: str, save_path: str, allow_restricted: bool, also_backup: bool = False) -> None:
        success, message = self._run_cloud_with_silent_refresh(
            lambda: self.cloud.download_file(filename, save_path, allow_restricted=allow_restricted)
        )
        if success and also_backup:
            import shutil

            snap = self.auth.get_session_snapshot()
            hint = snap.get("display_name") or snap.get("account_id") or "account"
            bpath = make_backup_path(hint, filename, suffix="_manual_backup")
            try:
                bpath.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(save_path, bpath)
                write_backup_metadata(
                    bpath,
                    filename=filename,
                    target_account_id=snap.get("account_id"),
                    target_display_name=snap.get("display_name"),
                    backup_reason="manual_backup",
                )
            except OSError:
                pass
        self._call_ui(self.after_download_file, success, message)

    def do_download_all_files(self, save_dir: str, files_snapshot: List[Dict], allow_restricted: bool, also_backup: bool = False) -> None:
        import shutil

        snap = self.auth.get_session_snapshot()
        hint = snap.get("display_name") or snap.get("account_id") or "account"
        total_files = len(files_snapshot)
        successful = 0
        failed = 0
        auth_expired = False

        backup_dir = None
        if also_backup:
            folder_name = f"{sanitize_local_filename(hint, fallback='account')}_manual_backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
            backup_dir = get_backups_dir() / folder_name

        for i, file_info in enumerate(files_snapshot):
            self._call_ui(self._set_progress, i + 1, total_files)
            filename = str(file_info.get("uniqueFilename", f"file_{i}"))
            try:
                save_path = str(safe_join_directory(save_dir, filename, fallback=f"file_{i}"))
            except ValueError as err:
                failed += 1
                self._call_ui(self.log_status, f"❌ Skipping unsafe filename '{filename}': {err}")
                continue

            self._call_ui(self.log_status, f"⬇️ Downloading {i + 1}/{total_files}: {filename}")
            success, message = self._run_cloud_with_silent_refresh(
                lambda fn=filename, sp=save_path: self.cloud.download_file(
                    fn, sp, allow_restricted=allow_restricted
                )
            )
            if success:
                successful += 1
                if backup_dir is not None:
                    try:
                        backup_dir.mkdir(parents=True, exist_ok=True)
                        bpath = safe_join_directory(str(backup_dir), filename, fallback=f"file_{i}")
                        shutil.copy2(save_path, bpath)
                        write_backup_metadata(
                            bpath,
                            filename=filename,
                            target_account_id=snap.get("account_id"),
                            target_display_name=snap.get("display_name"),
                            backup_reason="manual_backup",
                        )
                    except OSError:
                        pass
            else:
                failed += 1
                self._call_ui(self.log_status, f"❌ {message}")
                if is_auth_expired_error(message):
                    auth_expired = True
                    break

        self._call_ui(self.after_download_all, total_files, successful, failed, auth_expired)

    def after_download_file(self, success: bool, message: str) -> None:
        self.log_status(f"✅ {message}" if success else f"❌ {message}")
        if not success and is_auth_expired_error(message):
            self._handle_mid_session_expiry()
        self._update_optional_buttons()
        self._set_busy(False)

    def after_download_all(self, total: int, successful: int, failed: int, auth_expired: bool = False) -> None:
        self._set_progress(0, 0)
        icon = "✅" if failed == 0 else "⚠️"
        self.log_status(f"{icon} Download complete: {successful}/{total} succeeded, {failed} failed.")
        if auth_expired:
            self._handle_mid_session_expiry()
        self._update_optional_buttons()
        self._set_busy(False)

    def on_upload(self, _event) -> None:
        if self._busy:
            return
        default_dir = str(self.prefs.get("last_dir") or "")
        with wx.FileDialog(
            self,
            "Choose file(s) to upload",
            defaultDir=default_dir,
            wildcard="All files (*.*)|*.*",
            style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST | wx.FD_MULTIPLE,
        ) as file_dialog:
            if file_dialog.ShowModal() == wx.ID_CANCEL:
                return
            paths = list(file_dialog.GetPaths())

        if not paths:
            return

        with ThemedChoiceDialog(
            self,
            title="Backup Before Upload",
            message=f"Back up existing cloud file(s) before uploading {len(paths)} file(s)?",
            mode=self.theme_mode,
            primary_label="Back Up & Upload",
            secondary_label="Skip Backup",
            cancel_label="Cancel",
        ) as choice_dlg:
            res = choice_dlg.ShowModal()
            if res == ThemedChoiceDialog.CHOICE_CANCEL:
                return
            backup_existing = res == ThemedChoiceDialog.CHOICE_PRIMARY

        self.prefs.set("last_dir", str(Path(paths[0]).parent))

        for p in paths:
            base = os.path.basename(p)
            if base.lower().startswith("clientsettings") and base.lower() != "clientsettings.sav":
                self.log_status(
                    f"ℹ️ Tip: '{base}' will be uploaded under that exact name. Rename it to "
                    "'ClientSettings.Sav' to replace your PC bindings"
                )

        self.log_status(f"⬆️ Uploading {len(paths)} file(s)...")
        self._set_busy(True)
        self._set_progress(0, len(paths))
        threading.Thread(
            target=self.do_upload_files,
            args=(paths, backup_existing, not self.filter_restricted),
            daemon=True,
        ).start()

    def do_upload_files(
        self,
        local_paths: List[str],
        backup_existing: bool = True,
        allow_restricted: bool = False,
    ) -> None:
        snap = self.auth.get_session_snapshot()
        total_files = len(local_paths)
        successful = 0
        skipped = 0
        failed = 0
        auth_expired = False

        existing_entries: Dict[str, Dict] = {}
        list_ok, list_msg, all_files = self._run_cloud_with_silent_refresh(
            lambda: self.cloud.list_files(filter_restricted=False)
        )
        if list_ok:
            existing_entries = {
                str(f.get("uniqueFilename", "")).lower(): f for f in all_files if f.get("uniqueFilename")
            }
        elif is_auth_expired_error(list_msg):
            self._call_ui(self.log_status, f"❌ {list_msg}")
            self._call_ui(self.after_upload_files, total_files, 0, 0, total_files, True)
            return
        else:
            self._call_ui(self.log_status, f"⚠️ Could not check existing files ({list_msg}). Continuing.")

        for i, local_path in enumerate(local_paths):
            self._call_ui(self._set_progress, i + 1, total_files)
            filename = os.path.basename(local_path)
            self._call_ui(self.log_status, f"⬆️ Uploading {i + 1}/{total_files}: {filename}")

            if not self.cloud.is_file_allowed(filename, allow_restricted=allow_restricted):
                self._call_ui(self.log_status, f"❌ Skipping restricted file: {filename}")
                failed += 1
                continue

            existing_entry = existing_entries.get(filename.lower())
            if existing_entry and file_matches_cloud_entry(local_path, existing_entry) is True:
                skipped += 1
                self._call_ui(self.log_status, f"ℹ️ Skipped {filename}: already the same.")
                continue

            if backup_existing and existing_entry and existing_entry.get("uniqueFilename"):
                exact_name = str(existing_entry["uniqueFilename"])
                hint = snap.get("display_name") or snap.get("account_id") or "account"
                bpath = make_backup_path(hint, exact_name, suffix="_before_upload")
                b_ok, b_msg = self._run_cloud_with_silent_refresh(
                    lambda en=exact_name, bp=str(bpath): self.cloud.download_file(
                        en, bp, allow_restricted=allow_restricted
                    )
                )
                if not b_ok:
                    failed += 1
                    self._call_ui(self.log_status, f"❌ Backup failed for {exact_name}; skipped upload ({b_msg})")
                    continue
                write_backup_metadata(
                    bpath,
                    filename=exact_name,
                    target_account_id=snap.get("account_id"),
                    target_display_name=snap.get("display_name"),
                    backup_reason="before_manual_upload",
                )
                self._call_ui(self.log_status, f"💾 Backed up existing {exact_name} to {bpath}")

            success, message = self._run_cloud_with_silent_refresh(
                lambda lp=local_path, fn=filename: self.cloud.upload_file(
                    lp,
                    fn,
                    existing_filenames=set(existing_entries) if list_ok else None,
                    allow_restricted=allow_restricted,
                )
            )
            if success:
                successful += 1
                existing_entries[filename.lower()] = {"uniqueFilename": filename}
                self._call_ui(self.log_status, f"✅ {message}")
            else:
                failed += 1
                self._call_ui(self.log_status, f"❌ {message}")
                if is_auth_expired_error(message):
                    auth_expired = True
                    break

        self._call_ui(self.after_upload_files, total_files, successful, skipped, failed, auth_expired)

    def after_upload_files(
        self,
        total: int,
        successful: int,
        skipped: int,
        failed: int,
        auth_expired: bool = False,
    ) -> None:
        self._set_progress(0, 0)
        icon = "✅" if failed == 0 else "⚠️"
        skip_part = f", {skipped} already the same" if skipped else ""
        self.log_status(f"{icon} Upload complete: {successful}/{total} uploaded{skip_part}, {failed} failed.")
        if auth_expired:
            self._handle_mid_session_expiry()
        self._set_busy(False)
        if successful > 0 and self.auth.is_authenticated():
            self.on_refresh_files(None)

    def on_delete(self, _event) -> None:
        if self._busy:
            return
        selected = self.files_list.GetFirstSelected()
        if selected < 0 or selected >= len(self._visible_files):
            self.log_status("❌ Select a file first.")
            self._update_button_states()
            return

        filename = str(self._visible_files[selected].get("uniqueFilename", "Unknown"))
        allow_restricted = not self.filter_restricted
        if not self.cloud.is_file_allowed(filename, allow_restricted=allow_restricted):
            self.log_status(f"❌ File '{filename}' is restricted and cannot be deleted.")
            return

        with ThemedConfirmDialog(
            self,
            title="Confirm Delete",
            message=f"Permanently delete '{filename}'?\nThis cannot be undone!",
            mode=self.theme_mode,
            confirm_label="Delete",
            cancel_label="Cancel",
            danger=True,
        ) as confirm_dialog:
            if confirm_dialog.ShowModal() != wx.ID_YES:
                return

        self.log_status(f"🗑️ Deleting {filename}...")
        self._set_busy(True)
        threading.Thread(
            target=self.do_delete_file,
            args=(filename, allow_restricted),
            daemon=True,
        ).start()

    def do_delete_file(self, filename: str, allow_restricted: bool) -> None:
        success, message = self._run_cloud_with_silent_refresh(
            lambda: self.cloud.delete_file(filename, allow_restricted=allow_restricted)
        )
        self._call_ui(self.after_delete_file, success, message)

    def after_delete_file(self, success: bool, message: str) -> None:
        self.log_status(f"✅ {message}" if success else f"❌ {message}")
        if not success and is_auth_expired_error(message):
            self._handle_mid_session_expiry()
        self._set_busy(False)
        if success and self.auth.is_authenticated():
            self.on_refresh_files(None)


def main() -> None:
    """Application entry point."""
    ensure_stdio_streams()
    hide_own_console()
    init_locale_once()
    app = wx.App(redirect=False)
    FortniteCloudApp()
    app.MainLoop()
