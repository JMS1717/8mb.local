"""Regression coverage for live auth toggles and persisted credentials."""
from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.security import HTTPBasicCredentials

from app.auth import basic_auth


class TestAuthRuntime(unittest.TestCase):
    def test_live_enable_uses_credentials_stored_in_env_file(self):
        env_patch = {k: v for k, v in os.environ.items() if k not in ("AUTH_USER", "AUTH_PASS")}
        env_patch["AUTH_ENABLED"] = "true"
        with patch.dict(os.environ, env_patch, clear=True), \
             patch("app.auth.settings_manager.read_env_file", return_value={
                 "AUTH_USER": "stored-user",
                 "AUTH_PASS": "stored-pass",
                 "AUTH_ENABLED": "true",
             }), \
             patch("app.auth.settings_manager.get_auth_settings", return_value={
                 "auth_enabled": True,
                 "auth_user": "stored-user",
             }):
            basic_auth(HTTPBasicCredentials(username="stored-user", password="stored-pass"))

    def test_invalid_credentials_raise_401(self):
        env_patch = {k: v for k, v in os.environ.items() if k not in ("AUTH_USER", "AUTH_PASS")}
        env_patch["AUTH_ENABLED"] = "true"
        with patch.dict(os.environ, env_patch, clear=True), \
             patch("app.auth.settings_manager.read_env_file", return_value={
                 "AUTH_USER": "stored-user",
                 "AUTH_PASS": "stored-pass",
                 "AUTH_ENABLED": "true",
             }), \
             patch("app.auth.settings_manager.get_auth_settings", return_value={
                 "auth_enabled": True,
                 "auth_user": "stored-user",
             }):
            with self.assertRaisesRegex(Exception, "Invalid authentication"):
                basic_auth(HTTPBasicCredentials(username="stored-user", password="wrong"))

    def test_missing_credentials_include_browser_challenge(self):
        with patch.dict(os.environ, {
            "AUTH_ENABLED": "true",
            "AUTH_USER": "stored-user",
            "AUTH_PASS": "stored-pass",
        }, clear=False), \
             patch("app.auth.settings_manager.read_env_file", return_value={
                 "AUTH_USER": "stored-user",
                 "AUTH_PASS": "stored-pass",
                 "AUTH_ENABLED": "true",
             }), \
             patch("app.auth.settings_manager.get_auth_settings", return_value={
                 "auth_enabled": True,
                 "auth_user": "stored-user",
             }):
            with self.assertRaises(HTTPException) as raised:
                basic_auth(None)

        self.assertEqual(raised.exception.status_code, 401)
        self.assertEqual(
            raised.exception.headers.get("WWW-Authenticate"),
            'Basic realm="8mb.local"',
        )


class TestAuthSecurityHardening(unittest.TestCase):
    def test_get_auth_settings_hides_username_when_unauthenticated(self):
        from fastapi.testclient import TestClient
        from app import main

        env_vars = {
            "AUTH_ENABLED": "true",
            "AUTH_USER": "secret-admin",
            "AUTH_PASS": "secret-pass",
        }
        with (
            patch.dict(os.environ, env_vars, clear=False),
            patch("app.auth.settings_manager.read_env_file", return_value=env_vars),
            patch("app.routers.settings.settings_manager.read_env_file", return_value=env_vars),
        ):
            client = TestClient(main.app)

            unauth = client.get("/api/settings/auth")
            self.assertEqual(unauth.status_code, 200)
            self.assertEqual(unauth.json(), {"auth_enabled": True, "auth_user": None})

            bad_auth = client.get("/api/settings/auth", auth=("secret-admin", "wrong"))
            self.assertEqual(bad_auth.status_code, 200)
            self.assertEqual(bad_auth.json(), {"auth_enabled": True, "auth_user": None})

            good_auth = client.get("/api/settings/auth", auth=("secret-admin", "secret-pass"))
            self.assertEqual(good_auth.status_code, 200)
            self.assertEqual(good_auth.json(), {"auth_enabled": True, "auth_user": "secret-admin"})

    def test_get_auth_settings_keeps_username_when_auth_disabled(self):
        from fastapi.testclient import TestClient
        from app import main

        env_vars = {
            "AUTH_ENABLED": "false",
            "AUTH_USER": "admin",
            "AUTH_PASS": "",
        }
        with (
            patch.dict(os.environ, env_vars, clear=False),
            patch("app.auth.settings_manager.read_env_file", return_value=env_vars),
            patch("app.routers.settings.settings_manager.read_env_file", return_value=env_vars),
        ):
            resp = TestClient(main.app).get("/api/settings/auth")
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.json(), {"auth_enabled": False, "auth_user": "admin"})

    def test_env_writer_and_auth_endpoints_reject_newlines_and_nulls(self):
        import tempfile
        from pathlib import Path
        from fastapi.testclient import TestClient
        from app import main, settings_manager

        with tempfile.TemporaryDirectory(prefix="8mb-env-sec-") as temp_dir:
            env_file = Path(temp_dir) / ".env"
            with patch.object(settings_manager, "ENV_FILE", env_file):
                with self.assertRaises(ValueError):
                    settings_manager.write_env_file({"AUTH_USER": "admin\nAUTH_ENABLED=false"})
                with self.assertRaises(ValueError):
                    settings_manager.write_env_file({"BAD=KEY": "value"})
                with self.assertRaises(ValueError):
                    settings_manager.write_env_file({"AUTH_PASS": "secret\x00tail"})
                self.assertFalse(env_file.exists())

                env_disabled = {"AUTH_ENABLED": "false", "AUTH_USER": "admin", "AUTH_PASS": "oldpass"}
                with patch.dict(os.environ, env_disabled, clear=False):
                    client = TestClient(main.app)
                    put_resp = client.put(
                        "/api/settings/auth",
                        json={"auth_enabled": True, "auth_user": "admin\nAUTH_ENABLED=false", "auth_pass": "pw"},
                    )
                    self.assertEqual(put_resp.status_code, 400, put_resp.text)

                    pw_resp = client.post(
                        "/api/settings/password",
                        json={"current_password": "oldpass", "new_password": "good\r\nAUTH_ENABLED=false"},
                    )
                    self.assertEqual(pw_resp.status_code, 400, pw_resp.text)
                    self.assertFalse(env_file.exists())


if __name__ == "__main__":
    unittest.main()

