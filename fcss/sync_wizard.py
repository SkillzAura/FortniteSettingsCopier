"""Guided 4-step Sync Wizard with clickable steps, dark-mode checklist, clean Step 4 layout, highlights, and plain-English labels."""

import os
from pathlib import Path
from typing import Dict, List, Optional, Tuple, TYPE_CHECKING

import wx

from fcss.constants import DEFAULT_PROFILE_TTL_DAYS, SESSION_EXPIRED_STATUS, THEMES
from fcss.theme import append_log_entry, apply_theme, border_wrap, make_log_font, rerender_colored_log
from fcss.utils import (
    extract_code_from_input,
    file_matches_cloud_entry,
    format_account_label,
    format_local_time,
    format_settings_file_label,
    format_size,
    get_backups_dir,
    parse_log_message,
    scan_backups,
)
from fcss.widgets import (
    FlatButton,
    StepTab,
    ThemedCard,
    ThemedCheckList,
    ThemedConfirmDialog,
    ThemedSyncOptionsDialog,
    bind_themed_text_context_menus,
    bind_themed_tooltips,
    create_app_icon,
    update_tooltip,
)

if TYPE_CHECKING:
    from fcss.app import FortniteCloudApp


class MainToAltSyncDialog(wx.Dialog):
    """Guided 4-step wizard for copying settings between source and target accounts."""

    STEP_TITLES = (
        "Source Account",
        "Choose Settings",
        "Target Account",
        "Upload Settings",
    )

    def __init__(self, app_frame: "FortniteCloudApp", initial_profile: Optional[Dict] = None):
        super().__init__(
            app_frame,
            title="Sync Guide",
            size=(760, 720),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.app = app_frame
        self.SetIcon(create_app_icon(32))
        self.step = 1
        self.main_account_id: Optional[str] = None
        self.main_display_name: Optional[str] = None
        self.main_label: Optional[str] = None
        self.local_file_path: Optional[str] = None
        self.local_filename: str = "ClientSettings.Sav"
        self.local_file_size: int = 0
        self.alt_account_id: Optional[str] = None
        self.alt_display_name: Optional[str] = None
        self.alt_label: Optional[str] = None
        self.alt_existing_file: Optional[Dict] = None
        self.last_backup_path: Optional[str] = None
        self.upload_done: bool = False
        self.bulk_mode: bool = False
        self.batch_kind: str = "single"  # "single", "selected", or "all"
        self.bulk_files: List[Tuple[str, str]] = []
        self._active_profile: Optional[Dict] = initial_profile
        self._awaiting_auth_for_step: Optional[int] = None
        self._awaiting_list_for_step: Optional[int] = None
        self._step1_choice_ids: List[str] = []
        self._step3_choice_ids: List[str] = []
        self._cached_account_key: Optional[Tuple] = None
        self._cached_main_for_choices: Optional[str] = None
        self._s2_file_names: List[str] = []
        self._s2_checked_names: List[str] = []
        self._pending_reselect: Optional[Tuple[List[str], str]] = None
        self._guide_log_history: List[Tuple[str, str, str, str]] = []
        self._s4_result_level: str = "fg"
        self._custom_backup_dir: str = str(get_backups_dir())

        self._build_ui()
        self._refresh_s2_file_choices()
        bind_themed_text_context_menus(self, lambda: self.app.theme_mode)
        bind_themed_tooltips(self, lambda: self.app.theme_mode)
        self.SetMinSize((680, 650))
        self.Bind(wx.EVT_CLOSE, self._on_close)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self._refresh_all_views()
        self._show_step(1)
        self.apply_theme_mode(self.app.theme_mode)
        self.CentreOnParent()

        if initial_profile:
            self._apply_initial_profile(initial_profile)

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_ESCAPE and not self.app._busy:
            self.Close()
            return
        event.Skip()

    def _apply_initial_profile(self, profile: Dict) -> None:
        src_name = profile.get("source_display_name") or profile.get("source_account_id")
        tgt_name = profile.get("target_display_name") or profile.get("target_account_id")
        self.append_log(f"Loaded saved shortcut '{profile.get('name')}': {src_name} → {tgt_name}.")
        src_id = str(profile.get("source_account_id") or "")
        if src_id and self.app.store.get_account(src_id):
            self._awaiting_auth_for_step = 1
            self.app.switch_to_saved_account_by_id(src_id)

    def _can_jump_to_step(self, target_step: int) -> bool:
        """Allow clicking steps to review or adjust choices whenever prerequisites are met."""
        if self.app._busy:
            return False
        if target_step == 1:
            return True
        if target_step == 2:
            return bool(self.main_account_id)
        if target_step == 3:
            return bool(self.bulk_files) if self.bulk_mode else bool(self.local_file_path)
        if target_step == 4:
            has_files = bool(self.bulk_files) if self.bulk_mode else bool(self.local_file_path)
            return has_files and bool(self.alt_account_id)
        return False

    def _on_step_header_click(self, target_step: int) -> None:
        if self._can_jump_to_step(target_step):
            self._show_step(target_step)
        else:
            if target_step == 2:
                self.append_log("Choose a source account first (Step 1).")
            elif target_step == 3:
                self.append_log("Choose the settings files to copy first (Step 2).")
            elif target_step == 4:
                self.append_log("Choose a target account first (Step 3).")

    def _build_ui(self) -> None:
        t = THEMES[self.app.theme_mode]
        self._root_panel = wx.Panel(self)
        root_sizer = wx.BoxSizer(wx.VERTICAL)

        progress_bar = wx.BoxSizer(wx.HORIZONTAL)
        self._nav_prev_btn = FlatButton(self._root_panel, "‹", t, pad_x=10, pad_y=4)
        self._nav_prev_btn.SetToolTip("Previous step")
        self._nav_prev_btn.Bind(wx.EVT_BUTTON, lambda _e: self._on_step_header_click(self.step - 1))
        progress_bar.Add(self._nav_prev_btn, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)

        self._step_tabs: List[StepTab] = []
        for idx, title in enumerate(self.STEP_TITLES, start=1):
            tab = StepTab(self._root_panel, title, t, on_click=lambda s=idx: self._on_step_header_click(s))
            tab.SetToolTip(f"Open {title}")
            self._step_tabs.append(tab)
            progress_bar.Add(tab, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6 if idx < len(self.STEP_TITLES) else 0)

        self._nav_next_btn = FlatButton(self._root_panel, "›", t, pad_x=10, pad_y=4)
        self._nav_next_btn.SetToolTip("Next step")
        self._nav_next_btn.Bind(wx.EVT_BUTTON, lambda _e: self._on_step_header_click(self.step + 1))
        progress_bar.Add(self._nav_next_btn, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 8)
        root_sizer.Add(progress_bar, 0, wx.ALL | wx.ALIGN_CENTER_HORIZONTAL, 12)

        self._step_panels: List[wx.Panel] = [
            self._build_step1_panel(self._root_panel),
            self._build_step2_panel(self._root_panel),
            self._build_step3_panel(self._root_panel),
            self._build_step4_panel(self._root_panel),
        ]
        self._step_sizers: List[wx.SizerItem] = []
        for sp in self._step_panels:
            item = root_sizer.Add(sp, 1, wx.LEFT | wx.RIGHT | wx.EXPAND, 12)
            self._step_sizers.append(item)

        self.progress_gauge = wx.Gauge(self._root_panel, range=100, size=(-1, 8))
        self.progress_gauge.Hide()
        root_sizer.Add(self.progress_gauge, 0, wx.LEFT | wx.RIGHT | wx.TOP | wx.EXPAND, 12)

        log_card = ThemedCard(self._root_panel, "Activity Log", t)
        self._log_card = log_card
        log_sizer = wx.BoxSizer(wx.VERTICAL)
        self.guide_log = wx.TextCtrl(
            log_card.content,
            size=(-1, 125),
            style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2 | wx.BORDER_NONE,
        )
        self.guide_log.SetFont(make_log_font())
        log_sizer.Add(border_wrap(log_card.content, self.guide_log), 1, wx.EXPAND)
        log_card.content.SetSizer(log_sizer)
        self._log_card_item = root_sizer.Add(log_card, 0, wx.LEFT | wx.RIGHT | wx.TOP | wx.EXPAND, 12)

        bottom_bar = wx.BoxSizer(wx.HORIZONTAL)
        self.backup_restore_btn = FlatButton(self._root_panel, "Backup / Restore", t, pad_x=12, pad_y=4)
        self.backup_restore_btn.SetToolTip("Browse saved backups and restore if you copied to the wrong account")
        self.backup_restore_btn.Bind(wx.EVT_BUTTON, lambda e: self.app.on_open_backup_restore(e))
        self.backup_restore_btn.Show(bool(scan_backups()))
        bottom_bar.AddStretchSpacer(1)
        bottom_bar.Add(self.backup_restore_btn, 0)
        root_sizer.Add(bottom_bar, 0, wx.ALL | wx.EXPAND, 10)

        self._root_panel.SetSizer(root_sizer)
        self._root_panel.Layout()
        self.append_log("Pick the account to copy from, choose your settings, then pick the account to copy to.")

    def _build_step1_panel(self, parent: wx.Window) -> wx.Panel:
        t = THEMES[self.app.theme_mode]
        panel = wx.Panel(parent)
        sizer = wx.BoxSizer(wx.VERTICAL)

        intro = wx.StaticText(panel, label="Choose the account to copy settings from")
        font = intro.GetFont()
        font.SetWeight(wx.FONTWEIGHT_BOLD)
        intro.SetFont(font)
        sizer.Add(intro, 0, wx.ALL, 6)

        cur_card = ThemedCard(panel, "Currently Signed In Account", t)
        cur_sizer = wx.BoxSizer(wx.VERTICAL)
        self.s1_current_lbl = wx.StaticText(cur_card.content, label="Not signed in")
        self.s1_use_current_btn = FlatButton(cur_card.content, "Use Current as Source", t, variant="accent", pad_x=14, pad_y=6)
        self.s1_use_current_btn.SetToolTip("Copy settings from the currently signed in account")
        self.s1_use_current_btn.Bind(wx.EVT_BUTTON, self._on_s1_use_current)
        cur_sizer.Add(self.s1_current_lbl, 0, wx.BOTTOM | wx.EXPAND, 8)
        cur_sizer.Add(self.s1_use_current_btn, 0, wx.ALIGN_RIGHT)
        cur_card.content.SetSizer(cur_sizer)
        sizer.Add(cur_card, 0, wx.ALL | wx.EXPAND, 6)

        saved_card = ThemedCard(panel, "Or pick a saved account", t)
        saved_sizer = wx.BoxSizer(wx.HORIZONTAL)
        self.s1_choice = wx.Choice(saved_card.content)
        self.s1_choice.SetToolTip("Choosing an account loads it and moves to Choose Settings")
        self.s1_choice.Bind(wx.EVT_CHOICE, self._on_s1_choice)
        saved_sizer.Add(self.s1_choice, 1, wx.ALIGN_CENTER_VERTICAL)
        saved_card.content.SetSizer(saved_sizer)
        sizer.Add(saved_card, 0, wx.ALL | wx.EXPAND, 6)

        browser_card = ThemedCard(panel, "Or sign in through your browser", t)
        browser_sizer = wx.BoxSizer(wx.VERTICAL)
        btn_row = wx.BoxSizer(wx.HORIZONTAL)
        self.s1_login_btn = FlatButton(browser_card.content, "Login with Epic (Current)", t, pad_x=12, pad_y=6)
        self.s1_login_btn.SetToolTip("Open Epic Games using the account already signed in on your browser")
        self.s1_login_btn.Bind(wx.EVT_BUTTON, lambda e: self.app.on_login(e))
        self.s1_switch_btn = FlatButton(browser_card.content, "Switch Account (Browser)", t, pad_x=12, pad_y=6)
        self.s1_switch_btn.SetToolTip("Open Epic Games to choose a different account in your browser")
        self.s1_switch_btn.Bind(wx.EVT_BUTTON, lambda e: self.app.on_switch_browser_account(e))
        btn_row.Add(self.s1_login_btn, 0, wx.RIGHT, 10)
        btn_row.Add(self.s1_switch_btn, 0)
        browser_sizer.Add(btn_row, 0, wx.BOTTOM, 10)

        code_row = wx.BoxSizer(wx.HORIZONTAL)
        code_lbl = wx.StaticText(browser_card.content, label="Authorization Code")
        self.s1_code_input = wx.TextCtrl(browser_card.content, style=wx.TE_PROCESS_ENTER | wx.BORDER_NONE)
        self.s1_code_input.SetHint("Insert authorizationCode here")
        self.s1_code_input.SetToolTip("Copy the text in quotes after authorizationCode in your browser and paste it here")
        self.s1_code_input.Bind(wx.EVT_TEXT_ENTER, self._on_s1_sign_in_code)
        self.s1_code_input.Bind(wx.EVT_TEXT, lambda _e: self._refresh_all_views())
        self.s1_signin_btn = FlatButton(browser_card.content, "Sign In & Continue", t, pad_x=14, pad_y=6)
        self.s1_signin_btn.SetToolTip("Sign in with the authorization code and continue")
        self.s1_signin_btn.Bind(wx.EVT_BUTTON, self._on_s1_sign_in_code)
        code_row.Add(code_lbl, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        code_row.Add(border_wrap(browser_card.content, self.s1_code_input), 1, wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 8)
        code_row.Add(self.s1_signin_btn, 0, wx.ALIGN_CENTER_VERTICAL)
        browser_sizer.Add(code_row, 0, wx.BOTTOM | wx.EXPAND, 6)

        self.s1_hint_lbl = wx.StaticText(
            browser_card.content,
            label="After signing in, copy the text in quotes after authorizationCode and paste it above",
        )
        small_font = self.s1_hint_lbl.GetFont()
        small_font.SetPointSize(max(7, small_font.GetPointSize() - 1))
        self.s1_hint_lbl.SetFont(small_font)
        browser_sizer.Add(self.s1_hint_lbl, 0)
        browser_card.content.SetSizer(browser_sizer)
        sizer.Add(browser_card, 0, wx.ALL | wx.EXPAND, 6)

        panel.SetSizer(sizer)
        return panel

    def _build_step2_panel(self, parent: wx.Window) -> wx.Panel:
        t = THEMES[self.app.theme_mode]
        panel = wx.Panel(parent)
        sizer = wx.BoxSizer(wx.VERTICAL)

        intro = wx.StaticText(
            panel,
            label="Check the settings to copy, or copy all device settings at once",
        )
        font = intro.GetFont()
        font.SetWeight(wx.FONTWEIGHT_BOLD)
        intro.SetFont(font)
        sizer.Add(intro, 0, wx.ALL, 6)

        # Single clean dark-mode-safe checklist card (no redundant "Choose a settings file" dropdown!)
        sel_card = ThemedCard(panel, "Device Settings on Source Account", t)
        sel_sizer = wx.BoxSizer(wx.VERTICAL)

        top_row = wx.BoxSizer(wx.HORIZONTAL)
        self.s2_main_lbl = wx.StaticText(sel_card.content, label="Copying from: -")
        self.s2_refresh_btn = FlatButton(sel_card.content, "Refresh List", t, pad_x=10, pad_y=4)
        self.s2_refresh_btn.SetToolTip("Reload the list of settings files from the source account.")
        self.s2_refresh_btn.Bind(wx.EVT_BUTTON, self._on_s2_refresh)
        top_row.Add(self.s2_main_lbl, 1, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        top_row.Add(self.s2_refresh_btn, 0)
        sel_sizer.Add(top_row, 0, wx.BOTTOM | wx.EXPAND, 6)

        self.s2_checklist = ThemedCheckList(sel_card.content, t, on_change=self._refresh_all_views)
        self.s2_checklist.SetToolTip(
            "Check one or more settings files to copy (ClientSettings.Sav is recommended for PC)."
        )
        sel_sizer.Add(border_wrap(sel_card.content, self.s2_checklist), 1, wx.BOTTOM | wx.EXPAND, 10)

        # Easy-to-find primary action row right inside the card!
        action_row = wx.BoxSizer(wx.HORIZONTAL)
        self.s2_sel_all_btn = FlatButton(sel_card.content, "Check All", t, pad_x=10, pad_y=5)
        self.s2_sel_all_btn.SetToolTip("Check every settings file in the list above.")
        self.s2_sel_all_btn.Bind(wx.EVT_BUTTON, lambda _e: self.s2_checklist.set_all_checked(True))
        self.s2_sel_clear_btn = FlatButton(sel_card.content, "Clear All", t, pad_x=10, pad_y=5)
        self.s2_sel_clear_btn.Bind(wx.EVT_BUTTON, lambda _e: self.s2_checklist.set_all_checked(False))

        self.s2_copy_selected_btn = FlatButton(sel_card.content, "Device Settings Checked (0)", t, pad_x=14, pad_y=6)
        self.s2_copy_selected_btn.SetToolTip("Continue with only the checked settings files above")
        self.s2_copy_selected_btn.Bind(wx.EVT_BUTTON, self._on_s2_copy_selected)

        self.s2_copy_all_btn = FlatButton(sel_card.content, "Copy All Device Settings", t, variant="accent", pad_x=14, pad_y=6)
        self.s2_copy_all_btn.SetToolTip(
            "Copy all listed device settings files. Shows a confirmation list before continuing"
        )
        self.s2_copy_all_btn.Bind(wx.EVT_BUTTON, self._on_s2_copy_all)

        action_row.Add(self.s2_sel_all_btn, 0, wx.RIGHT, 8)
        action_row.Add(self.s2_sel_clear_btn, 0)
        action_row.AddStretchSpacer(1)
        action_row.Add(self.s2_copy_selected_btn, 0, wx.RIGHT, 8)
        action_row.Add(self.s2_copy_all_btn, 0)
        sel_sizer.Add(action_row, 0, wx.EXPAND)

        sel_card.content.SetSizer(sel_sizer)
        sizer.Add(sel_card, 1, wx.ALL | wx.EXPAND, 6)

        # Subtle, clearly optional backup location row (not a big attention-grabbing card!)
        opt_row = wx.BoxSizer(wx.HORIZONTAL)
        self.s2_backup_dir_lbl = wx.StaticText(panel, label="Where backups are saved (optional):")
        self.s2_save_path_input = wx.TextCtrl(panel, value=self._custom_backup_dir, style=wx.BORDER_NONE)
        self.s2_save_path_input.SetToolTip(
            "Optional: choose where temporary copies and backups are saved. You normally don't need to change this."
        )
        self.s2_browse_btn = FlatButton(panel, "Change...", t, pad_x=10, pad_y=3)
        self.s2_browse_btn.SetToolTip("Pick a different folder for backups (optional).")
        self.s2_browse_btn.Bind(wx.EVT_BUTTON, self._on_s2_browse)
        opt_row.Add(self.s2_backup_dir_lbl, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        opt_row.Add(border_wrap(panel, self.s2_save_path_input), 1, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        opt_row.Add(self.s2_browse_btn, 0, wx.ALIGN_CENTER_VERTICAL)
        sizer.Add(opt_row, 0, wx.LEFT | wx.RIGHT | wx.TOP | wx.EXPAND, 8)

        nav_row = wx.BoxSizer(wx.HORIZONTAL)
        self.s2_back_btn = FlatButton(panel, "← Back", t, pad_x=12, pad_y=5)
        self.s2_back_btn.SetToolTip("Go back to Step 1 (Source Account).")
        self.s2_back_btn.Bind(wx.EVT_BUTTON, lambda _e: self._show_step(1))
        self.s2_local_btn = FlatButton(panel, "Use a File From This PC...", t, pad_x=12, pad_y=5)
        self.s2_local_btn.SetToolTip("Already have a .Sav file on your computer? Choose it directly.")
        self.s2_local_btn.Bind(wx.EVT_BUTTON, self._on_s2_use_local)
        nav_row.Add(self.s2_back_btn, 0, wx.RIGHT, 8)
        nav_row.Add(self.s2_local_btn, 0)
        nav_row.AddStretchSpacer(1)
        sizer.Add(nav_row, 0, wx.ALL | wx.EXPAND, 8)

        panel.SetSizer(sizer)
        return panel

    def _build_step3_panel(self, parent: wx.Window) -> wx.Panel:
        t = THEMES[self.app.theme_mode]
        panel = wx.Panel(parent)
        sizer = wx.BoxSizer(wx.VERTICAL)

        intro = wx.StaticText(panel, label="Choose the account to copy settings to")
        font = intro.GetFont()
        font.SetWeight(wx.FONTWEIGHT_BOLD)
        intro.SetFont(font)
        sizer.Add(intro, 0, wx.ALL, 6)

        self.s3_summary_lbl = wx.StaticText(panel, label="From: -  |  Ready: -")
        self.s3_summary_lbl.SetToolTip("What you selected in the previous steps")
        sizer.Add(self.s3_summary_lbl, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 6)

        alt_cur_card = ThemedCard(panel, "Currently Signed In Account", t)
        alt_cur_sizer = wx.BoxSizer(wx.VERTICAL)
        self.s3_current_lbl = wx.StaticText(alt_cur_card.content, label="Not signed in")
        self.s3_use_current_btn = FlatButton(alt_cur_card.content, "Use Current as Target", t, variant="accent", pad_x=14, pad_y=6)
        self.s3_use_current_btn.SetToolTip("Use the currently signed in account as the target")
        self.s3_use_current_btn.Bind(wx.EVT_BUTTON, self._on_s3_use_current)
        alt_cur_sizer.Add(self.s3_current_lbl, 0, wx.BOTTOM | wx.EXPAND, 8)
        alt_cur_sizer.Add(self.s3_use_current_btn, 0, wx.ALIGN_RIGHT)
        alt_cur_card.content.SetSizer(alt_cur_sizer)
        sizer.Add(alt_cur_card, 0, wx.ALL | wx.EXPAND, 6)

        alt_saved_card = ThemedCard(panel, "Or pick a different saved account", t)
        alt_saved_sizer = wx.BoxSizer(wx.HORIZONTAL)
        self.s3_choice = wx.Choice(alt_saved_card.content)
        self.s3_choice.SetToolTip("Your source account is hidden here so you do not pick it twice")
        self.s3_choice.Bind(wx.EVT_CHOICE, self._on_s3_choice)
        alt_saved_sizer.Add(self.s3_choice, 1, wx.ALIGN_CENTER_VERTICAL)
        alt_saved_card.content.SetSizer(alt_saved_sizer)
        sizer.Add(alt_saved_card, 0, wx.ALL | wx.EXPAND, 6)

        alt_browser_card = ThemedCard(panel, "Or sign in to your target account in the browser", t)
        alt_browser_sizer = wx.BoxSizer(wx.VERTICAL)
        btn_row = wx.BoxSizer(wx.HORIZONTAL)
        self.s3_switch_btn = FlatButton(alt_browser_card.content, "Switch Account (Browser)", t, pad_x=12, pad_y=6)
        self.s3_switch_btn.SetToolTip("Open Epic Games to sign in to the target account")
        self.s3_switch_btn.Bind(wx.EVT_BUTTON, lambda e: self.app.on_switch_browser_account(e))
        self.s3_login_btn = FlatButton(alt_browser_card.content, "Login with Epic (Current)", t, pad_x=12, pad_y=6)
        self.s3_login_btn.SetToolTip("Reuse whichever Epic account is currently signed in on your browser")
        self.s3_login_btn.Bind(wx.EVT_BUTTON, lambda e: self.app.on_login(e))
        btn_row.Add(self.s3_switch_btn, 0, wx.RIGHT, 10)
        btn_row.Add(self.s3_login_btn, 0)
        alt_browser_sizer.Add(btn_row, 0, wx.BOTTOM, 10)

        code_row = wx.BoxSizer(wx.HORIZONTAL)
        code_lbl = wx.StaticText(alt_browser_card.content, label="Authorization Code")
        self.s3_code_input = wx.TextCtrl(alt_browser_card.content, style=wx.TE_PROCESS_ENTER | wx.BORDER_NONE)
        self.s3_code_input.SetHint("Insert authorizationCode here")
        self.s3_code_input.SetToolTip("Copy the text in quotes after authorizationCode in your browser and paste it here")
        self.s3_code_input.Bind(wx.EVT_TEXT_ENTER, self._on_s3_sign_in_code)
        self.s3_code_input.Bind(wx.EVT_TEXT, lambda _e: self._refresh_all_views())
        self.s3_signin_btn = FlatButton(alt_browser_card.content, "Sign In & Continue", t, pad_x=14, pad_y=6)
        self.s3_signin_btn.SetToolTip("Sign in to the target account and continue to review")
        self.s3_signin_btn.Bind(wx.EVT_BUTTON, self._on_s3_sign_in_code)
        code_row.Add(code_lbl, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        code_row.Add(border_wrap(alt_browser_card.content, self.s3_code_input), 1, wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 8)
        code_row.Add(self.s3_signin_btn, 0, wx.ALIGN_CENTER_VERTICAL)
        alt_browser_sizer.Add(code_row, 0, wx.BOTTOM | wx.EXPAND, 6)

        self.s3_hint_lbl = wx.StaticText(
            alt_browser_card.content,
            label="After signing in, copy the text in quotes after authorizationCode and paste it above",
        )
        small_font3 = self.s3_hint_lbl.GetFont()
        small_font3.SetPointSize(max(7, small_font3.GetPointSize() - 1))
        self.s3_hint_lbl.SetFont(small_font3)
        alt_browser_sizer.Add(self.s3_hint_lbl, 0)
        alt_browser_card.content.SetSizer(alt_browser_sizer)
        sizer.Add(alt_browser_card, 0, wx.ALL | wx.EXPAND, 6)

        sizer.AddStretchSpacer(1)

        nav_row = wx.BoxSizer(wx.HORIZONTAL)
        self.s3_back_btn = FlatButton(panel, "← Back", t, pad_x=12, pad_y=5)
        self.s3_back_btn.SetToolTip("Go back to Step 2 (Choose Settings).")
        self.s3_back_btn.Bind(wx.EVT_BUTTON, lambda _e: self._show_step(2))
        nav_row.Add(self.s3_back_btn, 0)
        sizer.Add(nav_row, 0, wx.ALL | wx.EXPAND, 6)

        panel.SetSizer(sizer)
        return panel

    def _build_step4_panel(self, parent: wx.Window) -> wx.Panel:
        t = THEMES[self.app.theme_mode]
        panel = wx.Panel(parent)
        sizer = wx.BoxSizer(wx.VERTICAL)

        intro = wx.StaticText(panel, label="Double check everything, then click Copy Settings to Target")
        font = intro.GetFont()
        font.SetWeight(wx.FONTWEIGHT_BOLD)
        intro.SetFont(font)
        sizer.Add(intro, 0, wx.ALL, 6)

        # Spacious, readable summary card with prominent Copy to Target right inside!
        review_card = ThemedCard(panel, "Review Your Copy", t)
        review_sizer = wx.BoxSizer(wx.VERTICAL)

        bold_font = intro.GetFont()
        self.s4_from_lbl = wx.StaticText(review_card.content, label="Copy from: -")
        self.s4_to_lbl = wx.StaticText(review_card.content, label="Copy to: -")
        self.s4_from_lbl.SetFont(bold_font)
        self.s4_to_lbl.SetFont(bold_font)
        self.s4_file_lbl = wx.StaticText(review_card.content, label="Settings files: -")
        self.s4_alt_existing_lbl = wx.StaticText(review_card.content, label="Target status: Checking...")

        review_sizer.Add(self.s4_from_lbl, 0, wx.BOTTOM | wx.EXPAND, 6)
        review_sizer.Add(self.s4_to_lbl, 0, wx.BOTTOM | wx.EXPAND, 10)
        review_sizer.Add(self.s4_file_lbl, 0, wx.BOTTOM | wx.EXPAND, 6)
        review_sizer.Add(self.s4_alt_existing_lbl, 0, wx.BOTTOM | wx.EXPAND, 16)

        # Prominent action bar directly beneath the summary
        primary_row = wx.BoxSizer(wx.HORIZONTAL)
        self.s4_back_btn = FlatButton(review_card.content, "← Back", t, pad_x=14, pad_y=8)
        self.s4_back_btn.Bind(wx.EVT_BUTTON, lambda _e: self._show_step(3))

        self.s4_upload_btn = FlatButton(review_card.content, "Copy Settings to Target", t, variant="accent", pad_x=28, pad_y=10)
        self.s4_upload_btn.SetToolTip("Opens options to back up target files or save as a preset before copying")
        self.s4_upload_btn.Bind(wx.EVT_BUTTON, self._on_s4_upload)

        self.s4_switch_main_btn = FlatButton(review_card.content, "Switch Back to Source", t, pad_x=14, pad_y=8)
        self.s4_switch_main_btn.Bind(wx.EVT_BUTTON, self._on_s4_switch_back_main)

        self.s4_done_btn = FlatButton(review_card.content, "Done", t, variant="accent", pad_x=22, pad_y=8)
        self.s4_done_btn.Bind(wx.EVT_BUTTON, lambda _e: self.Close())

        primary_row.Add(self.s4_back_btn, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 10)
        primary_row.AddStretchSpacer(1)
        primary_row.Add(self.s4_upload_btn, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 10)
        primary_row.Add(self.s4_switch_main_btn, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 10)
        primary_row.Add(self.s4_done_btn, 0, wx.ALIGN_CENTER_VERTICAL)
        review_sizer.Add(primary_row, 0, wx.BOTTOM | wx.EXPAND, 12)

        sec_row = wx.BoxSizer(wx.HORIZONTAL)
        self.s4_refresh_btn = FlatButton(review_card.content, "Refresh Status", t, pad_x=10, pad_y=4)
        self.s4_refresh_btn.SetToolTip("Refresh both source and target account statuses")
        self.s4_refresh_btn.Bind(wx.EVT_BUTTON, self._on_s4_refresh_status)
        sec_row.Add(self.s4_refresh_btn, 0)
        sec_row.AddStretchSpacer(1)
        review_sizer.Add(sec_row, 0, wx.EXPAND)

        review_card.content.SetSizer(review_sizer)
        sizer.Add(review_card, 0, wx.ALL | wx.EXPAND, 6)

        self.s4_result_lbl = wx.StaticText(panel, label="")
        self.s4_result_lbl.Wrap(680)
        sizer.Add(self.s4_result_lbl, 0, wx.LEFT | wx.RIGHT | wx.TOP | wx.EXPAND, 10)
        panel.SetSizer(sizer)
        return panel

    def set_progress(self, current: int, total: int) -> None:
        if total <= 0:
            self.progress_gauge.Hide()
        else:
            self.progress_gauge.SetRange(total)
            self.progress_gauge.SetValue(min(current, total))
            self.progress_gauge.Show()
        self._root_panel.Layout()

    def _set_s4_result(self, text: str, level: str = "fg") -> None:
        self._s4_result_level = level
        self.s4_result_lbl.SetLabel(text)
        self.s4_result_lbl.Wrap(680)
        t = THEMES[self.app.theme_mode]
        self.s4_result_lbl.SetForegroundColour(wx.Colour(t[level]))
        self.s4_result_lbl.Refresh()

    def _update_step_header_styles(self) -> None:
        for idx, tab in enumerate(self._step_tabs, start=1):
            base = self.STEP_TITLES[idx - 1]
            clickable = self._can_jump_to_step(idx)
            if idx == self.step:
                tab.set_state("active", base)
            elif idx < self.step:
                tab.set_state("done", f"✓ {base}")
            elif clickable:
                tab.set_state("ready", base)
            else:
                tab.set_state("locked", base)
        self._nav_prev_btn.Enable(self.step > 1 and self._can_jump_to_step(self.step - 1))
        self._nav_next_btn.Enable(self.step < len(self.STEP_TITLES) and self._can_jump_to_step(self.step + 1))

    def apply_theme_mode(self, mode: str) -> None:
        t = THEMES[mode]
        apply_theme(self, mode)
        self._update_step_header_styles()
        self.s4_result_lbl.SetForegroundColour(wx.Colour(t[self._s4_result_level]))
        self.s2_backup_dir_lbl.SetForegroundColour(wx.Colour(t["muted"]))
        self.s1_hint_lbl.SetForegroundColour(wx.Colour(t["muted"]))
        self.s3_hint_lbl.SetForegroundColour(wx.Colour(t["muted"]))
        rerender_colored_log(self.guide_log, self._guide_log_history, mode)
        self.Refresh()
        self.Update()

    def append_log(self, message: str) -> None:
        timestamp = format_local_time()
        tag, level, body = parse_log_message(message)
        append_log_entry(self._guide_log_history, self.guide_log, timestamp, tag, level, body, self.app.theme_mode)

    def _on_close(self, _event) -> None:
        self.app._on_wizard_closed()
        self.Destroy()

    def _show_step(self, step: int) -> None:
        self.step = step
        for idx, panel in enumerate(self._step_panels, start=1):
            panel.Show(idx == step)
            # On Step 4, let Activity Log expand to eliminate the awkward empty gap
            self._step_sizers[idx - 1].SetProportion(0 if step == 4 else 1)
        self._log_card_item.SetProportion(1 if step == 4 else 0)
        self._update_step_header_styles()

        if step == 4:
            self._update_step4_details()

        self._refresh_all_views()
        self._root_panel.Layout()
        self.Layout()

    def _refresh_code_highlights(self) -> None:
        s1_valid = extract_code_from_input(self.s1_code_input.GetValue()) is not None
        s3_valid = extract_code_from_input(self.s3_code_input.GetValue()) is not None
        self.s1_signin_btn.set_highlight(s1_valid and not self.app._busy)
        self.s3_signin_btn.set_highlight(s3_valid and not self.app._busy)

    def _refresh_s2_file_choices(self, force_from_app: bool = False) -> None:
        # Preserve checked selections across tab switches for the whole Sync Guide lifetime
        current_checked = set(self._get_checked_s2_filenames()) or set(self._s2_checked_names)
        cur_id = self.app.auth.get_credentials()[1]
        if not force_from_app and self._s2_file_names and cur_id != self.main_account_id:
            # Keep cached source account file list when currently viewing target account
            return
        include_restricted = not self.app.filter_restricted

        self._s2_file_names = []
        labels: List[str] = []
        checked_indices = set()
        for entry in self.app.cloud_files:
            filename = str(entry.get("uniqueFilename", "")).strip()
            if not filename or not filename.lower().endswith(".sav"):
                continue
            if not include_restricted and not self.app.cloud.is_file_allowed(filename):
                continue
            idx = len(self._s2_file_names)
            self._s2_file_names.append(filename)
            labels.append(format_settings_file_label(filename))
            if filename in current_checked:
                checked_indices.add(idx)

        if self._active_profile and self._active_profile.get("mode") == "selected" and not current_checked:
            wanted = {f.lower() for f in (self._active_profile.get("filenames") or [])}
            for idx, name in enumerate(self._s2_file_names):
                if name.lower() in wanted:
                    checked_indices.add(idx)
        elif self.batch_kind == "all" and not current_checked and self._s2_file_names:
            checked_indices = set(range(len(self._s2_file_names)))

        self._s2_checked_names = [self._s2_file_names[i] for i in sorted(checked_indices)]
        self.s2_checklist.set_items(labels, checked_indices)

    def _get_checked_s2_filenames(self) -> List[str]:
        indices = self.s2_checklist.get_checked_indices()
        return [self._s2_file_names[i] for i in indices if 0 <= i < len(self._s2_file_names)]

    def _refresh_choices(self) -> None:
        accounts = self.app.store.list_accounts()
        key = tuple((a.get("account_id"), a.get("display_name")) for a in accounts)
        if key == self._cached_account_key and self.main_account_id == self._cached_main_for_choices:
            return
        self._cached_account_key = key
        self._cached_main_for_choices = self.main_account_id

        # Step 1 saved accounts — preserve selected source account when revisiting
        self.s1_choice.Clear()
        self._step1_choice_ids = []
        s1_sel = 0
        if not accounts:
            self.s1_choice.Append("(No saved accounts yet)")
        else:
            self.s1_choice.Append("Select a saved source account...")
            for entry in accounts:
                acc_id = entry.get("account_id") or ""
                self.s1_choice.Append(format_account_label(acc_id, entry.get("display_name")))
                self._step1_choice_ids.append(acc_id)
                if self.main_account_id and acc_id == self.main_account_id:
                    s1_sel = len(self._step1_choice_ids)
        self.s1_choice.SetSelection(s1_sel)

        # Step 3 saved accounts — HIDE source account and preserve selected target account
        other_accounts = [
            entry for entry in accounts
            if not (self.main_account_id and entry.get("account_id") == self.main_account_id)
        ]
        self.s3_choice.Clear()
        self._step3_choice_ids = []
        s3_sel = 0
        if not other_accounts:
            self.s3_choice.Append("(No other saved accounts yet)")
        else:
            self.s3_choice.Append("Select a different target account...")
            for entry in other_accounts:
                acc_id = entry.get("account_id") or ""
                self.s3_choice.Append(format_account_label(acc_id, entry.get("display_name")))
                self._step3_choice_ids.append(acc_id)
                if self.alt_account_id and acc_id == self.alt_account_id:
                    s3_sel = len(self._step3_choice_ids)
        self.s3_choice.SetSelection(s3_sel)

    def _update_step4_details(self) -> None:
        self.s4_from_lbl.SetLabel(f"Copy from:  {self.main_label or '-'}")
        self.s4_to_lbl.SetLabel(f"Copy to:  {self.alt_label or '-'}")
        target_by_lower = {
            str(entry.get("uniqueFilename", "")).lower(): entry
            for entry in self.app.cloud_files
            if entry.get("uniqueFilename")
        }
        if self.bulk_mode:
            names = [format_settings_file_label(fn) for _, fn in self.bulk_files]
            mode_tag = "All device settings" if self.batch_kind == "all" else "Selected settings"
            self.s4_file_lbl.SetLabel(f"{mode_tag} ({len(names)}):  " + ", ".join(names))
            self.s4_file_lbl.Wrap(660)
            existing_count = 0
            identical_count = 0
            for path, filename in self.bulk_files:
                entry = target_by_lower.get(filename.lower())
                if entry is not None:
                    existing_count += 1
                    if file_matches_cloud_entry(path, entry) is True:
                        identical_count += 1
            if existing_count:
                extra = f" ({identical_count} already the same)" if identical_count else ""
                self.s4_alt_existing_lbl.SetLabel(
                    f"Target already has {existing_count} matching file(s){extra}."
                )
            else:
                self.s4_alt_existing_lbl.SetLabel("No matching files on target yet — all will be added as new.")
        else:
            self.s4_file_lbl.SetLabel(f"Settings file:  {format_settings_file_label(self.local_filename)}")
            found = target_by_lower.get(self.local_filename.lower())
            self.alt_existing_file = found
            if found:
                name = str(found.get("uniqueFilename", self.local_filename))
                same = file_matches_cloud_entry(self.local_file_path, found) if self.local_file_path else None
                if same is True:
                    self.s4_alt_existing_lbl.SetLabel(
                        f"Target already has {format_settings_file_label(name)} — already the same (can skip)."
                    )
                elif same is False:
                    self.s4_alt_existing_lbl.SetLabel(
                        f"Target already has {format_settings_file_label(name)} — will be updated."
                    )
                else:
                    self.s4_alt_existing_lbl.SetLabel(f"Target already has {format_settings_file_label(name)}.")
            else:
                self.s4_alt_existing_lbl.SetLabel(
                    f"No matching file on target — {format_settings_file_label(self.local_filename)} will be added as new."
                )

    def _refresh_all_views(self) -> None:
        busy = self.app._busy
        authed = self.app.auth.is_authenticated()
        snap = self.app.auth.get_session_snapshot()
        cur_id = snap.get("account_id")
        cur_label = format_account_label(cur_id, snap.get("display_name"))

        self._refresh_choices()
        self._update_step_header_styles()

        # Step 1 — only highlight Sign In & Continue when a valid code is pasted
        s1_code_ready = extract_code_from_input(self.s1_code_input.GetValue()) is not None
        no_s1_accounts = not authed and not self._step1_choice_ids
        if no_s1_accounts:
            self.s1_switch_btn.SetLabel("Choose Account")
            update_tooltip(self, self.s1_switch_btn, "No saved accounts found yet. Open Epic Games to choose an account")
        else:
            self.s1_switch_btn.SetLabel("Switch Account (Browser)")
            update_tooltip(self, self.s1_switch_btn, "Open Epic Games to choose a different account in your browser")
        self.s1_current_lbl.SetLabel(
            f"Currently signed in: {cur_label}" if authed else "Not signed in. Pick a saved account or sign in below"
        )
        self.s1_use_current_btn.Enable((not busy) and authed)
        self.s1_use_current_btn.set_highlight((not busy) and authed and (not s1_code_ready))
        self.s1_switch_btn.set_highlight((not busy) and no_s1_accounts and (not s1_code_ready))
        self.s1_signin_btn.set_highlight((not busy) and s1_code_ready)
        self.s1_choice.Enable((not busy) and bool(self._step1_choice_ids))
        self.s1_login_btn.Enable(not busy)
        self.s1_switch_btn.Enable(not busy)
        self.s1_signin_btn.Enable(not busy)

        # Step 2 — KEEP checklist editable when going back from Step 3/4!
        self.s2_main_lbl.SetLabel(f"Copying from: {self.main_label or '-'}")
        has_source_files = bool(self._s2_file_names)
        on_main = authed and cur_id == self.main_account_id
        can_source_saved = bool(self.main_account_id and self.app.store.get_account(self.main_account_id))
        source_usable = on_main or (has_source_files and can_source_saved)
        self._s2_checked_names = self._get_checked_s2_filenames()
        checked_count = len(self._s2_checked_names)
        self.s2_copy_selected_btn.SetLabel(f"Device Settings Checked ({checked_count})")
        self.s2_refresh_btn.Enable((not busy) and on_main)
        self.s2_checklist.Enable((not busy) and has_source_files)
        self.s2_sel_all_btn.Enable((not busy) and has_source_files)
        self.s2_sel_clear_btn.Enable((not busy) and checked_count > 0)
        can_checked = (not busy) and source_usable and checked_count > 0
        can_all = (not busy) and source_usable and has_source_files
        self.s2_copy_selected_btn.Enable(can_checked)
        self.s2_copy_all_btn.Enable(can_all)
        self.s2_copy_selected_btn.set_highlight(can_checked)
        self.s2_copy_all_btn.set_highlight(can_all and not can_checked)
        self.s2_browse_btn.Enable(not busy)
        self.s2_back_btn.Enable(not busy)
        self.s2_local_btn.Enable(not busy)

        # Step 3 — only highlight Sign In & Continue when a valid code is pasted
        s3_code_ready = extract_code_from_input(self.s3_code_input.GetValue()) is not None
        if self.bulk_mode:
            tag = "All device settings" if self.batch_kind == "all" else "Selected settings"
            self.s3_summary_lbl.SetLabel(f"From: {self.main_label or '-'}  |  {tag} ({len(self.bulk_files)})")
        else:
            self.s3_summary_lbl.SetLabel(
                f"From: {self.main_label or '-'}  |  Ready: {format_settings_file_label(self.local_filename)}"
            )
        alt_ready = authed and cur_id is not None and cur_id != self.main_account_id
        no_s3_accounts = (not alt_ready) and (not self._step3_choice_ids)
        if no_s3_accounts:
            self.s3_switch_btn.SetLabel("Choose Account")
            update_tooltip(self, self.s3_switch_btn, "No other saved accounts found. Open Epic Games to choose a target account")
        else:
            self.s3_switch_btn.SetLabel("Switch Account (Browser)")
            update_tooltip(self, self.s3_switch_btn, "Open Epic Games to sign in to the target account")
        if not authed:
            self.s3_current_lbl.SetLabel("Not signed in. Choose a target account below")
        elif cur_id == self.main_account_id:
            self.s3_current_lbl.SetLabel("Still signed in to the source account. Choose a different target below")
        else:
            self.s3_current_lbl.SetLabel(f"Ready to copy to: {cur_label}")
        self.s3_use_current_btn.Enable((not busy) and alt_ready)
        self.s3_use_current_btn.set_highlight((not busy) and alt_ready and (not s3_code_ready))
        self.s3_switch_btn.set_highlight((not busy) and no_s3_accounts and (not s3_code_ready))
        self.s3_signin_btn.set_highlight((not busy) and s3_code_ready)
        self.s3_choice.Enable((not busy) and bool(self._step3_choice_ids))
        self.s3_switch_btn.Enable(not busy)
        self.s3_login_btn.Enable(not busy)
        self.s3_signin_btn.Enable(not busy)
        self.s3_back_btn.Enable(not busy)

        # Step 4
        on_alt = authed and cur_id == self.alt_account_id and cur_id != self.main_account_id
        can_upload = (not busy) and on_alt and (bool(self.bulk_files) if self.bulk_mode else bool(self.local_file_path))
        self.s4_refresh_btn.Enable((not busy) and bool(self.main_account_id or self.alt_account_id) and (not self.upload_done))
        self.s4_back_btn.Show(not self.upload_done)
        self.s4_back_btn.Enable(not busy)
        self.s4_upload_btn.Show(not self.upload_done)
        self.s4_upload_btn.Enable(can_upload)
        self.s4_upload_btn.set_highlight(can_upload)

        has_main_saved = bool(self.main_account_id and self.app.store.get_account(self.main_account_id))
        self.s4_switch_main_btn.Show(self.upload_done)
        self.s4_switch_main_btn.Enable((not busy) and has_main_saved)
        self.s4_done_btn.Show(self.upload_done)
        self.s4_done_btn.Enable(not busy)

        self.backup_restore_btn.Show(bool(scan_backups()))
        self._refresh_code_highlights()
        self._root_panel.Layout()

    def _lock_main_and_advance(self) -> None:
        snap = self.app.auth.get_session_snapshot()
        new_id = snap.get("account_id")
        if not new_id:
            return
        # Preserve existing selections if user revisited Step 1 and kept the SAME source account
        if new_id == self.main_account_id and (self._s2_file_names or self.bulk_files or self.local_file_path):
            self._show_step(2)
            return
        self.main_account_id = new_id
        self.main_display_name = snap.get("display_name")
        self.main_label = format_account_label(new_id, snap.get("display_name"))
        self.local_file_path = None
        self.local_file_size = 0
        self.bulk_mode = False
        self.batch_kind = "single"
        self.bulk_files = []
        self._s2_checked_names = []
        self._cached_main_for_choices = None
        self._refresh_s2_file_choices(force_from_app=True)
        self.append_log(f"Source account selected: {self.main_label}")
        self._show_step(2)

    def _lock_alt_and_advance(self) -> None:
        snap = self.app.auth.get_session_snapshot()
        cur_id = snap.get("account_id")
        if not cur_id:
            return
        if cur_id == self.main_account_id:
            self.append_log("That's the same as your source account. Please choose a different account.")
            self._refresh_all_views()
            return
        if cur_id == self.alt_account_id and not self.upload_done:
            self._show_step(4)
            return
        self.alt_account_id = cur_id
        self.alt_display_name = snap.get("display_name")
        self.alt_label = format_account_label(cur_id, snap.get("display_name"))
        self.alt_existing_file = None
        self.upload_done = False
        self.last_backup_path = None
        self._cached_main_for_choices = None
        self._set_s4_result("", "fg")
        self.append_log(f"Target account selected: {self.alt_label}")
        self._show_step(4)

    def _on_s1_use_current(self, _event) -> None:
        if not self.app.auth.is_authenticated() or self.app._busy:
            return
        self._lock_main_and_advance()
        if not self.app.cloud_files:
            self.app.on_refresh_files(None)

    def _on_s1_choice(self, _event) -> None:
        if self.app._busy:
            return
        idx = self.s1_choice.GetSelection() - 1
        if not (0 <= idx < len(self._step1_choice_ids)):
            return
        acc_id = self._step1_choice_ids[idx]
        if self.app.auth.is_authenticated() and self.app.auth.get_credentials()[1] == acc_id:
            self._lock_main_and_advance()
            return
        self._awaiting_auth_for_step = 1
        self.append_log("Loading source account...")
        self.app.switch_to_saved_account_by_id(acc_id)

    def _on_s1_sign_in_code(self, _event) -> None:
        raw = self.s1_code_input.GetValue().strip()
        if not raw:
            self.append_log("Paste the redirect link or code first.")
            return
        self._awaiting_auth_for_step = 1
        if self.app.authenticate_with_raw_input(raw):
            self.s1_code_input.Clear()
        else:
            self._awaiting_auth_for_step = None

    def _on_s2_refresh(self, _event) -> None:
        self.app.on_refresh_files(None)

    def _on_s2_browse(self, _event) -> None:
        current = self.s2_save_path_input.GetValue().strip() or str(get_backups_dir())
        with wx.DirDialog(
            self,
            "Choose where backups are saved",
            defaultPath=current,
            style=wx.DD_DEFAULT_STYLE,
        ) as dlg:
            if dlg.ShowModal() == wx.ID_CANCEL:
                return
            self._custom_backup_dir = dlg.GetPath()
            self.s2_save_path_input.SetValue(self._custom_backup_dir)

    def _get_backup_base_dir(self) -> Path:
        raw = self.s2_save_path_input.GetValue().strip()
        if raw:
            return Path(raw)
        return get_backups_dir()

    def _on_s2_use_local(self, _event) -> None:
        with wx.FileDialog(
            self,
            "Choose a settings file from this PC",
            wildcard="SAV files (*.sav;*.Sav)|*.sav;*.Sav|All files (*.*)|*.*",
            style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST,
        ) as dlg:
            if dlg.ShowModal() == wx.ID_CANCEL:
                return
            chosen = dlg.GetPath()
        basename = os.path.basename(chosen)
        allow_restricted = not self.app.filter_restricted
        if not self.app.cloud.is_file_allowed(basename, allow_restricted=allow_restricted):
            self.append_log(f"'{basename}' is restricted. Untick 'Hide restricted files' on the main window to allow it.")
            return
        try:
            size = os.path.getsize(chosen)
        except OSError as err:
            self.append_log(f"Could not read file: {err}")
            return
        self.bulk_mode = False
        self.batch_kind = "single"
        self.bulk_files = []
        self.local_file_path = chosen
        self.local_filename = basename
        self.local_file_size = size
        self.append_log(f"Using file from PC: {basename} ({format_size(size)})")
        self._show_step(3)

    def _stage_source_files(self, filenames: List[str], batch_kind: str) -> None:
        source_id = self.main_account_id
        if not source_id:
            self.append_log("Choose a source account first")
            return
        if self.app.auth.get_credentials()[1] != source_id:
            if not self.app.store.get_account(source_id):
                self.append_log("Source account is no longer signed in. Please sign in again")
                return
            self._pending_reselect = (list(filenames), batch_kind)
            self._awaiting_auth_for_step = 2
            self.append_log("Switching back to source account to update your selection...")
            self.app.switch_to_saved_account_by_id(source_id)
            return
        self.append_log(f"Preparing {len(filenames)} settings file(s) from {self.main_label}...")
        self.app.start_wizard_bulk_download(
            source_id,
            filenames,
            self.main_display_name or self.main_label or source_id,
            batch_kind=batch_kind,
            allow_restricted=(not self.app.filter_restricted),
            backups_root=self._get_backup_base_dir(),
        )

    def _on_s2_copy_selected(self, _event) -> None:
        if self.app._busy:
            return
        filenames = self._get_checked_s2_filenames()
        if not filenames:
            self.append_log("Check at least one settings file first")
            return
        self._stage_source_files(filenames, batch_kind="selected")

    def _on_s2_copy_all(self, _event) -> None:
        if self.app._busy:
            return
        filenames = list(self._s2_file_names)
        if not filenames:
            self.append_log("No settings files found on the source account")
            return
        file_list_text = "\n".join(f"• {format_settings_file_label(fn)}" for fn in filenames)
        msg = (
            f"This will copy all {len(filenames)} device settings files from {self.main_label}:\n\n"
            f"{file_list_text}\n\n"
            "Do you want to continue?"
        )
        with ThemedConfirmDialog(
            self,
            title="Copy All Device Settings",
            message=msg,
            mode=self.app.theme_mode,
            confirm_label="Continue",
            cancel_label="Go Back",
        ) as dlg:
            if dlg.ShowModal() != wx.ID_YES:
                return
        self._stage_source_files(filenames, batch_kind="all")

    def _on_s3_use_current(self, _event) -> None:
        if not self.app.auth.is_authenticated() or self.app._busy:
            return
        self._lock_alt_and_advance()
        if self.step == 4 and not self.app.cloud_files:
            self.app.on_refresh_files(None)

    def _on_s3_choice(self, _event) -> None:
        if self.app._busy:
            return
        idx = self.s3_choice.GetSelection() - 1
        if not (0 <= idx < len(self._step3_choice_ids)):
            return
        acc_id = self._step3_choice_ids[idx]
        if self.app.auth.is_authenticated() and self.app.auth.get_credentials()[1] == acc_id:
            self._lock_alt_and_advance()
            return
        self._awaiting_auth_for_step = 3
        self.append_log("Loading target account...")
        self.app.switch_to_saved_account_by_id(acc_id)

    def _on_s3_sign_in_code(self, _event) -> None:
        raw = self.s3_code_input.GetValue().strip()
        if not raw:
            self.append_log("Paste the redirect link or code first.")
            return
        self._awaiting_auth_for_step = 3
        if self.app.authenticate_with_raw_input(raw):
            self.s3_code_input.Clear()
        else:
            self._awaiting_auth_for_step = None

    def _on_s4_refresh_status(self, _event) -> None:
        if self.app._busy:
            return
        self.append_log("Refreshing source and target account status...")
        self.app.start_refresh_source_and_target(
            source_id=self.main_account_id,
            target_id=self.alt_account_id,
        )

    def _on_s4_upload(self, _event) -> None:
        if self.app._busy or self.upload_done:
            return
        if self.bulk_mode:
            missing = [filename for path, filename in self.bulk_files if not os.path.isfile(path)]
            if missing:
                self.append_log(f"File is missing: {format_settings_file_label(missing[0])}. Go back to Choose Settings and try again")
                return
        elif not self.local_file_path or not os.path.isfile(self.local_file_path):
            self.append_log("File is missing. Go back to Choose Settings and select it again")
            return
        cur_id = self.app.auth.get_credentials()[1]
        if cur_id != self.alt_account_id or cur_id == self.main_account_id:
            self.append_log("Wrong account active. Please sign in to the target account first")
            return

        default_name = f"{self.main_display_name or self.main_account_id} to {self.alt_display_name or self.alt_account_id}"
        with ThemedSyncOptionsDialog(
            self,
            target_label=self.alt_label or self.alt_account_id or "target account",
            default_preset_name=default_name,
            mode=self.app.theme_mode,
        ) as dlg:
            if dlg.ShowModal() != wx.ID_OK:
                return
            backup_alt, save_preset, preset_name = dlg.get_options()

        if save_preset and self.main_account_id and self.alt_account_id:
            src_rec = self.app.store.get_account(self.main_account_id) or {}
            tgt_rec = self.app.store.get_account(self.alt_account_id) or {}
            filenames = [fn for _, fn in self.bulk_files] if self.bulk_mode else [self.local_filename]
            mode = self.batch_kind if self.bulk_mode else "single"
            saved, err = self.app.profiles.save_profile(
                name=preset_name or default_name,
                source_account_id=self.main_account_id,
                source_display_name=self.main_display_name or src_rec.get("display_name"),
                target_account_id=self.alt_account_id,
                target_display_name=self.alt_display_name or tgt_rec.get("display_name"),
                mode=mode,
                filenames=filenames,
                backup_target=backup_alt,
                ttl_days=DEFAULT_PROFILE_TTL_DAYS,
                source_refresh_expires_at=src_rec.get("refresh_expires_at"),
                target_refresh_expires_at=tgt_rec.get("refresh_expires_at"),
            )
            self.app._update_optional_buttons()
            if saved:
                self.append_log(f"Saved preset '{saved['name']}'")
            elif err:
                self.append_log(f"Could not save preset: {err}")

        alt_existing_name = (
            str(self.alt_existing_file.get("uniqueFilename"))
            if self.alt_existing_file and self.alt_existing_file.get("uniqueFilename")
            else None
        )
        alt_hint = self.alt_display_name or self.alt_account_id or "alt"

        self._set_s4_result("Copying settings...", "fg")
        self.append_log(f"Copying settings from {self.main_label} to {self.alt_label}...")
        self.app.start_wizard_sync_upload(
            main_account_id=self.main_account_id or "",
            alt_account_id=self.alt_account_id or "",
            alt_hint=alt_hint,
            local_path=self.local_file_path,
            local_filename=self.local_filename,
            alt_existing_name=alt_existing_name,
            backup_alt=backup_alt,
            bulk_files=self.bulk_files if self.bulk_mode else None,
            source_label=self.main_label or self.main_account_id or "Source account",
            target_label=self.alt_label or self.alt_account_id or "Target account",
            source_display_name=self.main_display_name,
            target_display_name=self.alt_display_name,
            skip_identical=True,
            allow_restricted=(not self.app.filter_restricted),
            backups_root=self._get_backup_base_dir(),
        )

    def _on_s4_switch_back_main(self, _event) -> None:
        if not self.main_account_id:
            return
        self.append_log(f"Switching back to {self.main_label}...")
        self.app.switch_to_saved_account_by_id(self.main_account_id)

    def on_app_event(self, kind: str, payload: Optional[Dict] = None) -> None:
        data = payload or {}
        if kind == "accounts_changed":
            self._cached_account_key = None
            self._refresh_all_views()
            return
        if kind == "progress":
            self.set_progress(int(data.get("current", 0)), int(data.get("total", 0)))
            return
        if kind == "auth_succeeded":
            target_step = self._awaiting_auth_for_step
            self._awaiting_auth_for_step = None
            if target_step == 1:
                self._awaiting_list_for_step = 1
                self.append_log("Signed in. Loading settings files...")
            elif target_step == 2 and self._pending_reselect:
                files, kind = self._pending_reselect
                self._pending_reselect = None
                self.app.start_wizard_bulk_download(
                    self.main_account_id or "",
                    files,
                    self.main_display_name or self.main_label or "source",
                    batch_kind=kind,
                    allow_restricted=(not self.app.filter_restricted),
                    backups_root=self._get_backup_base_dir(),
                )
            elif target_step == 3:
                cur_id = self.app.auth.get_credentials()[1]
                if cur_id == self.main_account_id:
                    self.append_log("That sign-in matched your source account. Sign in to a different target account.")
                else:
                    self._awaiting_list_for_step = 3
                    self.append_log("Signed in to target. Checking its current files...")
        elif kind == "auth_failed":
            self._awaiting_auth_for_step = None
            self._awaiting_list_for_step = None
            self.append_log(f"Auth failed: {data.get('message', 'Sign-in failed.')}")
        elif kind == "session_expired":
            self._awaiting_auth_for_step = None
            self._awaiting_list_for_step = None
            self.append_log(SESSION_EXPIRED_STATUS)
        elif kind == "list_files_done":
            pending = self._awaiting_list_for_step
            self._awaiting_list_for_step = None
            if pending == 1 or self.step == 2:
                self._refresh_s2_file_choices()
            if pending == 1 and self.step == 1:
                self._lock_main_and_advance()
                return
            if pending == 3 and self.step == 3:
                self._lock_alt_and_advance()
                return
            if self.step == 4:
                self._update_step4_details()
        elif kind == "wizard_bulk_download_done":
            self.set_progress(0, 0)
            if data.get("success"):
                self.bulk_mode = True
                self.batch_kind = str(data.get("batch_kind") or "all")
                self.bulk_files = list(data.get("files", []))
                self._s2_checked_names = [fn for _, fn in self.bulk_files]
                self.local_file_path = None
                self.local_file_size = 0
                if self.batch_kind == "all":
                    self.s2_checklist.set_all_checked(True)
                self.append_log(
                    f"Ready to copy {len(self.bulk_files)} settings file(s) from {self.main_label}."
                )
                self._show_step(3)
                return
            self.append_log(f"Could not prepare settings files: {data.get('message', 'Unknown error')}")
        elif kind == "wizard_download_done":
            self.set_progress(0, 0)
            if data.get("success"):
                self.bulk_mode = False
                self.batch_kind = "single"
                self.bulk_files = []
                self.local_file_path = str(data.get("save_path", ""))
                self.local_filename = str(data.get("filename", "ClientSettings.Sav"))
                self.local_file_size = int(data.get("size", 0))
                self.append_log(
                    f"Downloaded {self.local_filename} ({format_size(self.local_file_size)})"
                )
                self._show_step(3)
                return
            self.append_log(f"Download failed: {data.get('message', 'Unknown error')}")
        elif kind == "wizard_upload_done":
            self.set_progress(0, 0)
            if data.get("completed"):
                self.upload_done = True
                self.last_backup_path = data.get("backup_path")
                completed_ok = bool(data.get("success"))
                result_summary = str(data.get("message", "Copy complete.")).splitlines()[0]
                self._set_s4_result(result_summary, "ok" if completed_ok else "warn")
                self.append_log(str(data.get("message", "Done.")))
            else:
                self._set_s4_result(f"Copy stopped: {data.get('message', 'Unknown error')}", "err")
                self.append_log(f"Copy stopped: {data.get('message', 'Unknown error')}")
        self._refresh_all_views()
