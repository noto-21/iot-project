"""private env setup preserves unrelated values and never prints credentials."""

# file flow:
# check that private settings stay separate from committed configuration examples.

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dotenv import dotenv_values

from backend.api.setup_demo_access import main


class EnvSetupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / ".env"
        self.fake_module = str(self.root / "backend" / "api" / "setup_demo_access.py")

    def run_setup(self):
        output = io.StringIO()
        with patch("backend.api.setup_demo_access.__file__", self.fake_module):
            with contextlib.redirect_stdout(output):
                main()
        return output.getvalue()

    def test_preserves_private_settings_and_comments(self):
        self.path.write_text(
            "# keep this comment\nSUPABASE_DATABASE_URL='private-test-uri'\nMQTT_PASSWORD='private-test-password'\n"
        )
        output = self.run_setup()
        values = dotenv_values(self.path)
        self.assertEqual(values["SUPABASE_DATABASE_URL"], "private-test-uri")
        self.assertEqual(values["MQTT_PASSWORD"], "private-test-password")
        self.assertIn("# keep this comment", self.path.read_text())
        self.assertEqual(
            len({values[f"IOT_{role}_TOKEN"] for role in ("NOAH", "SAMI", "ADMIN")}), 3
        )
        for value in values.values():
            self.assertNotIn(value, output)

    def test_existing_tokens_are_not_rotated(self):
        self.path.write_text("SUPABASE_DATABASE_URL='private-test-uri'\n")
        self.run_setup()
        before = dotenv_values(self.path)
        self.run_setup()
        self.assertEqual(before, dotenv_values(self.path))

    def test_invalid_existing_token_does_not_modify_file(self):
        original = "SUPABASE_DATABASE_URL='private-test-uri'\nIOT_NOAH_TOKEN='too-short'\n"
        self.path.write_text(original)
        with self.assertRaises(ValueError):
            self.run_setup()
        self.assertEqual(self.path.read_text(), original)
