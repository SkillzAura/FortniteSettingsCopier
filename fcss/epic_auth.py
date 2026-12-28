"""Epic Games OAuth authentication, token expiry tracking, and Legendary read-only import."""

import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import threading
import time
from typing import Dict, Iterable, Optional, Tuple
from urllib.parse import quote

import requests

from fcss.constants import (
    DEFAULT_TIMEOUT,
    EPIC_AUTH_BASE_URL,
    EPIC_CLIENT_ID,
    EPIC_CLIENT_SECRET,
    GET_RETRY_ATTEMPTS,
    GET_RETRY_BACKOFF_BASE,
    GET_RETRY_STATUS_CODES,
    REVOKE_TIMEOUT,
    SWITCH_ACCOUNT_MODE,
)
from fcss.utils import find_pc_launcher_user_jsons, format_account_label, read_legendary_user_json


def _resolve_expiry_iso(result: Dict, iso_key: str, seconds_key: str) -> Optional[str]:
    """Extract an ISO expiry timestamp or compute it from a seconds-remaining field."""
    raw_iso = result.get(iso_key)
    if isinstance(raw_iso, str) and raw_iso.strip():
        return raw_iso.strip()
    raw_secs = result.get(seconds_key)
    if isinstance(raw_secs, (int, float)) and raw_secs > 0:
        return (datetime.now(timezone.utc) + timedelta(seconds=raw_secs)).astimezone().isoformat(timespec="seconds")
    return None


class EpicGamesAuth:
    """Handle Epic Games authentication, refresh, Legendary import, and session lifecycle."""

    AUTH_BASE_URL = EPIC_AUTH_BASE_URL

    def __init__(
        self,
        timeout: Tuple[int, int] = DEFAULT_TIMEOUT,
        session: Optional[requests.Session] = None,
    ):
        self.client_id = EPIC_CLIENT_ID
        self.client_secret = EPIC_CLIENT_SECRET
        self.timeout = timeout
        self._session = session if session is not None else requests.Session()
        self.access_token: Optional[str] = None
        self.account_id: Optional[str] = None
        self.refresh_token: Optional[str] = None
        self.display_name: Optional[str] = None
        self.expires_at: Optional[str] = None
        self.refresh_expires_at: Optional[str] = None
        self._lock = threading.Lock()
        self._refresh_lock = threading.Lock()

    def close(self) -> None:
        try:
            self._session.close()
        except Exception:
            pass

    def is_authenticated(self) -> bool:
        with self._lock:
            return bool(self.access_token and self.account_id)

    def get_credentials(self) -> Tuple[Optional[str], Optional[str]]:
        with self._lock:
            return self.access_token, self.account_id

    def get_session_snapshot(self) -> Dict[str, Optional[str]]:
        with self._lock:
            return {
                "access_token": self.access_token,
                "account_id": self.account_id,
                "refresh_token": self.refresh_token,
                "display_name": self.display_name,
                "expires_at": self.expires_at,
                "refresh_expires_at": self.refresh_expires_at,
            }

    def load_session(
        self,
        account_id: str,
        access_token: str,
        refresh_token: Optional[str] = None,
        display_name: Optional[str] = None,
        expires_at: Optional[str] = None,
        refresh_expires_at: Optional[str] = None,
    ) -> None:
        with self._lock:
            self.account_id = account_id
            self.access_token = access_token
            self.refresh_token = refresh_token
            self.display_name = display_name
            self.expires_at = expires_at
            self.refresh_expires_at = refresh_expires_at

    def clear_session(self) -> None:
        with self._lock:
            self.access_token = None
            self.account_id = None
            self.refresh_token = None
            self.display_name = None
            self.expires_at = None
            self.refresh_expires_at = None

    def get_auth_header(self) -> str:
        auth_string = f"{self.client_id}:{self.client_secret}"
        return base64.b64encode(auth_string.encode("utf-8")).decode("ascii")

    def get_authorization_url(self, mode: str = "login") -> str:
        redirect_target = (
            f"https://www.epicgames.com/id/api/redirect?clientId={self.client_id}&responseType=code"
        )
        encoded_redirect = quote(redirect_target, safe="/")
        login_url = f"https://www.epicgames.com/id/login?redirectUrl={encoded_redirect}"

        normalized = (mode or SWITCH_ACCOUNT_MODE).strip().lower()
        if normalized == "login":
            return login_url
        if normalized == "switch_account":
            return f"https://www.epicgames.com/id/login/switch-account?redirectUrl={encoded_redirect}"
        if normalized == "prompt_login":
            return f"https://www.epicgames.com/id/login?prompt=login&redirectUrl={encoded_redirect}"
        if normalized == "logout":
            return f"https://www.epicgames.com/id/logout?redirectUrl={quote(login_url, safe='/')}"
        raise ValueError(f"Unsupported authorization URL mode: {mode!r}")

    def _request_token(
        self,
        data: Dict[str, str],
        fallback_display_name: Optional[str] = None,
        revoke_same_account_old_token: bool = True,
    ) -> Tuple[bool, str]:
        """Single-attempt OAuth token POST.

        IMPORTANT: Never auto-retry token POST requests — Epic authorization codes
        are single-use and refresh tokens can rotate on use.
        """
        url = f"{self.AUTH_BASE_URL}/account/api/oauth/token"
        headers = {
            "Authorization": f"basic {self.get_auth_header()}",
            "Content-Type": "application/x-www-form-urlencoded",
        }

        try:
            response = self._session.post(url, headers=headers, data=data, timeout=self.timeout)
        except requests.RequestException as err:
            return False, f"Network error during authentication: {err}"

        if response.status_code != 200:
            try:
                error_data = response.json()
                error_msg = error_data.get("errorMessage", "Unknown error")
            except (ValueError, json.JSONDecodeError):
                error_msg = (response.text or "").strip()[:400] or "Unknown error"
            return False, f"Authentication failed ({response.status_code}): {error_msg}"

        try:
            result = response.json()
        except (ValueError, json.JSONDecodeError):
            return False, "Authentication failed: Epic returned invalid JSON."

        new_token = result.get("access_token")
        new_account_id = result.get("account_id")
        new_refresh = result.get("refresh_token")
        new_display_name = result.get("displayName") or fallback_display_name
        new_expires_at = _resolve_expiry_iso(result, "expires_at", "expires_in")
        new_refresh_expires_at = _resolve_expiry_iso(result, "refresh_expires_at", "refresh_expires")

        if not new_token or not new_account_id:
            return False, "Authentication failed: Missing token or account ID."

        token_to_revoke: Optional[str] = None
        with self._lock:
            old_token = self.access_token
            old_account_id = self.account_id
            old_refresh = self.refresh_token
            old_refresh_exp = self.refresh_expires_at
            if not new_display_name and old_account_id == new_account_id:
                new_display_name = self.display_name
            if not new_refresh and old_account_id == new_account_id:
                new_refresh = old_refresh
            if not new_refresh_expires_at and old_account_id == new_account_id:
                new_refresh_expires_at = old_refresh_exp

            if (
                revoke_same_account_old_token
                and old_token
                and old_account_id == new_account_id
                and old_token != new_token
            ):
                token_to_revoke = old_token

            self.access_token = new_token
            self.account_id = new_account_id
            self.refresh_token = new_refresh
            self.display_name = new_display_name
            self.expires_at = new_expires_at
            self.refresh_expires_at = new_refresh_expires_at

        # Revoke superseded token asynchronously so sign-in isn't stalled up to 8s
        if token_to_revoke:
            threading.Thread(
                target=self.revoke_token,
                args=(token_to_revoke,),
                daemon=True,
            ).start()

        return True, f"Authentication successful! Account: {format_account_label(new_account_id, new_display_name)}"

    def exchange_code_login(self, exchange_code: str) -> Tuple[bool, str]:
        return self._request_token(
            {"grant_type": "authorization_code", "code": exchange_code, "token_type": "eg1"},
            revoke_same_account_old_token=True,
        )

    def exchange_grant_login(
        self,
        exchange_code: str,
        fallback_display_name: Optional[str] = None,
    ) -> Tuple[bool, str]:
        return self._request_token(
            {"grant_type": "exchange_code", "exchange_code": exchange_code, "token_type": "eg1"},
            fallback_display_name=fallback_display_name,
            revoke_same_account_old_token=True,
        )

    def refresh_token_login(
        self,
        refresh_token: str,
        fallback_display_name: Optional[str] = None,
    ) -> Tuple[bool, str]:
        return self._request_token(
            {"grant_type": "refresh_token", "refresh_token": refresh_token, "token_type": "eg1"},
            fallback_display_name=fallback_display_name,
            revoke_same_account_old_token=False,
        )

    def try_refresh_current_session(self) -> Tuple[bool, str]:
        """Attempt a single silent refresh using the current session's refresh token."""
        with self._refresh_lock:
            snap = self.get_session_snapshot()
            refresh_tok = snap.get("refresh_token")
            if not refresh_tok:
                return False, "No refresh token available."
            return self.refresh_token_login(
                refresh_tok,
                fallback_display_name=snap.get("display_name"),
            )

    def revoke_token(self, token: str) -> bool:
        if not token:
            return False
        encoded_token = quote(token, safe="")
        url = f"{self.AUTH_BASE_URL}/account/api/oauth/sessions/kill/{encoded_token}"
        headers = {"Authorization": f"bearer {token}"}
        try:
            response = self._session.delete(url, headers=headers, timeout=REVOKE_TIMEOUT)
            return response.status_code in (200, 204, 404)
        except requests.RequestException:
            return False

    def revoke_tokens_parallel(self, tokens: Iterable[str]) -> Dict[str, bool]:
        """Revoke multiple tokens concurrently instead of stalling sequentially."""
        unique = [t for t in dict.fromkeys(tokens) if t]
        if not unique:
            return {}
        results: Dict[str, bool] = {}
        with ThreadPoolExecutor(max_workers=min(6, len(unique))) as pool:
            futures = {pool.submit(self.revoke_token, tok): tok for tok in unique}
            for fut, tok in futures.items():
                try:
                    results[tok] = bool(fut.result())
                except Exception:
                    results[tok] = False
        return results

    def _get_with_retry(self, url: str, headers: Dict[str, str]) -> requests.Response:
        """Idempotent GET with brief exponential backoff on 429/5xx/transient network errors."""
        last_err: Optional[Exception] = None
        for attempt in range(GET_RETRY_ATTEMPTS):
            try:
                response = self._session.get(url, headers=headers, timeout=self.timeout)
                if response.status_code in GET_RETRY_STATUS_CODES and attempt < GET_RETRY_ATTEMPTS - 1:
                    time.sleep(GET_RETRY_BACKOFF_BASE * (2 ** attempt))
                    continue
                return response
            except (requests.ConnectionError, requests.Timeout) as err:
                last_err = err
                if attempt < GET_RETRY_ATTEMPTS - 1:
                    time.sleep(GET_RETRY_BACKOFF_BASE * (2 ** attempt))
                    continue
                raise
        raise last_err if last_err else requests.RequestException("GET failed after retries")

    def verify_token_info(self, token: Optional[str] = None) -> Optional[Dict]:
        target_token = token
        if target_token is None:
            target_token, _ = self.get_credentials()
        if not target_token:
            return None

        url = f"{self.AUTH_BASE_URL}/account/api/oauth/verify"
        headers = {"Authorization": f"bearer {target_token}"}
        try:
            response = self._get_with_retry(url, headers)
            if response.status_code == 200:
                data = response.json()
                return data if isinstance(data, dict) else {}
            return None
        except (requests.RequestException, ValueError, json.JSONDecodeError):
            return None

    def create_exchange_code_from_token(self, bearer_token: str) -> Tuple[bool, str]:
        url = f"{self.AUTH_BASE_URL}/account/api/oauth/exchange"
        headers = {"Authorization": f"bearer {bearer_token}"}
        try:
            response = self._get_with_retry(url, headers)
        except requests.RequestException as err:
            return False, f"Network error requesting exchange code: {err}"

        if response.status_code != 200:
            return False, f"Exchange code request failed (status {response.status_code})."

        try:
            data = response.json()
        except (ValueError, json.JSONDecodeError):
            return False, "Epic returned invalid JSON for exchange code."

        code = data.get("code") if isinstance(data, dict) else None
        if not isinstance(code, str) or not code.strip():
            return False, "Exchange code response did not contain a code."
        return True, code.strip()

    def restore_saved_account(self, record: Dict[str, Optional[str]]) -> Tuple[bool, str, bool]:
        account_id = record.get("account_id")
        display_name = record.get("display_name")
        access_token = record.get("access_token")
        refresh_token = record.get("refresh_token")
        expires_at = record.get("expires_at")
        refresh_expires_at = record.get("refresh_expires_at")

        if not account_id:
            return False, "Saved account record is missing an account ID.", False

        if access_token:
            info = self.verify_token_info(access_token)
            if info is not None:
                resolved_name = info.get("display_name") or info.get("displayName") or display_name
                resolved_exp = _resolve_expiry_iso(info, "expires_at", "expires_in") or expires_at
                self.load_session(
                    account_id=account_id,
                    access_token=access_token,
                    refresh_token=refresh_token,
                    display_name=resolved_name,
                    expires_at=resolved_exp,
                    refresh_expires_at=refresh_expires_at,
                )
                changed = (resolved_name != display_name) or (resolved_exp != expires_at)
                return (
                    True,
                    f"Restored active session: {format_account_label(account_id, resolved_name)}",
                    changed,
                )

        if refresh_token:
            ok, msg = self.refresh_token_login(refresh_token, fallback_display_name=display_name)
            if ok:
                snap = self.get_session_snapshot()
                return (
                    True,
                    f"Refreshed saved session: {format_account_label(snap['account_id'], snap['display_name'])}",
                    True,
                )
            return False, f"Saved session for {format_account_label(account_id, display_name)} expired ({msg}).", False

        return False, f"Saved session for {format_account_label(account_id, display_name)} expired. Please re-authenticate.", False

    def import_from_pc(self, user_json_path: Optional[Path] = None) -> Tuple[bool, str, str]:
        """Strictly read-only scan of PC launchers (Legendary, Rare, Heroic) for an active session."""
        if user_json_path is not None:
            candidates = [("PC launcher", user_json_path)]
        else:
            candidates = find_pc_launcher_user_jsons()

        if not candidates:
            return (
                False,
                "No active launcher session found on this PC (checked Legendary, Rare, and Heroic).",
                "missing",
            )

        notes = []
        for source_name, path in candidates:
            data, resolved_path, err = read_legendary_user_json(path)
            if err or data is None:
                continue
            lgd_token = data.get("access_token")
            lgd_account_id = data.get("account_id")
            lgd_name = data.get("displayName") or data.get("display_name")
            label = format_account_label(lgd_account_id, lgd_name)

            if not isinstance(lgd_token, str) or not lgd_token.strip():
                notes.append(f"{source_name}: no active login found.")
                continue

            info = self.verify_token_info(lgd_token.strip())
            if info is None:
                notes.append(
                    f"Found {source_name} account {label}, but its session expired "
                    "(left untouched so your launcher stays signed in)."
                )
                continue

            resolved_name = info.get("display_name") or info.get("displayName") or lgd_name
            ok_code, code_or_err = self.create_exchange_code_from_token(lgd_token.strip())
            if not ok_code:
                notes.append(f"Found {source_name} account {format_account_label(lgd_account_id, resolved_name)}, but {code_or_err}")
                continue

            ok_login, login_msg = self.exchange_grant_login(code_or_err, fallback_display_name=resolved_name)
            if not ok_login:
                notes.append(f"{source_name} import failed for {label}: {login_msg}")
                continue

            snap = self.get_session_snapshot()
            return (
                True,
                f"Loaded active account from {source_name}: {format_account_label(snap['account_id'], snap['display_name'])}",
                "ok",
            )

        if notes:
            return False, " ".join(notes), "expired"
        return False, "No active launcher session found on this PC.", "missing"

    def import_from_legendary(self, user_json_path: Optional[Path] = None) -> Tuple[bool, str, str]:
        """Backward-compatible wrapper around import_from_pc."""
        return self.import_from_pc(user_json_path=user_json_path)
