"""Minimal stdlib-only GitHub release auto-updater for FortniteSettingsCopier."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Dict, Optional, Tuple
import urllib.error
import urllib.request
import zipfile

from fcss.constants import APP_VERSION, GITHUB_LATEST_RELEASE_URL, UPDATE_TIMEOUT


def parse_version(tag: str) -> Tuple[int, ...]:
    """Parse a release tag like 'v1', 'v1.1', or 'v2.0.3' into a comparable integer tuple."""
    if not isinstance(tag, str):
        return (0,)
    cleaned = tag.strip().lstrip("vV")
    nums = [int(p) for p in re.findall(r"\d+", cleaned)]
    if not nums:
        return (0,)
    while len(nums) > 1 and nums[-1] == 0:
        nums.pop()
    return tuple(nums)


def is_newer_version(latest_tag: str, current_tag: str = APP_VERSION) -> bool:
    """Return True if latest_tag is strictly newer than current_tag."""
    a = parse_version(latest_tag)
    b = parse_version(current_tag)
    max_len = max(len(a), len(b))
    a_pad = a + (0,) * (max_len - len(a))
    b_pad = b + (0,) * (max_len - len(b))
    return a_pad > b_pad


def _pick_update_asset(release_data: Dict) -> Optional[Tuple[str, str]]:
    """Return (kind, download_url) preferring a .pyw asset, falling back to a .zip asset."""
    assets = release_data.get("assets")
    if not isinstance(assets, list):
        return None
    pyw_url: Optional[str] = None
    zip_url: Optional[str] = None
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "").lower()
        url = str(asset.get("browser_download_url") or "").strip()
        if not url.startswith("https://"):
            continue
        if name.endswith(".pyw") and pyw_url is None:
            pyw_url = url
        elif name.endswith(".zip") and zip_url is None:
            zip_url = url
    if pyw_url:
        return ("pyw", pyw_url)
    if zip_url:
        return ("zip", zip_url)
    return None


def check_latest_release(
    current_version: str = APP_VERSION,
    api_url: str = GITHUB_LATEST_RELEASE_URL,
    timeout: int = UPDATE_TIMEOUT,
) -> Optional[Dict]:
    """Fetch latest GitHub release info. Returns update dict if newer, else None (fails silently)."""
    req = urllib.request.Request(
        api_url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"FortniteSettingsCopier/{current_version}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            raw = resp.read().decode("utf-8", errors="replace")
        data = json.loads(raw)
    except (urllib.error.URLError, urllib.error.HTTPError, OSError, ValueError, json.JSONDecodeError):
        return None

    if not isinstance(data, dict):
        return None
    tag_name = str(data.get("tag_name") or "").strip()
    if not tag_name or not is_newer_version(tag_name, current_version):
        return None

    asset = _pick_update_asset(data)
    return {
        "tag_name": tag_name,
        "html_url": str(data.get("html_url") or "https://github.com/SkillzAura/FortniteSettingsCopier/releases/latest"),
        "body": str(data.get("body") or "").strip(),
        "asset_kind": asset[0] if asset else None,
        "asset_url": asset[1] if asset else None,
    }


def _download_bytes(url: str, timeout: int = 30) -> bytes:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": f"FortniteSettingsCopier/{APP_VERSION}"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _extract_pyw_from_zip(zip_path: Path, out_pyw: Path) -> bool:
    """Extract only FortniteSettingsCopier.pyw (or the first .pyw) — never touches accounts.json or backups."""
    with zipfile.ZipFile(zip_path, "r") as zf:
        candidates = [
            name for name in zf.namelist()
            if name.lower().endswith(".pyw") and not name.endswith("/")
        ]
        if not candidates:
            return False
        preferred = next(
            (n for n in candidates if Path(n).name.lower() == "fortnitesettingscopier.pyw"),
            candidates[0],
        )
        out_pyw.write_bytes(zf.read(preferred))
        return True


def get_running_script_path() -> Optional[Path]:
    """Return the path of the running single-file .pyw script (or None if frozen/interactive)."""
    if getattr(sys, "frozen", False):
        return None
    argv0 = sys.argv[0] if sys.argv else ""
    if not argv0:
        return None
    candidate = Path(argv0).resolve()
    if candidate.is_file() and candidate.suffix.lower() in (".pyw", ".py"):
        return candidate
    return None


def download_and_replace_script(
    asset_kind: str,
    asset_url: str,
    target_script: Path,
) -> Tuple[bool, str]:
    """Download update to a temp folder and atomically replace target_script."""
    tmp_dir: Optional[str] = None
    staged_in_target: Optional[Path] = None
    try:
        tmp_dir = tempfile.mkdtemp(prefix="fsc_update_")
        tmp_path = Path(tmp_dir)
        new_pyw = tmp_path / "FortniteSettingsCopier.pyw"

        raw = _download_bytes(asset_url)
        if asset_kind == "pyw":
            new_pyw.write_bytes(raw)
        elif asset_kind == "zip":
            zip_file = tmp_path / "update.zip"
            zip_file.write_bytes(raw)
            if not _extract_pyw_from_zip(zip_file, new_pyw):
                return False, "No .pyw file was found inside the release zip."
        else:
            return False, "No compatible update file found in this release."

        if not new_pyw.is_file() or new_pyw.stat().st_size == 0:
            return False, "Downloaded update file was empty."

        # Stage next to target_script so os.replace is atomic on the same filesystem
        with tempfile.NamedTemporaryFile(
            dir=target_script.parent,
            delete=False,
            suffix=".upd.tmp",
        ) as out_f:
            staged_in_target = Path(out_f.name)
            out_f.write(new_pyw.read_bytes())

        os.replace(staged_in_target, target_script)
        staged_in_target = None
        return True, "Update downloaded and installed."
    except Exception as err:
        if staged_in_target is not None:
            try:
                staged_in_target.unlink(missing_ok=True)
            except OSError:
                pass
        return False, f"Update failed: {err}"
    finally:
        if tmp_dir:
            try:
                import shutil

                shutil.rmtree(tmp_dir, ignore_errors=True)
            except OSError:
                pass


def relaunch_script(target_script: Path) -> None:
    """Spawn the updated script cleanly using the current Python interpreter."""
    kwargs = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0)
    subprocess.Popen([sys.executable, str(target_script)], cwd=str(target_script.parent), **kwargs)
