# Fortnite Settings Copier

Copy, transfer, back up, and share Fortnite **keybinds, sensitivity, and cloud settings** (`ClientSettings.sav`) between Epic Games accounts. Easily apply your main account's settings to alt accounts or load another player's config.

> Revamped fork of [GreenBeanGravy/FortniteCloudSettingsSync](https://github.com/GreenBeanGravy/FortniteCloudSettingsSync).

---

## Features

- **Guided Transfer (Sync Guide):** Step-by-step transfer from a source account to a target account with clickable step tabs (`Source Account` → `Choose Settings` → `Target Account` → `Upload Settings`), selective multi-file checkboxes, or a full **Copy All Device Settings** option.
- **Built-In Auto-Updater:** Checks GitHub for new releases on startup (toggleable with the **Auto-update** checkbox), supports one-click updates, and keeps your `config/` data untouched.
- **Backup & Restore Manager:** Prompts before downloading, uploading, or copying so you can back up first or skip. Tracks saved backups in `backup_meta.json` with account names, date, reason, file size, and SHA-256 hash for safe rollbacks.
- **Saved Presets:** Save reusable source/target setups right before copying, with automatic cleanup when linked account logins expire.
- **Automatic Expired Account Cleanup:** Detects and removes expired accounts on startup or mid-session and automatically switches to another valid saved account (temporary network hiccups won't remove your accounts).
- **Security & Reliability:**
  - Windows DPAPI encryption for saved tokens in `config/accounts.json` (with automatic migration from legacy plaintext tokens).
  - Single-attempt OAuth token requests and silent `refresh_token` handling before prompting a browser login.
  - Upload guards against empty (0-byte) or oversized files, plus automatic skipping of identical files (SHA-256/SHA-1).
  - Parallel token revocation on **Remove All Saved Accounts**.
- **Portable Storage:** All data files live inside a dedicated `config/` folder next to the app (`config/accounts.json`, `config/backups/`, `config/settings.json`, `config/sync_profiles.json`)—**not** in `AppData`. Older root-level files are automatically copied into `config/` on startup.
- **Keyboard Shortcuts:** `F5` Refresh · `Ctrl+S` Download · `Ctrl+U` Upload · `Esc` Close dialogs.

---

## Quick Start (Recommended)

1. Download **`FortniteSettingsCopier-v1.1.zip`** (or the standalone **`FortniteSettingsCopier.pyw`**) from the **[Releases](../../releases)** page and extract/place it in its **own dedicated folder**.
2. Open a terminal (PowerShell or Command Prompt) in that folder and install dependencies:
   ```powershell
   pip install -r requirements.txt
   ```
3. Launch the app by double-clicking **`FortniteSettingsCopier.pyw`** (or running `pyw FortniteSettingsCopier.pyw`).

> **Note:** Requires **Python 3.10+** on Windows. If double-clicking opens a text editor instead of launching the app, right-click `FortniteSettingsCopier.pyw` → **Open with** → **Python** (`pyw.exe`), or run `pyw FortniteSettingsCopier.pyw` from a terminal.

---

## How to Use

### 1. Sign In to an Epic Account
1. Click to sign in and follow the browser prompt to copy your Epic `authorizationCode`.
2. Paste it into the `"Insert authorizationCode here"` box and click **Sign In & Continue**.
3. Repeat to add your alt or secondary accounts—you can switch between them anytime from the account dropdown.

### 2. Copy Settings Between Accounts (Sync Guide)
1. Open the **Sync Guide**.
2. **Source Account:** Select the account that has the settings you want to copy.
3. **Choose Settings:** Check the specific files/devices you want to copy (or use **Copy All Device Settings** to review and copy all of them).
4. **Target Account:** Select the destination account.
5. **Upload Settings:** Click **Refresh Status** if needed, then click copy. A popup lets you back up the target's existing settings and optionally save the setup as a **Saved Preset** for future transfers.

### 3. Manual Download, Upload & Backups
- Use the main window controls to **Download** (`Ctrl+S`) or **Upload** (`Ctrl+U`) individual `ClientSettings.sav` files.
- When you have backups or presets saved, the **Backup / Restore** and **Saved Presets** buttons appear automatically in the app so you can roll back or re-run transfers quickly.

---

## Running from Source

If you cloned the repository and want to run the multi-file source directly:

```powershell
git clone https://github.com/SkillzAura/FortniteSettingsCopier.git
cd FortniteSettingsCopier
pip install -r requirements.txt
python main.py
```

---

## Compiling & Building a Release

Use `build_onefile.py` to bundle the app into a standalone single-file `.pyw` script and release zip inside `releases/<tag>/`:

```powershell
# Interactive prompt for version tag
python build_onefile.py

# Or specify a version tag directly
python build_onefile.py --version v1.1
```

This creates:
- `releases/<tag>/FortniteSettingsCopier.pyw`
- `releases/<tag>/FortniteSettingsCopier-<tag>.zip` (includes `.pyw`, `requirements.txt`, and `README.txt`)

### Build a Standalone `.exe` (Optional)

If you want a Windows executable that runs without needing Python installed:

```powershell
pip install pyinstaller
python build_onefile.py --exe
```

---

## Security Warning

After logging in, your local data is stored inside the `config/` folder next to the app (`config/accounts.json`, `config/settings.json`, `config/sync_profiles.json`, and `config/backups/`). **Do not zip, share, or upload your `config/` folder after logging in**, even though tokens are DPAPI-encrypted on Windows.

---

## Credits & Disclaimer

- Original project by **[GreenBeanGravy](https://github.com/GreenBeanGravy/FortniteCloudSettingsSync)**.
- Not affiliated with or endorsed by Epic Games. Use at your own risk.