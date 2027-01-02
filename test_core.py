"""Unit tests for pure logic in FortniteSettingsCopier."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import requests

from fcss.cloud_storage import FortniteCloudStorage
from fcss.epic_auth import EpicGamesAuth
from fcss.security import DPAPI_PREFIX, decrypt_secret, encrypt_secret, is_dpapi_available
from fcss.store import AccountStore, PreferencesStore, SyncProfileStore
from fcss.updater import _extract_pyw_from_zip, _pick_update_asset, is_newer_version, parse_version
from fcss.utils import (
    compute_file_hash,
    extract_code_from_input,
    file_matches_cloud_entry,
    safe_join_directory,
    sanitize_local_filename,
    scan_backups,
    write_backup_metadata,
)


def _mock_response(status=200, json_data=None, content=b"", headers=None, text=""):
    resp = MagicMock()
    resp.status_code = status
    resp.headers = headers or {}
    resp.text = text or (json.dumps(json_data) if json_data is not None else "")
    resp.json.return_value = json_data if json_data is not None else {}
    resp.content = content
    resp.iter_content = lambda chunk_size=65536: [content] if content else []
    resp.close = lambda: None
    if status >= 400:
        err = requests.HTTPError(f"HTTP {status}", response=resp)
        resp.raise_for_status.side_effect = err
    else:
        resp.raise_for_status.return_value = None
    return resp


class TestUtils(unittest.TestCase):
    def test_extract_code(self):
        code = "a" * 32
        self.assertEqual(extract_code_from_input(code), code)
        self.assertEqual(extract_code_from_input(json.dumps({"authorizationCode": code})), code)
        self.assertEqual(
            extract_code_from_input(json.dumps({"redirectUrl": f"https://www.epicgames.com/id/api/redirect?code={code}"})),
            code,
        )
        self.assertEqual(extract_code_from_input(f"https://example.com/?code={code}"), code)
        self.assertIsNone(extract_code_from_input("not a code!"))

    def test_sanitize_and_safe_join(self):
        self.assertEqual(sanitize_local_filename("../../CON"), "_CON")
        self.assertEqual(sanitize_local_filename("a/b\\c:d.sav"), "c_d.sav")
        with tempfile.TemporaryDirectory() as tmp:
            p = safe_join_directory(tmp, "../evil/ClientSettings.Sav")
            self.assertEqual(p.parent, Path(tmp).resolve())
            self.assertEqual(p.name, "ClientSettings.Sav")

    def test_backup_metadata_and_scan(self):
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "Alt_before_sync_20261228_120000"
            bdir.mkdir()
            bfile = bdir / "ClientSettings.Sav"
            bfile.write_bytes(b"hello-world")
            ok, err = write_backup_metadata(
                bfile,
                filename="ClientSettings.Sav",
                target_account_id="alt_id",
                target_display_name="AltAccount",
                source_account_id="main_id",
                source_display_name="MainAccount",
                backup_reason="before_sync",
            )
            self.assertTrue(ok, err)
            recs = scan_backups(Path(tmp))
            self.assertEqual(len(recs), 1)
            self.assertEqual(recs[0]["target_display_name"], "AltAccount")
            self.assertEqual(recs[0]["source_display_name"], "MainAccount")
            self.assertEqual(recs[0]["sha256"], compute_file_hash(bfile, "sha256"))


class TestSecurityAndStores(unittest.TestCase):
    def test_dpapi_roundtrip(self):
        secret = "super-secret-epic-token-12345"
        enc = encrypt_secret(secret)
        if is_dpapi_available():
            self.assertTrue(enc.startswith(DPAPI_PREFIX))
            self.assertNotIn(secret, enc)
        self.assertEqual(decrypt_secret(enc), secret)
        # Legacy plaintext passes through
        self.assertEqual(decrypt_secret("legacy-plain"), "legacy-plain")

    def test_account_store_migrates_plaintext(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "accounts.json"
            path.write_text(
                json.dumps(
                    {
                        "active_account_id": "acc1",
                        "accounts": {
                            "acc1": {
                                "account_id": "acc1",
                                "display_name": "Main",
                                "access_token": "tok1",
                                "refresh_token": "ref1",
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            store = AccountStore(path)
            rec = store.get_account("acc1")
            self.assertEqual(rec["access_token"], "tok1")
            self.assertEqual(rec["refresh_token"], "ref1")
            if is_dpapi_available():
                raw_disk = path.read_text(encoding="utf-8")
                self.assertIn(DPAPI_PREFIX, raw_disk)
                self.assertNotIn('"tok1"', raw_disk)

    def test_preferences_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "settings.json"
            prefs = PreferencesStore(p)
            prefs.set("theme_mode", "dark")
            prefs.set("window_width", 1024)
            prefs2 = PreferencesStore(p)
            self.assertEqual(prefs2.get("theme_mode"), "dark")
            self.assertEqual(prefs2.get("window_width"), 1024)

    def test_sync_profiles_expiry_and_prune(self):
        with tempfile.TemporaryDirectory() as tmp:
            astore = AccountStore(Path(tmp) / "accounts.json")
            future = (datetime.now(timezone.utc) + timedelta(days=5)).isoformat()
            past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
            astore.upsert_account("src", "Main", "t1", "r1", expires_at=future, refresh_expires_at=future)
            astore.upsert_account("tgt", "Alt", "t2", "r2", expires_at=future, refresh_expires_at=future)

            pstore = SyncProfileStore(Path(tmp) / "sync_profiles.json")
            saved, err = pstore.save_profile(
                name="Main to Alt",
                source_account_id="src",
                source_display_name="Main",
                target_account_id="tgt",
                target_display_name="Alt",
                mode="selected",
                filenames=["ClientSettings.Sav"],
                ttl_days=30,  # Should be capped by 5-day refresh expiry!
                source_refresh_expires_at=future,
                target_refresh_expires_at=future,
            )
            self.assertIsNone(err)
            status, _ = pstore.evaluate_status(saved, astore)
            self.assertEqual(status, "valid")

            # Now expire target token -> profile must become expired too
            astore.upsert_account("tgt", "Alt", "t2", "r2", expires_at=past, refresh_expires_at=past)
            status, reason = pstore.evaluate_status(saved, astore)
            self.assertEqual(status, "expired")
            self.assertIn("Alt", reason)

            pruned, _ = pstore.prune_expired(astore)
            self.assertEqual(pruned, 1)
            self.assertEqual(pstore.list_profiles(), [])


class TestAuthAndCloud(unittest.TestCase):
    def test_auth_code_post_never_auto_retries(self):
        session = MagicMock()
        session.post.return_value = _mock_response(status=503, json_data={"errorMessage": "Service down"})
        auth = EpicGamesAuth(session=session)
        ok, msg = auth.exchange_code_login("a" * 32)
        self.assertFalse(ok)
        self.assertEqual(session.post.call_count, 1)  # STRICTLY single attempt!

        session.post.reset_mock()
        session.post.side_effect = requests.Timeout("timed out")
        ok2, _ = auth.exchange_code_login("b" * 32)
        self.assertFalse(ok2)
        self.assertEqual(session.post.call_count, 1)  # STRICTLY single attempt!

    @patch("fcss.epic_auth.time.sleep", return_value=None)
    def test_verify_get_retries_on_503(self, _mock_sleep):
        session = MagicMock()
        session.get.side_effect = [
            _mock_response(status=503),
            _mock_response(status=200, json_data={"display_name": "PlayerOne"}),
        ]
        auth = EpicGamesAuth(session=session)
        info = auth.verify_token_info("tok")
        self.assertEqual(info, {"display_name": "PlayerOne"})
        self.assertEqual(session.get.call_count, 2)

    def test_upload_guards_and_case_normalization(self):
        auth = EpicGamesAuth()
        auth.load_session("acc1", "tok1")
        session = MagicMock()
        session.put.return_value = _mock_response(status=204)
        cloud = FortniteCloudStorage(auth, session=session)

        with tempfile.TemporaryDirectory() as tmp:
            empty_file = Path(tmp) / "empty.sav"
            empty_file.write_bytes(b"")
            ok, msg = cloud.upload_file(str(empty_file), "ClientSettings.Sav")
            self.assertFalse(ok)
            self.assertIn("0-byte", msg)
            session.put.assert_not_called()

            real_file = Path(tmp) / "ClientSettings.Sav"
            real_file.write_bytes(b"settings-data")
            ok, msg = cloud.upload_file(
                str(real_file),
                "ClientSettings.Sav",
                existing_filenames={"CLIENTSETTINGS.SAV"},  # uppercase passed!
            )
            self.assertTrue(ok)
            self.assertTrue(msg.startswith("Replaced "))

    @patch("fcss.cloud_storage.time.sleep", return_value=None)
    def test_cloud_list_retries_get_and_hash_match(self, _mock_sleep):
        auth = EpicGamesAuth()
        auth.load_session("acc1", "tok1")
        session = MagicMock()
        session.get.side_effect = [
            _mock_response(status=429),
            _mock_response(status=200, json_data=[{"uniqueFilename": "ClientSettings.Sav", "length": 5}]),
        ]
        cloud = FortniteCloudStorage(auth, session=session)
        ok, _, files = cloud.list_files()
        self.assertTrue(ok)
        self.assertEqual(len(files), 1)
        self.assertEqual(session.get.call_count, 2)

        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "ClientSettings.Sav"
            f.write_bytes(b"hello")
            h = compute_file_hash(f, "sha256")
            self.assertTrue(file_matches_cloud_entry(f, {"hash256": h}))
            self.assertFalse(file_matches_cloud_entry(f, {"hash256": "0" * 64}))


class TestUpdater(unittest.TestCase):
    def test_version_comparison(self):
        self.assertEqual(parse_version("v1"), (1,))
        self.assertEqual(parse_version("v1.0.0"), (1,))
        self.assertTrue(is_newer_version("v1.1", "v1"))
        self.assertTrue(is_newer_version("v2.0", "v1.9"))
        self.assertFalse(is_newer_version("v1.0", "v1"))
        self.assertFalse(is_newer_version("v1.1", "v1.2"))

    def test_pick_asset_prefers_pyw(self):
        release = {
            "assets": [
                {"name": "FortniteSettingsCopier-v1.2.zip", "browser_download_url": "https://example.com/a.zip"},
                {"name": "FortniteSettingsCopier.pyw", "browser_download_url": "https://example.com/a.pyw"},
            ]
        }
        self.assertEqual(_pick_update_asset(release), ("pyw", "https://example.com/a.pyw"))
        zip_only = {"assets": [release["assets"][0]]}
        self.assertEqual(_pick_update_asset(zip_only), ("zip", "https://example.com/a.zip"))

    def test_extract_pyw_ignores_accounts_and_backups(self):
        import zipfile

        with tempfile.TemporaryDirectory() as tmp:
            zpath = Path(tmp) / "rel.zip"
            with zipfile.ZipFile(zpath, "w") as zf:
                zf.writestr("FortniteSettingsCopier.pyw", b"print('ok')")
                zf.writestr("accounts.json", b"{}")
                zf.writestr("backups/x.sav", b"bad")
            out_pyw = Path(tmp) / "out.pyw"
            self.assertTrue(_extract_pyw_from_zip(zpath, out_pyw))
            self.assertEqual(out_pyw.read_bytes(), b"print('ok')")
            self.assertFalse((Path(tmp) / "accounts.json").exists())
            self.assertFalse((Path(tmp) / "backups").exists())


if __name__ == "__main__":
    unittest.main()
