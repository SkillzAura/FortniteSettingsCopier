"""Fortnite cloud storage API client with pooled session, streamed downloads, retries, and upload guards."""

import json
import os
from pathlib import Path
import re
import tempfile
import time
from typing import Dict, List, Optional, Set, Tuple, Union
from urllib.parse import quote

import requests

from fcss.constants import (
    DEFAULT_TIMEOUT,
    DOWNLOAD_CHUNK_SIZE,
    EPIC_CLOUD_BASE_URL,
    GET_RETRY_ATTEMPTS,
    GET_RETRY_BACKOFF_BASE,
    GET_RETRY_STATUS_CODES,
    MAX_DOWNLOAD_BYTES,
    MAX_UPLOAD_BYTES,
)
from fcss.epic_auth import EpicGamesAuth
from fcss.utils import format_http_error, format_size


class FortniteCloudStorage:
    """Handle Fortnite cloud storage operations."""

    def __init__(
        self,
        auth: EpicGamesAuth,
        timeout: Tuple[int, int] = DEFAULT_TIMEOUT,
        session: Optional[requests.Session] = None,
    ):
        self.auth = auth
        self.timeout = timeout
        self._session = session if session is not None else requests.Session()
        self.base_url = EPIC_CLOUD_BASE_URL
        self.restricted_files: Set[str] = {"clientsettingsswitch.sav"}
        self.uuid_pattern = re.compile(
            r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}_r\d+_a\d+\.sav$",
            re.IGNORECASE,
        )
        self.blacklisted_patterns: List[Union[str, re.Pattern]] = []

    def close(self) -> None:
        try:
            self._session.close()
        except Exception:
            pass

    def is_file_allowed(self, filename: str, allow_restricted: bool = False) -> bool:
        if not filename or not isinstance(filename, str):
            return False
        if not allow_restricted:
            if filename.strip().lower() in self.restricted_files:
                return False
            if self.uuid_pattern.match(filename):
                return False
            for pattern in self.blacklisted_patterns:
                if isinstance(pattern, re.Pattern):
                    if pattern.search(filename):
                        return False
                elif re.search(pattern, filename, re.IGNORECASE):
                    return False
        return True

    def _get_with_retry(
        self,
        url: str,
        headers: Dict[str, str],
        stream: bool = False,
    ) -> requests.Response:
        """Idempotent GET with exponential backoff on 429/5xx/transient network errors."""
        last_err: Optional[Exception] = None
        for attempt in range(GET_RETRY_ATTEMPTS):
            try:
                response = self._session.get(url, headers=headers, timeout=self.timeout, stream=stream)
                if response.status_code in GET_RETRY_STATUS_CODES and attempt < GET_RETRY_ATTEMPTS - 1:
                    response.close()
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

    def list_files(self, filter_restricted: bool = True) -> Tuple[bool, str, List[Dict]]:
        token, account_id = self.auth.get_credentials()
        if not token or not account_id:
            return False, "Authentication required.", []

        url = f"{self.base_url}/fortnite/api/cloudstorage/user/{account_id}"
        headers = {"Authorization": f"bearer {token}"}

        try:
            response = self._get_with_retry(url, headers)
            response.raise_for_status()
            data = response.json()
        except requests.RequestException as err:
            return False, format_http_error("Failed to list cloud storage files", err), []
        except (ValueError, json.JSONDecodeError):
            return False, "Failed to parse cloud storage file list (invalid JSON).", []

        if isinstance(data, list):
            files = [f for f in data if isinstance(f, dict)]
        elif isinstance(data, dict):
            if isinstance(data.get("files"), list):
                files = [f for f in data["files"] if isinstance(f, dict)]
            elif "data" in data:
                raw_data = data["data"]
                if isinstance(raw_data, list):
                    files = [f for f in raw_data if isinstance(f, dict)]
                elif isinstance(raw_data, dict):
                    files = [raw_data]
                else:
                    return False, f"Unexpected 'data' field type: {type(raw_data).__name__}", []
            elif isinstance(data.get("items"), list):
                files = [f for f in data["items"] if isinstance(f, dict)]
            elif "uniqueFilename" in data:
                files = [data]
            else:
                return False, f"Unexpected response format: {list(data.keys())}", []
        else:
            return False, f"Unexpected response type: {type(data).__name__}", []

        if filter_restricted:
            original_count = len(files)
            files = [f for f in files if self.is_file_allowed(f.get("uniqueFilename", ""))]
            filtered_count = original_count - len(files)
            if filtered_count > 0:
                return (
                    True,
                    f"Found {len(files)} file(s) in cloud storage (filtered {filtered_count} restricted).",
                    files,
                )

        return True, f"Found {len(files)} file(s) in cloud storage.", files

    def download_file(
        self,
        unique_filename: str,
        local_path: str,
        allow_restricted: bool = False,
    ) -> Tuple[bool, str]:
        token, account_id = self.auth.get_credentials()
        if not token or not account_id:
            return False, "Authentication required."
        if not self.is_file_allowed(unique_filename, allow_restricted=allow_restricted):
            return False, f"File '{unique_filename}' is restricted and cannot be downloaded."

        encoded_filename = quote(unique_filename, safe="")
        url = f"{self.base_url}/fortnite/api/cloudstorage/user/{account_id}/{encoded_filename}"
        headers = {"Authorization": f"bearer {token}"}

        target = Path(local_path)
        tmp_path: Optional[Path] = None
        total_bytes = 0
        try:
            response = self._get_with_retry(url, headers, stream=True)
            try:
                response.raise_for_status()
                content_len = response.headers.get("Content-Length")
                if content_len and content_len.isdigit() and int(content_len) > MAX_DOWNLOAD_BYTES:
                    return (
                        False,
                        f"Download aborted for '{unique_filename}': file exceeds {format_size(MAX_DOWNLOAD_BYTES)} safety limit.",
                    )

                target.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as tmp_file:
                    tmp_path = Path(tmp_file.name)
                    for chunk in response.iter_content(chunk_size=DOWNLOAD_CHUNK_SIZE):
                        if not chunk:
                            continue
                        total_bytes += len(chunk)
                        if total_bytes > MAX_DOWNLOAD_BYTES:
                            raise ValueError(
                                f"Download exceeded {format_size(MAX_DOWNLOAD_BYTES)} safety limit."
                            )
                        tmp_file.write(chunk)
                os.replace(tmp_path, target)
                tmp_path = None
            finally:
                response.close()
        except requests.RequestException as err:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
            return False, format_http_error(f"Download failed for '{unique_filename}'", err)
        except (OSError, ValueError) as err:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
            return False, f"Failed to save file '{local_path}': {err}"

        size_str = format_size(total_bytes)
        return True, f"Downloaded {unique_filename} ({size_str})\nSaved to: {target}"

    def upload_file(
        self,
        local_path: str,
        unique_filename: str,
        existing_filenames: Optional[Set[str]] = None,
        allow_restricted: bool = False,
    ) -> Tuple[bool, str]:
        token, account_id = self.auth.get_credentials()
        if not token or not account_id:
            return False, "Authentication required."

        path_obj = Path(local_path)
        if not path_obj.is_file():
            return False, f"Local file not found or is not a regular file: {local_path}"
        if not self.is_file_allowed(unique_filename, allow_restricted=allow_restricted):
            return False, f"File '{unique_filename}' is restricted and cannot be modified."

        try:
            file_size = path_obj.stat().st_size
        except OSError as err:
            return False, f"Failed to inspect local file '{local_path}': {err}"

        if file_size == 0:
            return False, f"Refusing to upload empty (0-byte) file '{unique_filename}' to prevent wiping cloud settings."
        if file_size > MAX_UPLOAD_BYTES:
            return (
                False,
                f"Refusing to upload '{unique_filename}' ({format_size(file_size)}): exceeds {format_size(MAX_UPLOAD_BYTES)} limit.",
            )

        try:
            file_data = path_obj.read_bytes()
        except OSError as err:
            return False, f"Failed to read local file '{local_path}': {err}"

        encoded_filename = quote(unique_filename, safe="")
        url = f"{self.base_url}/fortnite/api/cloudstorage/user/{account_id}/{encoded_filename}"
        headers = {
            "Authorization": f"bearer {token}",
            "Content-Type": "application/octet-stream",
        }

        try:
            response = self._session.put(url, headers=headers, data=file_data, timeout=self.timeout)
            response.raise_for_status()
        except requests.RequestException as err:
            return False, format_http_error(f"Upload failed for '{unique_filename}'", err)

        size_str = format_size(len(file_data))
        if existing_filenames is not None:
            normalized_existing = {name.lower() for name in existing_filenames if isinstance(name, str)}
            verb = "Replaced" if unique_filename.lower() in normalized_existing else "Uploaded"
        else:
            verb = "Uploaded/Replaced"
        return True, f"{verb} {unique_filename} ({size_str})\nStatus: {response.status_code}"

    def delete_file(self, unique_filename: str, allow_restricted: bool = False) -> Tuple[bool, str]:
        token, account_id = self.auth.get_credentials()
        if not token or not account_id:
            return False, "Authentication required."
        if not self.is_file_allowed(unique_filename, allow_restricted=allow_restricted):
            return False, f"File '{unique_filename}' is restricted and cannot be deleted."

        encoded_filename = quote(unique_filename, safe="")
        url = f"{self.base_url}/fortnite/api/cloudstorage/user/{account_id}/{encoded_filename}"
        headers = {"Authorization": f"bearer {token}"}

        try:
            response = self._session.delete(url, headers=headers, timeout=self.timeout)
            response.raise_for_status()
            return True, f"Deleted {unique_filename}\nStatus: {response.status_code}"
        except requests.RequestException as err:
            return False, format_http_error(f"Deletion failed for '{unique_filename}'", err)
