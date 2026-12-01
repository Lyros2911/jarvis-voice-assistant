import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_NAME = "." + "env"


class MoveKeysToEnvTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.d, "scripts"))
        shutil.copy(os.path.join(ROOT, "access.py"), self.d)
        shutil.copy(os.path.join(ROOT, "scripts", "move-keys-to-env.py"), os.path.join(self.d, "scripts"))
        self.cfg = os.path.join(self.d, "config.json")
        self.env = os.path.join(self.d, ENV_NAME)

    def tearDown(self):
        shutil.rmtree(self.d)

    def run_script(self):
        return subprocess.run([sys.executable, os.path.join(self.d, "scripts", "move-keys-to-env.py")],
                              capture_output=True, text=True)

    def write(self, cfg, env_text):
        with open(self.cfg, "w") as f:
            json.dump(cfg, f)
        with open(self.env, "w") as f:
            f.write(env_text)
        os.chmod(self.env, 0o600)

    def env_keys(self):
        with open(self.env) as f:
            return dict(l.strip().split("=", 1) for l in f if "=" in l)

    def test_moves_keys_and_never_prints_values(self):
        self.write({"elevenlabs_api_key": "TESTWERT-EINS", "anthropic_api_key": "TESTWERT-ZWEI", "city": "Graz"},
                   "JARVIS_ACCESS_TOKEN=x")
        r = self.run_script()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("TESTWERT-EINS", r.stdout + r.stderr)
        self.assertNotIn("TESTWERT-ZWEI", r.stdout + r.stderr)
        env = self.env_keys()
        self.assertEqual(env["ELEVENLABS_API_KEY"], "TESTWERT-EINS")
        self.assertEqual(env["ANTHROPIC_API_KEY"], "TESTWERT-ZWEI")
        self.assertEqual(env["JARVIS_ACCESS_TOKEN"], "x")
        with open(self.cfg) as f:
            cfg = json.load(f)
        self.assertEqual(cfg, {"city": "Graz"})
        self.assertEqual(os.stat(self.env).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(self.cfg).st_mode & 0o777, 0o600)
        # zweiter Lauf: nichts mehr zu tun, kein Fehler
        self.assertEqual(self.run_script().returncode, 0)

    def test_aborts_on_conflicting_value_and_keeps_config(self):
        self.write({"elevenlabs_api_key": "TESTWERT-NEU"}, "ELEVENLABS_API_KEY=TESTWERT-ALT\n")
        r = self.run_script()
        self.assertEqual(r.returncode, 1)
        self.assertIn("ABBRUCH", r.stdout)
        with open(self.cfg) as f:
            self.assertIn("elevenlabs_api_key", json.load(f))
        self.assertEqual(self.env_keys()["ELEVENLABS_API_KEY"], "TESTWERT-ALT")


if __name__ == "__main__":
    unittest.main()
