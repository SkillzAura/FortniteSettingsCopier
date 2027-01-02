"""Pure utility helpers: paths, formatting, sanitization, hashing, parsing, and backup metadata."""

import ctypes
from datetime import datetime, timezone
import hashlib
import json
import locale
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Dict, List, Optional, Tuple, Union
from urllib.parse import parse_qs, urlparse

import requests

from fcss.constants import (
    AUTH_STATUS_401_MARKER,
    BACKUP_META_FILENAME,
    EMOJI_TAGS,
    WINDOWS_RESERVED_NAMES,
)

# Optional override set by the single-file bundler so paths stay next to the .pyw file.
_APP_BASE_DIR_OVERRIDE: Optional[Path] = None
_LOCALE_INITIALIZED = False


def set_app_base_dir(path: Optional[Union[str, Path]]) -> None:
    """Override the base directory where accounts.json, backups/, settings.json live."""
    global _APP_BASE_DIR_OVERRIDE
    _APP_BASE_DIR_OVERRIDE = Path(path).resolve() if path else None


def get_app_base_dir() -> Path:
    """Return the application directory (next to the script/executable — never AppData)."""
    if _APP_BASE_DIR_OVERRIDE is not None:
        return _APP_BASE_DIR_OVERRIDE
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    # When running from the modular package (fcss/utils.py), base dir is parent of fcss/
    here = Path(__file__).resolve()
    if here.parent.name == "fcss":
        return here.parent.parent
    return here.parent


def get_config_dir() -> Path:
    """Return the config folder next to the script/executable (never AppData)."""
    return get_app_base_dir() / "config"


def get_default_store_path() -> Path:
    """Save accounts.json inside the config folder next to this script (or executable if frozen)."""
    return get_config_dir() / "accounts.json"


def get_backups_dir() -> Path:
    """Return the default backups folder inside the config folder."""
    return get_config_dir() / "backups"


def get_settings_path() -> Path:
    """Return settings.json path inside the config folder."""
    return get_config_dir() / "settings.json"


def get_profiles_path() -> Path:
    """Return sync_profiles.json path inside the config folder."""
    return get_config_dir() / "sync_profiles.json"


def migrate_legacy_root_files() -> List[str]:
    """Update-friendly migration: copy legacy root config files into config/ if not already there.

    Never deletes or modifies the original files in the root folder.
    """
    import shutil

    base = get_app_base_dir()
    cfg = get_config_dir()
    migrated: List[str] = []
    for name in ("accounts.json", "settings.json", "sync_profiles.json"):
        old_path = base / name
        new_path = cfg / name
        if old_path.is_file() and not new_path.is_file():
            try:
                cfg.mkdir(parents=True, exist_ok=True)
                shutil.copy2(old_path, new_path)
                migrated.append(name)
            except OSError:
                pass
    return migrated


def ensure_stdio_streams() -> None:
    """Prevent crashes under pythonw.exe on Windows where stdout/stderr can be None."""
    if sys.stdout is None:
        try:
            sys.stdout = open(os.devnull, "w", encoding="utf-8")
        except OSError:
            pass
    if sys.stderr is None:
        try:
            sys.stderr = open(os.devnull, "w", encoding="utf-8")
        except OSError:
            pass


def init_locale_once() -> None:
    """Initialize LC_TIME once at startup instead of calling setlocale per log line."""
    global _LOCALE_INITIALIZED
    if _LOCALE_INITIALIZED:
        return
    _LOCALE_INITIALIZED = True
    try:
        locale.setlocale(locale.LC_TIME, "")
    except locale.Error:
        pass


def _get_process_basename(pid: int) -> str:
    """Return the lowercase executable basename for a PID on Windows, or '' on failure."""
    if sys.platform != "win32" or pid <= 0:
        return ""
    try:
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL

        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ""
        try:
            size = wintypes.DWORD(1024)
            buf = ctypes.create_unicode_buffer(size.value)
            if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return os.path.basename(buf.value).lower()
            return ""
        finally:
            kernel32.CloseHandle(handle)
    except OSError:
        return ""


def hide_own_console() -> None:
    """Hide the console window only if this script owns it (never hides CMD/PowerShell)."""
    if sys.platform != "win32":
        return
    try:
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32.GetConsoleWindow.restype = wintypes.HWND
        kernel32.GetConsoleProcessList.argtypes = [ctypes.POINTER(wintypes.DWORD), wintypes.DWORD]
        kernel32.GetConsoleProcessList.restype = wintypes.DWORD
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.ShowWindow.restype = wintypes.BOOL

        hwnd = kernel32.GetConsoleWindow()
        if not hwnd:
            return

        pids = (wintypes.DWORD * 4)()
        count = kernel32.GetConsoleProcessList(pids, 4)
        should_hide = False
        if count == 1:
            should_hide = True
        elif count == 2:
            my_pid = os.getpid()
            other_pids = [int(pids[i]) for i in range(count) if int(pids[i]) != my_pid]
            if len(other_pids) == 1 and _get_process_basename(other_pids[0]) == "py.exe":
                should_hide = True

        if should_hide:
            user32.ShowWindow(hwnd, 0)  # SW_HIDE
    except OSError:
        pass


def format_local_time(dt: Optional[datetime] = None) -> str:
    """Format local time matching OS regional settings (Windows 12h/24h)."""
    if sys.platform == "win32":
        try:
            from ctypes import wintypes

            class _SYSTEMTIME(ctypes.Structure):
                _fields_ = [
                    ("wYear", wintypes.WORD),
                    ("wMonth", wintypes.WORD),
                    ("wDayOfWeek", wintypes.WORD),
                    ("wDay", wintypes.WORD),
                    ("wHour", wintypes.WORD),
                    ("wMinute", wintypes.WORD),
                    ("wSecond", wintypes.WORD),
                    ("wMilliseconds", wintypes.WORD),
                ]

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            get_time = kernel32.GetTimeFormatEx
            get_time.argtypes = [
                wintypes.LPCWSTR,
                wintypes.DWORD,
                ctypes.POINTER(_SYSTEMTIME),
                wintypes.LPCWSTR,
                wintypes.LPWSTR,
                ctypes.c_int,
            ]
            get_time.restype = ctypes.c_int

            st_ptr = None
            if dt is not None:
                st = _SYSTEMTIME(
                    wYear=dt.year,
                    wMonth=dt.month,
                    wDayOfWeek=(dt.weekday() + 1) % 7,
                    wDay=dt.day,
                    wHour=dt.hour,
                    wMinute=dt.minute,
                    wSecond=dt.second,
                    wMilliseconds=dt.microsecond // 1000,
                )
                st_ptr = ctypes.byref(st)

            buf = ctypes.create_unicode_buffer(64)
            if get_time(None, 0, st_ptr, None, buf, len(buf)) > 0:
                return buf.value
        except (OSError, ValueError):
            pass

    init_locale_once()
    target = dt if dt is not None else datetime.now()
    return target.strftime("%X")


def parse_log_message(msg: str) -> Tuple[str, str, str]:
    """Convert leading monochrome emojis into color-coded tags and semantic levels."""
    stripped = msg.lstrip()
    for emoji, (tag, level) in EMOJI_TAGS.items():
        if stripped.startswith(emoji):
            return tag, level, stripped[len(emoji):].lstrip("\ufe0f ")

    lower = stripped.lower()
    if "authentication successful" in lower or lower.startswith("done!"):
        return "", "ok", stripped
    if (
        lower.startswith("auth failed")
        or lower.startswith("download failed")
        or lower.startswith("sync stopped")
        or lower.startswith("error")
    ):
        return "", "err", stripped
    if lower.startswith("session expired"):
        return "", "warn", stripped
    return "", "info", stripped


def format_size(num_bytes: Union[int, float, str, None]) -> str:
    """Format a byte count into a human-readable string."""
    try:
        size = int(num_bytes)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return "Unknown"

    if size < 0:
        return "Unknown"
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    if size >= 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size} byte{'s' if size != 1 else ''}"


def parse_iso_datetime(date_str: Optional[str]) -> Optional[datetime]:
    """Parse an ISO 8601 timestamp into a timezone-aware datetime (UTC if naive), or None."""
    if not date_str or date_str == "Unknown" or not isinstance(date_str, str):
        return None
    normalized = date_str.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        for fmt in ("%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S"):
            try:
                return datetime.strptime(date_str.strip(), fmt).replace(tzinfo=timezone.utc)
            except ValueError:
                continue
        return None


def format_api_date(date_str: Optional[str]) -> str:
    """Parse an ISO 8601 timestamp from Epic's API and format it in local time."""
    dt = parse_iso_datetime(date_str)
    if dt is None:
        return date_str if isinstance(date_str, str) and date_str else "Unknown"
    local_dt = dt.astimezone()
    return f"{local_dt.strftime('%Y-%m-%d')} {format_local_time(local_dt)}"


def format_time_remaining(expires_at: Optional[str]) -> str:
    """Format time remaining until an ISO timestamp (e.g. '1h 42m left', 'Expired')."""
    dt = parse_iso_datetime(expires_at)
    if dt is None:
        return "Unknown"
    now = datetime.now(timezone.utc)
    delta = (dt - now).total_seconds()
    if delta <= 0:
        return "Expired"
    minutes = int(delta // 60)
    hours, mins = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    if days > 0:
        return f"{days}d {hours}h left"
    if hours > 0:
        return f"{hours}h {mins}m left"
    if mins > 0:
        return f"{mins}m left"
    return "<1m left"


def format_session_expiry(expires_at: Optional[str]) -> str:
    """Format a clear human-friendly session expiry label (e.g. 'Session expires in 1h 42m')."""
    dt = parse_iso_datetime(expires_at)
    if dt is None:
        return ""
    now = datetime.now(timezone.utc)
    delta = (dt - now).total_seconds()
    if delta <= 0:
        return "Session expired"
    minutes = int(delta // 60)
    hours, mins = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    if days > 0:
        return f"Session expires in {days}d {hours}h"
    if hours > 0:
        return f"Session expires in {hours}h {mins}m"
    if mins > 0:
        return f"Session expires in {mins}m"
    return "Session expires in <1m"


def is_timestamp_expired(expires_at: Optional[str], grace_seconds: int = 0) -> Optional[bool]:
    """Return True if expired, False if still valid, None if timestamp is missing/unparseable."""
    dt = parse_iso_datetime(expires_at)
    if dt is None:
        return None
    now = datetime.now(timezone.utc)
    return (dt - now).total_seconds() <= grace_seconds


def sanitize_local_filename(filename: str, fallback: str = "unnamed_file") -> str:
    """Strip path components and unsafe characters for cross-platform local saving."""
    if not isinstance(filename, str):
        return fallback

    name = filename.replace("\\", "/").split("/")[-1]
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    name = name.strip(" .")

    if not name or name in {".", ".."}:
        name = fallback

    stem = Path(name).stem.upper()
    if stem in WINDOWS_RESERVED_NAMES:
        name = f"_{name}"

    return name


def safe_join_directory(base_dir: str, filename: str, fallback: str = "unnamed_file") -> Path:
    """Join a sanitized filename to base_dir and verify it cannot escape base_dir."""
    base_path = Path(base_dir).resolve()
    safe_name = sanitize_local_filename(filename, fallback=fallback)
    target = (base_path / safe_name).resolve()

    if target.parent != base_path:
        raise ValueError(f"Unsafe target path resolved outside the target directory: {filename!r}")
    return target


def extract_code_from_input(url_or_code: str, _allow_json: bool = True) -> Optional[str]:
    """Extract an Epic Games authorization code from JSON, a redirect URL, or a bare code."""
    if not isinstance(url_or_code, str):
        return None

    raw = url_or_code.strip()
    if not raw:
        return None

    if _allow_json and raw.startswith("{") and raw.endswith("}"):
        try:
            json_data = json.loads(raw)
        except json.JSONDecodeError:
            json_data = None

        if isinstance(json_data, dict):
            auth_code = json_data.get("authorizationCode")
            if isinstance(auth_code, str) and auth_code.strip():
                return auth_code.strip()

            redirect_url = json_data.get("redirectUrl")
            if isinstance(redirect_url, str) and "code=" in redirect_url:
                return extract_code_from_input(redirect_url, _allow_json=False)
            return None

    if raw.lower().startswith(("http://", "https://")):
        try:
            parsed_url = urlparse(raw)
            if parsed_url.scheme not in ("http", "https"):
                return None
            query_params = parse_qs(parsed_url.query)
            codes = query_params.get("code")
            if codes and isinstance(codes[0], str) and codes[0].strip():
                return codes[0].strip()
            return None
        except ValueError:
            return None

    if re.fullmatch(r"[A-Za-z0-9]{20,64}", raw):
        return raw

    return None


def format_account_label(account_id: Optional[str], display_name: Optional[str] = None) -> str:
    """Format an Epic account label consistently across the UI and logs."""
    if not account_id:
        return "Not signed in"
    if display_name:
        return f"{display_name} ({account_id})"
    return account_id


def get_settings_platform(filename: str) -> Optional[str]:
    """Infer a platform label from known cloud settings filename conventions."""
    normalized = filename.strip().lower()
    if normalized == "clientsettings.sav":
        return "PC"
    if "android" in normalized:
        return "Android"
    if "helios" in normalized or "xsx" in normalized or "xboxseriesx" in normalized:
        return "Xbox Series X"
    if "ios" in normalized:
        return "iOS"
    if "xbone" in normalized or "xboxone" in normalized:
        return "Xbox One"
    if "switch" in normalized or "nintendo" in normalized:
        return "Nintendo Switch"
    if "playstation" in normalized or "ps4" in normalized or "ps5" in normalized:
        return "PlayStation"
    if "xbox" in normalized:
        return "Xbox"
    if "pc" in normalized or "windows" in normalized:
        return "PC"
    return None


def format_settings_file_label(filename: str) -> str:
    """Add a platform hint for display without modifying the cloud filename."""
    platform = get_settings_platform(filename)
    return f"{filename} ({platform})" if platform else filename


def format_http_error(action: str, err: requests.RequestException) -> str:
    """Format a requests error message concisely with helpful auth diagnostics."""
    msg = f"{action}: {err}"
    response = getattr(err, "response", None)
    if response is not None:
        status = response.status_code
        msg += f"\nStatus: {status}"
        if status == 401:
            msg += " (Session expired or invalidated, for example if Fortnite was launched. Please re-authenticate.)"
        body = (response.text or "").strip()
        if body:
            if len(body) > 400:
                body = body[:400] + "... (truncated)"
            msg += f"\nResponse: {body}"
    return msg


def is_auth_expired_error(message: str) -> bool:
    """Return True when a formatted API error indicates HTTP 401 session expiry."""
    return isinstance(message, str) and AUTH_STATUS_401_MARKER in message


def get_file_modified(file_info: Dict) -> str:
    """Extract the most relevant modified timestamp field from an Epic cloud file record."""
    return str(
        file_info.get("lastModified")
        or file_info.get("uploaded")
        or file_info.get("updated")
        or file_info.get("dateModified")
        or "Unknown"
    )


def get_cloud_file_hash(file_info: Dict) -> Tuple[Optional[str], Optional[str]]:
    """Return (algorithm, hex_digest) from an Epic cloud storage file entry if present."""
    sha256 = file_info.get("hash256")
    if isinstance(sha256, str) and sha256.strip():
        return "sha256", sha256.strip().lower()
    sha1 = file_info.get("hash")
    if isinstance(sha1, str) and sha1.strip():
        return "sha1", sha1.strip().lower()
    return None, None


def compute_file_hash(path: Union[str, Path], algorithm: str = "sha256") -> Optional[str]:
    """Compute a hex digest for a local file using sha256 or sha1."""
    algo = algorithm.lower()
    if algo not in ("sha256", "sha1"):
        return None
    h = hashlib.new(algo)
    try:
        with open(path, "rb") as f:
            while chunk := f.read(65536):
                h.update(chunk)
        return h.hexdigest().lower()
    except OSError:
        return None


def file_matches_cloud_entry(local_path: Union[str, Path], cloud_entry: Optional[Dict]) -> Optional[bool]:
    """Return True if local file hash matches cloud entry, False if different, None if unknown."""
    if not cloud_entry:
        return None
    algo, cloud_hash = get_cloud_file_hash(cloud_entry)
    if not algo or not cloud_hash:
        return None
    local_hash = compute_file_hash(local_path, algorithm=algo)
    if not local_hash:
        return None
    return local_hash == cloud_hash


def atomic_write_json(path: Path, payload: Dict) -> Tuple[bool, Optional[str]]:
    """Write JSON atomically with restrictive permissions on POSIX."""
    tmp_path: Optional[Path] = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            delete=False,
            suffix=".tmp",
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            json.dump(payload, tmp_file, indent=2)
        if os.name != "nt":
            try:
                os.chmod(tmp_path, 0o600)
            except OSError:
                pass
        os.replace(tmp_path, path)
        tmp_path = None
        return True, None
    except OSError as err:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        return False, f"Failed to save file ({path}): {err}"


def make_backup_path(account_hint: str, filename: str, suffix: str = "") -> Path:
    """Build a timestamped backup path preserving the exact target filename."""
    safe_account = sanitize_local_filename(account_hint or "account", fallback="account")
    safe_account = re.sub(r"[^A-Za-z0-9._-]+", "_", safe_account).strip("._-") or "account"
    safe_name = sanitize_local_filename(filename or "ClientSettings.Sav", fallback="ClientSettings.Sav")
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    folder_name = f"{safe_account}{suffix}_{timestamp}"
    return get_backups_dir() / folder_name / safe_name


def write_backup_metadata(
    backup_file: Union[str, Path],
    *,
    filename: str,
    target_account_id: Optional[str] = None,
    target_display_name: Optional[str] = None,
    source_account_id: Optional[str] = None,
    source_display_name: Optional[str] = None,
    backup_reason: str = "before_sync",
) -> Tuple[bool, Optional[str]]:
    """Write or update backup_meta.json next to a backed-up file to track restore provenance."""
    file_path = Path(backup_file)
    meta_path = file_path.parent / BACKUP_META_FILENAME

    data: Dict = {"files": {}}
    if meta_path.is_file():
        try:
            loaded = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
                if not isinstance(data.get("files"), dict):
                    data["files"] = {}
        except (OSError, json.JSONDecodeError):
            data = {"files": {}}

    try:
        size = file_path.stat().st_size
    except OSError:
        size = 0
    sha256 = compute_file_hash(file_path, "sha256")

    data["created_at"] = data.get("created_at") or datetime.now().astimezone().isoformat(timespec="seconds")
    data["backup_reason"] = backup_reason
    data["target_account_id"] = target_account_id
    data["target_display_name"] = target_display_name
    data["source_account_id"] = source_account_id
    data["source_display_name"] = source_display_name
    data["files"][file_path.name] = {
        "filename": filename,
        "size": size,
        "sha256": sha256,
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "backup_reason": backup_reason,
        "target_account_id": target_account_id,
        "target_display_name": target_display_name,
        "source_account_id": source_account_id,
        "source_display_name": source_display_name,
    }
    return atomic_write_json(meta_path, data)


def scan_backups(backups_dir: Optional[Path] = None) -> List[Dict]:
    """Scan backups/ folder and return metadata records sorted newest-first."""
    root = backups_dir if backups_dir is not None else get_backups_dir()
    if not root.is_dir():
        return []

    records: List[Dict] = []
    for entry in root.iterdir():
        if not entry.is_dir():
            continue
        meta_path = entry / BACKUP_META_FILENAME
        folder_meta: Dict = {}
        if meta_path.is_file():
            try:
                loaded = json.loads(meta_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    folder_meta = loaded
            except (OSError, json.JSONDecodeError):
                folder_meta = {}

        files_meta = folder_meta.get("files", {}) if isinstance(folder_meta.get("files"), dict) else {}
        for item in entry.iterdir():
            if not item.is_file() or item.name == BACKUP_META_FILENAME:
                continue
            if item.suffix.lower() not in (".sav", ".ini", ".cfg", ".json"):
                continue
            fmeta = files_meta.get(item.name, {}) if isinstance(files_meta.get(item.name), dict) else {}
            try:
                stat = item.stat()
                size = fmeta.get("size") if isinstance(fmeta.get("size"), int) else stat.st_size
                mtime_iso = datetime.fromtimestamp(stat.st_mtime).astimezone().isoformat(timespec="seconds")
            except OSError:
                size = 0
                mtime_iso = "Unknown"

            created_at = fmeta.get("created_at") or folder_meta.get("created_at") or mtime_iso
            reason = fmeta.get("backup_reason") or folder_meta.get("backup_reason") or _infer_reason_from_folder(entry.name)
            target_id = fmeta.get("target_account_id") or folder_meta.get("target_account_id")
            target_name = fmeta.get("target_display_name") or folder_meta.get("target_display_name")
            source_id = fmeta.get("source_account_id") or folder_meta.get("source_account_id")
            source_name = fmeta.get("source_display_name") or folder_meta.get("source_display_name")

            if not target_name and not target_id:
                target_name = _infer_account_from_folder(entry.name)

            records.append(
                {
                    "path": str(item),
                    "folder": entry.name,
                    "filename": fmeta.get("filename") or item.name,
                    "size": size,
                    "sha256": fmeta.get("sha256"),
                    "created_at": created_at,
                    "backup_reason": reason,
                    "target_account_id": target_id,
                    "target_display_name": target_name,
                    "source_account_id": source_id,
                    "source_display_name": source_name,
                    "has_metadata": bool(fmeta or folder_meta),
                }
            )

    records.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    return records


def _infer_reason_from_folder(folder_name: str) -> str:
    lower = folder_name.lower()
    if "_before_sync_" in lower:
        return "before_sync"
    if "_before_upload_" in lower:
        return "before_manual_upload"
    if "_all_settings_" in lower:
        return "source_snapshot"
    if "_manual_backup_" in lower:
        return "manual_backup"
    return "legacy_backup"


def _infer_account_from_folder(folder_name: str) -> Optional[str]:
    for marker in ("_before_sync_", "_before_upload_", "_all_settings_", "_manual_backup_"):
        idx = folder_name.lower().find(marker)
        if idx > 0:
            return folder_name[:idx]
    m = re.match(r"^(.+?)_\d{8}_\d{6}$", folder_name)
    return m.group(1) if m else None


def find_pc_launcher_user_jsons() -> List[Tuple[str, Path]]:
    """Locate read-only launcher user.json session files on this PC (Legendary, Rare, Heroic)."""
    candidates: List[Tuple[str, Path]] = []
    seen = set()

    def _add(label: str, path: Path) -> None:
        try:
            key = str(path.resolve()).lower()
        except OSError:
            key = str(path).lower()
        if key not in seen and path.is_file():
            seen.add(key)
            candidates.append((label, path))

    lgd_env = os.environ.get("LEGENDARY_CONFIG_PATH")
    if lgd_env:
        _add("Legendary", Path(lgd_env) / "user.json")

    xdg_config = os.environ.get("XDG_CONFIG_HOME")
    if xdg_config:
        _add("Legendary", Path(xdg_config) / "legendary" / "user.json")
        _add("Rare", Path(xdg_config) / "rare" / "user.json")

    _add("Legendary", Path.home() / ".config" / "legendary" / "user.json")

    # Windows launcher config locations (Rare / Heroic's Legendary config)
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        _add("Rare", Path(local_app) / "Rare" / "legendary" / "user.json")
        _add("Rare", Path(local_app) / "rare" / "user.json")
    roaming_app = os.environ.get("APPDATA")
    if roaming_app:
        _add("Rare", Path(roaming_app) / "rare" / "user.json")
        _add("Heroic", Path(roaming_app) / "heroic" / "legendaryConfig" / "legendary" / "user.json")
    _add("Heroic", Path.home() / ".config" / "heroic" / "legendaryConfig" / "legendary" / "user.json")

    return candidates


def find_legendary_user_json() -> Optional[Path]:
    """Locate Legendary launcher's user.json file if present."""
    for label, path in find_pc_launcher_user_jsons():
        if label == "Legendary":
            return path
    found = find_pc_launcher_user_jsons()
    return found[0][1] if found else None


def read_legendary_user_json(path: Optional[Path] = None) -> Tuple[Optional[Dict], Optional[Path], Optional[str]]:
    """Strictly read-only loader for Legendary/Rare/Heroic user.json."""
    target = path if path is not None else find_legendary_user_json()
    if target is None or not target.is_file():
        return None, None, "No saved PC launcher session found."
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as err:
        return None, target, f"Could not read launcher session file: {err}"
    if not isinstance(data, dict):
        return None, target, "Launcher session file has an unexpected format."
    return data, target, None
