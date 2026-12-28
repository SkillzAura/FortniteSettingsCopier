# Fortnite Settings Copier

Copy, transfer, backup, and share Fortnite **keybinds, sensitivity, and cloud settings** (`ClientSettings.sav`) between Epic Games accounts. Easily apply your main account's settings to alt accounts or load another player's config.

> Revamped fork of [GreenBeanGravy/FortniteCloudSettingsSync](https://github.com/GreenBeanGravy/FortniteCloudSettingsSync).

---

## Features

- **Main-to-Alt Transfer (Sync Guide):** Copy your settings from one Epic account to another, with selective multi-file checkboxes or a full **Copy All Device Settings** option.
- **Backup & Restore Manager:** Tracks saved backups in `backup_meta.json` with source/target account names, date, reason, file size, and SHA-256 hash so you can roll back safely.
- **Optional Sync Profiles:** Save reusable source/target profiles with automatic expiry tied to linked account tokens.
- **Security & Reliability:**
  - Windows DPAPI encryption for saved tokens in `accounts.json` (with automatic migration from legacy plaintext tokens).
  - Single-attempt OAuth token requests and silent `refresh_token` handling before prompting a browser login.
  - Upload guards against empty (0-byte) or oversized files, plus a SHA-256/SHA-1 skip-identical option.
  - Parallel token revocation on **Remove All Saved Accounts**.
- **Portable Storage:** All data files (`accounts.json`, `backups/`, `settings.json`, `sync_profiles.json`) stay in the script/executable folder—**not** in `AppData`.
- **Keyboard Shortcuts:** `F5` Refresh · `Ctrl+S` Download · `Ctrl+U` Upload · `Esc` Close dialogs.

---

## Quick Start

1. Download **`FortniteCloudSettingsSync_v6.pyw`** from the **[Releases](../../releases)** tab (or directly from this repo) and place it in its **own dedicated folder**.
2. Install dependencies:
   ```powershell
   pip install -r requirements.txt
   ```
3. Double-click `FortniteCloudSettingsSync_v6.pyw` (or run `pyw FortniteCloudSettingsSync_v6.pyw`).

### Run from Source

```powershell
python main.py
```

### Rebuild the Single File

```powershell
python build_onefile.py
```

Pass `--exe` if you have PyInstaller installed and want a standalone `.exe`.

---

## Security Warning

After logging in, your local data stays inside the app folder (`accounts.json`, `settings.json`, `sync_profiles.json`, and `backups/`). **Do not zip, share, or upload your copy of this folder after logging in**, even though tokens are DPAPI-encrypted on Windows.

---

## Credits & Disclaimer

- Original project by **[GreenBeanGravy](https://github.com/GreenBeanGravy/FortniteCloudSettingsSync)**.
- Not affiliated with or endorsed by Epic Games. Use at your own risk.
