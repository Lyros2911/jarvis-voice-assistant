import io
import contextlib
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from access import secret_from  # noqa: E402


class SecretFromTest(unittest.TestCase):
    def test_env_wins_over_config(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            v = secret_from({"K": "aus-env"}, {"k": "aus-config"}, "K", "k")
        self.assertEqual(v, "aus-env")
        self.assertEqual(out.getvalue(), "")

    def test_fallback_to_config_warns_without_value(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            v = secret_from({}, {"k": "geheimer-wert-123"}, "K", "k")
        self.assertEqual(v, "geheimer-wert-123")
        self.assertIn("WARNUNG: K kommt aus config.json", out.getvalue())
        self.assertNotIn("geheimer-wert-123", out.getvalue())

    def test_missing_everywhere_is_empty(self):
        self.assertEqual(secret_from({}, {}, "K", "k"), "")

    def test_empty_env_value_falls_back(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(secret_from({"K": ""}, {"k": "x"}, "K", "k"), "x")


if __name__ == "__main__":
    unittest.main()
