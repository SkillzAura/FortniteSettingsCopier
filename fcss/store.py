"""Persistent stores: AccountStore (DPAPI-protected), PreferencesStore, and SyncProfileStore."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import threading
from typing import Dict, List, Optional, Tuple
import uuid

from fcss.constants import DEFAULT_PROFILE_TTL_DAYS, PROFILE_EXPIRING_SOON_HOURS
from fcss.security import DPAPI_PREFIX, decrypt_secret, encrypt_secret, is_dpapi_available
from fcss.utils import (
    atomic_write_json,
    get_default_store_path,
    get_profiles_path,
    get_settings_path,
    is_timestamp_expired,
    parse_iso_datetime,
)


class AccountStore:
    """Persist saved Epic account sessions atomically next to the script (DPAPI-encrypted on Windows)."""

    def __init__(self, path: Optional[Path] = None):
        self.path = path if path is not None else get_default_store_path()
        self.active_account_id: Optional[str] = None
        self.accounts: Dict[str, Dict[str, Optional[str]]] = {}
        self._lock = threading.Lock()
        self.last_error: Optional[str] = None
        self._migrated_plaintext: bool = False
        self.load()

    def load(self) -> None:
        """Load saved accounts from disk, transparently decrypting DPAPI-protected tokens."""
        with self._lock:
            self.last_error = None
            self._migrated_plaintext = False
            if not self.path.is_file():
                self.active_account_id = None
                self.accounts = {}
                return
            try:
                text = self.path.read_text(encoding="utf-8")
                if not text.strip():
                    self.active_account_id = None
                    self.accounts = {}
                    return
                raw = json.loads(text)
            except (OSError, json.JSONDecodeError) as err:
                self.active_account_id = None
                self.accounts = {}
                self.last_error = f"Could not read saved accounts ({self.path}): {err}"
                return

            if not isinstance(raw, dict):
                self.active_account_id = None
                self.accounts = {}
                self.last_error = f"Saved accounts file has invalid format ({self.path})."
                return

            loaded_accounts: Dict[str, Dict[str, Optional[str]]] = {}
            needs_encryption_upgrade = False
            raw_accounts = raw.get("accounts")
            if isinstance(raw_accounts, dict):
                for key, entry in raw_accounts.items():
                    if not isinstance(entry, dict):
                        continue
                    account_id = entry.get("account_id") or key
                    if not isinstance(account_id, str) or not account_id.strip():
                        continue
                    account_id = account_id.strip()

                    raw_access = entry.get("access_token")
                    raw_refresh = entry.get("refresh_token")
                    if is_dpapi_available():
                        if isinstance(raw_access, str) and raw_access and not raw_access.startswith(DPAPI_PREFIX):
                            needs_encryption_upgrade = True
                        if isinstance(raw_refresh, str) and raw_refresh and not raw_refresh.startswith(DPAPI_PREFIX):
                            needs_encryption_upgrade = True

                    access_token = decrypt_secret(raw_access) if isinstance(raw_access, str) and raw_access else None
                    refresh_token = decrypt_secret(raw_refresh) if isinstance(raw_refresh, str) and raw_refresh else None

                    loaded_accounts[account_id] = {
                        "account_id": account_id,
                        "display_name": entry.get("display_name") if isinstance(entry.get("display_name"), str) and entry.get("display_name") else None,
                        "access_token": access_token if access_token else None,
                        "refresh_token": refresh_token if refresh_token else None,
                        "expires_at": entry.get("expires_at") if isinstance(entry.get("expires_at"), str) and entry.get("expires_at") else None,
                        "refresh_expires_at": entry.get("refresh_expires_at") if isinstance(entry.get("refresh_expires_at"), str) and entry.get("refresh_expires_at") else None,
                        "saved_at": entry.get("saved_at") if isinstance(entry.get("saved_at"), str) and entry.get("saved_at") else None,
                    }

            active_id = raw.get("active_account_id")
            if not isinstance(active_id, str) or active_id not in loaded_accounts:
                active_id = None

            self.accounts = loaded_accounts
            self.active_account_id = active_id

            # Automatically upgrade legacy plaintext tokens to DPAPI on Windows
            if needs_encryption_upgrade:
                ok, _ = self._save_unlocked()
                self._migrated_plaintext = ok

    def _save_unlocked(self) -> Tuple[bool, Optional[str]]:
        serialized_accounts: Dict[str, Dict[str, Optional[str]]] = {}
        for acc_id, rec in self.accounts.items():
            serialized_accounts[acc_id] = {
                "account_id": acc_id,
                "display_name": rec.get("display_name"),
                "access_token": encrypt_secret(rec.get("access_token")),
                "refresh_token": encrypt_secret(rec.get("refresh_token")),
                "expires_at": rec.get("expires_at"),
                "refresh_expires_at": rec.get("refresh_expires_at"),
                "saved_at": rec.get("saved_at"),
            }
        payload = {
            "active_account_id": self.active_account_id,
            "encryption": "dpapi" if is_dpapi_available() else "none",
            "accounts": serialized_accounts,
        }
        return atomic_write_json(self.path, payload)

    def upsert_account(
        self,
        account_id: str,
        display_name: Optional[str],
        access_token: Optional[str],
        refresh_token: Optional[str],
        make_active: bool = True,
        expires_at: Optional[str] = None,
        refresh_expires_at: Optional[str] = None,
    ) -> Tuple[bool, Optional[str]]:
        """Insert or update a saved account entry and optionally mark it active."""
        with self._lock:
            existing = self.accounts.get(account_id, {})
            resolved_name = display_name or existing.get("display_name")
            resolved_refresh = refresh_token if refresh_token is not None else existing.get("refresh_token")
            resolved_refresh_exp = (
                refresh_expires_at if refresh_expires_at is not None else existing.get("refresh_expires_at")
            )
            self.accounts[account_id] = {
                "account_id": account_id,
                "display_name": resolved_name,
                "access_token": access_token,
                "refresh_token": resolved_refresh,
                "expires_at": expires_at if expires_at is not None else existing.get("expires_at"),
                "refresh_expires_at": resolved_refresh_exp,
                "saved_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            }
            if make_active:
                self.active_account_id = account_id
            return self._save_unlocked()

    def set_active(self, account_id: Optional[str]) -> Tuple[bool, Optional[str]]:
        """Set or clear the active saved account ID."""
        with self._lock:
            if account_id is not None and account_id not in self.accounts:
                return False, f"Account {account_id} is not in saved accounts."
            self.active_account_id = account_id
            return self._save_unlocked()

    def remove_account(self, account_id: str) -> Tuple[Optional[Dict[str, Optional[str]]], Optional[str]]:
        """Delete a saved account entry and return the removed record (if any)."""
        with self._lock:
            removed = self.accounts.pop(account_id, None)
            if self.active_account_id == account_id:
                self.active_account_id = None
            ok, err = self._save_unlocked()
            return removed, (None if ok else err)

    def get_account(self, account_id: str) -> Optional[Dict[str, Optional[str]]]:
        """Return a copy of a saved account record."""
        with self._lock:
            rec = self.accounts.get(account_id)
            return dict(rec) if rec is not None else None

    def get_active_account(self) -> Optional[Dict[str, Optional[str]]]:
        """Return a copy of the active saved account record, if one is set."""
        with self._lock:
            if self.active_account_id and self.active_account_id in self.accounts:
                return dict(self.accounts[self.active_account_id])
            return None

    def list_accounts(self) -> List[Dict[str, Optional[str]]]:
        """Return copies of all saved accounts sorted by display name / account ID."""
        with self._lock:
            entries = [dict(v) for v in self.accounts.values()]
        entries.sort(key=lambda a: (a.get("display_name") or a.get("account_id") or "").lower())
        return entries

    def has_accounts(self) -> bool:
        """Return True if at least one saved account exists."""
        with self._lock:
            return bool(self.accounts)

    def remove_all_accounts(self) -> Tuple[List[Dict[str, Optional[str]]], Optional[str]]:
        """Remove every saved account and return the removed records."""
        with self._lock:
            removed = [dict(record) for record in self.accounts.values()]
            self.accounts = {}
            self.active_account_id = None
            ok, err = self._save_unlocked()
            return removed, (None if ok else err)

    def get_account_token_status(self, account_id: str) -> str:
        """Return 'valid', 'refreshable', 'expired', or 'missing' for a saved account."""
        rec = self.get_account(account_id)
        if not rec:
            return "missing"
        access_exp = is_timestamp_expired(rec.get("expires_at"), grace_seconds=30)
        refresh_exp = is_timestamp_expired(rec.get("refresh_expires_at"), grace_seconds=30)
        if rec.get("access_token") and access_exp is False:
            return "valid"
        if rec.get("refresh_token") and refresh_exp is not True:
            return "refreshable"
        if rec.get("access_token") and access_exp is None:
            return "refreshable"  # legacy record with no stored expiry; must verify
        return "expired"


class PreferencesStore:
    """Persist lightweight UI preferences next to accounts.json."""

    DEFAULTS: Dict = {
        "theme_mode": None,  # None means follow OS dark/light mode
        "filter_restricted": True,
        "backup_on_manual_upload": True,
        "skip_identical_uploads": True,
        "auto_update": True,
        "window_width": 960,
        "window_height": 760,
        "last_dir": "",
    }

    def __init__(self, path: Optional[Path] = None):
        self.path = path if path is not None else get_settings_path()
        self.data: Dict = dict(self.DEFAULTS)
        self._lock = threading.Lock()
        self.load()

    def load(self) -> None:
        with self._lock:
            self.data = dict(self.DEFAULTS)
            if not self.path.is_file():
                return
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    for key, default in self.DEFAULTS.items():
                        if key in raw:
                            val = raw[key]
                            if default is None or isinstance(val, type(default)):
                                self.data[key] = val
            except (OSError, json.JSONDecodeError):
                pass

    def get(self, key: str, default=None):
        with self._lock:
            return self.data.get(key, default)

    def set(self, key: str, value) -> None:
        with self._lock:
            self.data[key] = value
            atomic_write_json(self.path, dict(self.data))

    def update(self, **kwargs) -> None:
        with self._lock:
            self.data.update(kwargs)
            atomic_write_json(self.path, dict(self.data))


class SyncProfileStore:
    """Optional saved Source -> Target sync presets with expiry tied to TTL and account tokens."""

    def __init__(self, path: Optional[Path] = None):
        self.path = path if path is not None else get_profiles_path()
        self.profiles: Dict[str, Dict] = {}
        self._lock = threading.Lock()
        self.load()

    def load(self) -> None:
        with self._lock:
            self.profiles = {}
            if not self.path.is_file():
                return
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                return
            if not isinstance(raw, dict):
                return
            raw_profiles = raw.get("profiles")
            if isinstance(raw_profiles, dict):
                for pid, entry in raw_profiles.items():
                    if isinstance(entry, dict) and entry.get("source_account_id") and entry.get("target_account_id"):
                        rec = dict(entry)
                        rec["id"] = str(rec.get("id") or pid)
                        self.profiles[rec["id"]] = rec

    def _save_unlocked(self) -> Tuple[bool, Optional[str]]:
        return atomic_write_json(self.path, {"profiles": self.profiles})

    def compute_expiry(
        self,
        ttl_days: int = DEFAULT_PROFILE_TTL_DAYS,
        source_refresh_expires_at: Optional[str] = None,
        target_refresh_expires_at: Optional[str] = None,
    ) -> str:
        """Compute preset expiry as the earliest of (now + ttl_days) and linked token expiries."""
        candidates = [datetime.now(timezone.utc) + timedelta(days=max(1, ttl_days))]
        for ts in (source_refresh_expires_at, target_refresh_expires_at):
            dt = parse_iso_datetime(ts)
            if dt is not None:
                candidates.append(dt)
        return min(candidates).astimezone().isoformat(timespec="seconds")

    def save_profile(
        self,
        *,
        name: str,
        source_account_id: str,
        source_display_name: Optional[str],
        target_account_id: str,
        target_display_name: Optional[str],
        mode: str,  # "single", "selected", or "all"
        filenames: List[str],
        backup_target: bool = True,
        ttl_days: int = DEFAULT_PROFILE_TTL_DAYS,
        source_refresh_expires_at: Optional[str] = None,
        target_refresh_expires_at: Optional[str] = None,
        profile_id: Optional[str] = None,
    ) -> Tuple[Optional[Dict], Optional[str]]:
        """Create or update a sync profile with explicit account names and expiry."""
        pid = profile_id or uuid.uuid4().hex[:12]
        now_iso = datetime.now().astimezone().isoformat(timespec="seconds")
        expires_at = self.compute_expiry(
            ttl_days=ttl_days,
            source_refresh_expires_at=source_refresh_expires_at,
            target_refresh_expires_at=target_refresh_expires_at,
        )
        record = {
            "id": pid,
            "name": name.strip() or f"{source_display_name or source_account_id} → {target_display_name or target_account_id}",
            "source_account_id": source_account_id,
            "source_display_name": source_display_name,
            "target_account_id": target_account_id,
            "target_display_name": target_display_name,
            "mode": mode if mode in ("single", "selected", "all") else "single",
            "filenames": list(filenames),
            "backup_target": bool(backup_target),
            "ttl_days": int(max(1, ttl_days)),
            "created_at": now_iso,
            "expires_at": expires_at,
            "last_used_at": None,
        }
        with self._lock:
            self.profiles[pid] = record
            ok, err = self._save_unlocked()
            return (dict(record) if ok else None), err

    def mark_used(self, profile_id: str) -> None:
        with self._lock:
            if profile_id in self.profiles:
                self.profiles[profile_id]["last_used_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
                self._save_unlocked()

    def renew_profile(
        self,
        profile_id: str,
        *,
        ttl_days: Optional[int] = None,
        source_refresh_expires_at: Optional[str] = None,
        target_refresh_expires_at: Optional[str] = None,
    ) -> Tuple[bool, Optional[str]]:
        """Renew an expired preset after the user re-authenticates the linked accounts."""
        with self._lock:
            rec = self.profiles.get(profile_id)
            if not rec:
                return False, "Profile not found."
            days = ttl_days if ttl_days is not None else int(rec.get("ttl_days") or DEFAULT_PROFILE_TTL_DAYS)
            rec["ttl_days"] = max(1, days)
            rec["expires_at"] = self.compute_expiry(
                ttl_days=days,
                source_refresh_expires_at=source_refresh_expires_at,
                target_refresh_expires_at=target_refresh_expires_at,
            )
            return self._save_unlocked()

    def delete_profile(self, profile_id: str) -> Tuple[bool, Optional[str]]:
        with self._lock:
            if profile_id not in self.profiles:
                return False, "Profile not found."
            self.profiles.pop(profile_id, None)
            return self._save_unlocked()

    def get_profile(self, profile_id: str) -> Optional[Dict]:
        with self._lock:
            rec = self.profiles.get(profile_id)
            return dict(rec) if rec is not None else None

    def list_profiles(self) -> List[Dict]:
        with self._lock:
            items = [dict(v) for v in self.profiles.values()]
        items.sort(key=lambda p: str(p.get("name") or "").lower())
        return items

    def evaluate_status(self, profile: Dict, account_store: AccountStore) -> Tuple[str, str]:
        """Return (status_code, human_reason) for a profile given current account token states.

        status_code is one of: 'valid', 'expiring_soon', 'expired'.
        """
        src_id = str(profile.get("source_account_id") or "")
        tgt_id = str(profile.get("target_account_id") or "")
        src_label = profile.get("source_display_name") or src_id
        tgt_label = profile.get("target_display_name") or tgt_id

        src_status = account_store.get_account_token_status(src_id)
        if src_status == "missing":
            return "expired", f"Source account '{src_label}' is no longer saved."
        if src_status == "expired":
            return "expired", f"Source account '{src_label}' token expired. Re-authenticate first."

        tgt_status = account_store.get_account_token_status(tgt_id)
        if tgt_status == "missing":
            return "expired", f"Target account '{tgt_label}' is no longer saved."
        if tgt_status == "expired":
            return "expired", f"Target account '{tgt_label}' token expired. Re-authenticate first."

        exp_dt = parse_iso_datetime(profile.get("expires_at"))
        if exp_dt is not None:
            remaining = (exp_dt - datetime.now(timezone.utc)).total_seconds()
            if remaining <= 0:
                return "expired", "Preset expired (TTL reached). Re-authenticate accounts and renew or delete."
            if remaining <= PROFILE_EXPIRING_SOON_HOURS * 3600:
                return "expiring_soon", "Expiring within 24 hours."

        if src_status == "refreshable" or tgt_status == "refreshable":
            return "expiring_soon", "Uses saved refresh token (will verify on run)."
        return "valid", "Ready"

    def prune_expired(self, account_store: AccountStore) -> Tuple[int, Optional[str]]:
        """Remove all profiles that are currently expired or point to missing/expired accounts."""
        with self._lock:
            to_remove = [
                pid
                for pid, prof in self.profiles.items()
                if self.evaluate_status(prof, account_store)[0] == "expired"
            ]
            for pid in to_remove:
                self.profiles.pop(pid, None)
            if not to_remove:
                return 0, None
            ok, err = self._save_unlocked()
            return len(to_remove), (None if ok else err)
