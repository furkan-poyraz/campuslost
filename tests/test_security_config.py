"""Yayın ortamı güvenlik yapılandırması (SECRET_KEY, DEBUG, çerez ve medya) testleri."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from campuslost.flask_app import create_app
from campuslost.settings import is_weak_secret_key, resolve_secret_key

STRONG_TEST_KEY = "k9X#mP2vQ8nL5wR7zT4bJ6cF3hN1yD0sA9eU2gW4qV"


class SecurityConfigTests(SimpleTestCase):
    def test_debug_defaults_to_false(self):
        with override_settings(TESTING=False):
            with mock.patch.dict(
                os.environ,
                {"DJANGO_SECRET_KEY": STRONG_TEST_KEY},
                clear=True,
            ):
                app = create_app()
        self.assertFalse(app.config["DEBUG"])
        self.assertTrue(app.config["SESSION_COOKIE_SECURE"])
        self.assertTrue(app.config["SESSION_COOKIE_HTTPONLY"])

    def test_production_fails_fast_when_secret_key_missing(self):
        with override_settings(TESTING=False):
            with mock.patch.dict(os.environ, {}, clear=True):
                with self.assertRaises(ImproperlyConfigured):
                    create_app()
                with self.assertRaises(ImproperlyConfigured):
                    resolve_secret_key("DJANGO_SECRET_KEY", debug=False, testing=False)

    def test_production_rejects_weak_and_old_hardcoded_secret_keys(self):
        weak_keys = [
            "short-key",
            "a" * 40,
            "campuslost-dev-secret-key-change-in-production-9f8e7d6c5b4a",
            "django-insecure-some-very-long-generated-key-1234567890",
        ]
        for key in weak_keys:
            with self.subTest(key=key):
                self.assertTrue(is_weak_secret_key(key))
                with override_settings(TESTING=False):
                    with mock.patch.dict(
                        os.environ,
                        {"DJANGO_SECRET_KEY": key},
                        clear=True,
                    ):
                        with self.assertRaises(ImproperlyConfigured):
                            create_app()

    def test_production_serves_media_and_sets_secure_csrf_cookie(self):
        with TemporaryDirectory() as media_root, override_settings(
            TESTING=False, MEDIA_ROOT=media_root
        ):
            media_file = Path(media_root) / "lost_items" / "photo.png"
            media_file.parent.mkdir()
            media_file.write_bytes(b"test image")
            with mock.patch.dict(
                os.environ,
                {"DJANGO_SECRET_KEY": STRONG_TEST_KEY},
                clear=True,
            ):
                app = create_app()
            client = app.test_client()
            media_resp = client.get("/media/lost_items/photo.png")
            self.assertEqual(media_resp.status_code, 200)
            self.assertEqual(media_resp.get_data(), b"test image")
            media_resp.close()
            missing_media_resp = client.get("/media/nonexistent.png")
            self.assertEqual(missing_media_resp.status_code, 404)
            self.assertIn("serve_media", app.view_functions)

            index_resp = client.get("/")
            set_cookies = " ".join(index_resp.headers.getlist("Set-Cookie"))
            self.assertIn("csrftoken=", set_cookies)
            self.assertIn("Secure", set_cookies)

    def test_debug_mode_generates_ephemeral_random_key_and_registers_media_route(self):
        with override_settings(TESTING=False):
            with mock.patch.dict(
                os.environ,
                {"DJANGO_DEBUG": "True"},
                clear=True,
            ):
                first = create_app()
                second = create_app()

        self.assertTrue(first.config["DEBUG"])
        self.assertIn("serve_media", first.view_functions)
        self.assertGreaterEqual(len(first.config["SECRET_KEY"]), 32)
        self.assertNotEqual(first.config["SECRET_KEY"], second.config["SECRET_KEY"])
        self.assertNotEqual(
            first.config["SECRET_KEY"],
            "campuslost-dev-secret-key-change-in-production-9f8e7d6c5b4a",
        )
