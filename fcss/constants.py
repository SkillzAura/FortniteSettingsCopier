"""Shared constants, themes, timeouts, and safety limits."""

from typing import Dict, Tuple

APP_VERSION: str = "v1.1"
GITHUB_LATEST_RELEASE_URL: str = (
    "https://api.github.com/repos/SkillzAura/FortniteSettingsCopier/releases/latest"
)
UPDATE_TIMEOUT: int = 5  # seconds

DEFAULT_TIMEOUT: Tuple[int, int] = (10, 30)  # (connect timeout, read timeout) in seconds
REVOKE_TIMEOUT: Tuple[int, int] = (3, 5)
SWITCH_ACCOUNT_MODE: str = "switch_account"
SESSION_EXPIRED_STATUS: str = "Account login expired"
AUTH_STATUS_401_MARKER: str = "Status: 401"

# Download/upload safety caps
MAX_DOWNLOAD_BYTES: int = 50 * 1024 * 1024  # 50 MB safety cap
MAX_UPLOAD_BYTES: int = 25 * 1024 * 1024    # 25 MB safety cap
DOWNLOAD_CHUNK_SIZE: int = 64 * 1024        # 64 KB streaming chunks

# Idempotent GET retry settings (NEVER used for auth code POST requests!)
GET_RETRY_ATTEMPTS: int = 3
GET_RETRY_BACKOFF_BASE: float = 0.6
GET_RETRY_STATUS_CODES = frozenset({429, 500, 502, 503, 504})

# Log history cap per text log widget
MAX_LOG_HISTORY: int = 1000

# Sync profile default TTL (days) — capped by linked accounts' token expiry if sooner
DEFAULT_PROFILE_TTL_DAYS: int = 7
PROFILE_EXPIRING_SOON_HOURS: int = 24

# Public Epic Games launcher OAuth client credentials (same public client used by Legendary)
EPIC_CLIENT_ID: str = "ec684b8c687f479fadea3cb2ad83f5c6"
EPIC_CLIENT_SECRET: str = "e1f31c211f28413186262d37a13fc84d"
EPIC_AUTH_BASE_URL: str = "https://account-public-service-prod03.ol.epicgames.com"
EPIC_CLOUD_BASE_URL: str = "https://fortnite-public-service-prod11.ol.epicgames.com"

BACKUP_META_FILENAME: str = "backup_meta.json"

WINDOWS_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)

EMOJI_TAGS: Dict[str, Tuple[str, str]] = {
    "\U0001f511": ("[AUTH]", "auth"),  # key
    "\U0001f504": ("[SYNC]", "sync"),  # refresh arrows
    "\u2705": ("[OK]", "ok"),          # check mark button
    "\u2714": ("[OK]", "ok"),          # check mark
    "\u274c": ("[ERR]", "err"),        # cross mark
    "\u2716": ("[ERR]", "err"),        # multiplication x
    "\u26a0": ("[WARN]", "warn"),      # warning sign
    "\u2139": ("[INFO]", "info"),      # information
    "\u2b07": ("[DOWN]", "sync"),      # down arrow
    "\u2b06": ("[UP]", "sync"),        # up arrow
    "\U0001f5d1": ("[DEL]", "warn"),   # wastebasket
    "\U0001f4be": ("[SAVE]", "ok"),    # floppy disk
}

THEMES: Dict[str, Dict[str, str]] = {
    "dark": {
        "bg": "#121214",
        "card_bg": "#1A1A1E",
        "surface": "#141417",
        "header_bg": "#222328",
        "header_text": "#DBDEE1",
        "border": "#2E3038",
        "btn_bg": "#26272E",
        "btn_hover": "#31333C",
        "btn_press": "#1E1F24",
        "btn_border": "#3A3C46",
        "disabled_bg": "#1E1F24",
        "disabled_text": "#6B7280",
        "fg": "#F2F3F5",
        "muted": "#9CA3AF",
        "accent": "#5865F2",
        "accent_hover": "#4752C4",
        "accent_press": "#3C45A5",
        "accent_text": "#FFFFFF",
        "auth": "#60A5FA",
        "sync": "#58A6FF",
        "ok": "#4ADE80",
        "warn": "#FBBF24",
        "err": "#F87171",
        "info": "#93C5FD",
    },
    "light": {
        "bg": "#F2F3F5",
        "card_bg": "#FFFFFF",
        "surface": "#FFFFFF",
        "header_bg": "#EBEDF0",
        "header_text": "#313338",
        "border": "#D4D7DC",
        "btn_bg": "#F7F8FA",
        "btn_hover": "#E6E8EC",
        "btn_press": "#DCDEE4",
        "btn_border": "#C5C9D0",
        "disabled_bg": "#F0F1F3",
        "disabled_text": "#9A9FA6",
        "fg": "#1E1F22",
        "muted": "#5C6066",
        "accent": "#5865F2",
        "accent_hover": "#4752C4",
        "accent_press": "#3C45A5",
        "accent_text": "#FFFFFF",
        "auth": "#1D4ED8",
        "sync": "#2563EB",
        "ok": "#15803D",
        "warn": "#B45309",
        "err": "#B91C1C",
        "info": "#2563EB",
    },
}
