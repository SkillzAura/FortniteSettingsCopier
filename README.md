# Fortnite Cloud Settings Sync (v6)

Modular refactor + compiled single-file edition of `FortniteCloudSettingsSync_fixed-v5.pyw`.
All data files (`accounts.json`, `backups/`, `settings.json`, `sync_profiles.json`) remain in the script/executable directory (**not** AppData).

## Running

- **Single-file compiled script (recommended):**
  Run `FortniteCloudSettingsSync_v6.pyw` directly (or `pyw FortniteCloudSettingsSync_v6.pyw`).
- **From modular source:**
  `python main.py`

## Rebuilding the single file

```powershell
python build_onefile.py
```

Pass `--exe` if you have PyInstaller installed and want a single `.exe`.

## What's New in v6

- **Bug Fixes:**
  - Resets `bulk_mode` / `bulk_files` in Sync Guide when switching back from **Copy All** to a single downloaded or local file.
  - Fixes `ThemedTextContextMenu` stale Cut/Copy/Undo/Select All states (rebuilt per right-click) and positions before showing.
  - Fixes Sync Guide failure message (no longer logs `"Copied ..."` when upload fails) and premature `"Proceeding carefully."` log.
  - Syncs `ListHeaderBar` column widths with `wx.ListCtrl` and adds click-to-sort + search filtering.
  - Cancels/hides custom tooltips on mouse click or control destroy.
  - Preserves directory path when typing a folder into the Step 2 save path box.
- **Security & Reliability:**
  - Windows DPAPI encryption for saved tokens in `accounts.json` (with automatic migration from legacy plaintext tokens).
  - Single-attempt OAuth token POSTs (never auto-retries single-use Epic authorization codes).
  - Brief exponential backoff retries on idempotent GET requests (`429`/`5xx`/timeouts) with a pooled `requests.Session()`.
  - One-shot silent `refresh_token` refresh on mid-session HTTP 401 before prompting browser login.
  - Upload guards against empty (0-byte) or oversized files, streamed download cap, and SHA-256/SHA-1 skip-identical option.
  - Parallel token revocation on **Remove All Saved Accounts**.
  - Preserves the exact `on_remove_account` mechanism for **Remove Selected Account**.
- **Features:**
  - **Backup / Restore Manager** with `backup_meta.json` tracking source & target account names, reason, date, size, and SHA-256.
  - **Selective Multi-File Checkboxes** in Sync Guide Step 2 (kept separate from **Copy All Device Settings →**).
  - **Optional Sync Profiles** with explicit source/target account names and automatic expiry tied to preset TTL and linked account tokens.
  - **Persisted Preferences** (`settings.json`), progress bars for bulk operations, and bounded log history.
  - **Keyboard Shortcuts:** `F5` Refresh, `Ctrl+S` Download, `Ctrl+U` Upload, `Esc` Close dialogs (intentionally **no Delete keybind**).
