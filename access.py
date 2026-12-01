"""
Jarvis V2 — Zugriffsschutz fuer den Heimnetz-Betrieb
- IP-Allowlist (z.B. 192.168.8.0/24 + 127.0.0.1)
- Einmalige Anmeldung mit Token aus .env, danach signiertes HttpOnly-Cookie
- Token steht nie in der URL; gilt fuer HTTP und /ws
"""

import hashlib
import hmac
import ipaddress
import os
import time

COOKIE_NAME = "jarvis_session"
COOKIE_MAX_AGE = 30 * 24 * 3600  # 30 Tage


def load_env(path: str) -> dict:
    """Minimaler .env-Parser (KEY=VALUE), keine Ausgabe der Werte."""
    env = {}
    if not os.path.isfile(path):
        return env
    if os.stat(path).st_mode & 0o077:
        raise SystemExit(f"[access] {path} ist fuer andere lesbar — bitte 'chmod 600' setzen")
    with open(path, "r") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def secret_from(env: dict, config: dict, env_key: str, config_key: str) -> str:
    """API-Key bevorzugt aus .env (chmod 600), config.json nur als Rueckfall.

    Der Rueckfall wird mit Namen (nie Wert) gemeldet, damit Klartext-Keys in
    config.json auffallen und dorthin umziehen koennen.
    """
    value = env.get(env_key, "")
    if value:
        return value
    value = config.get(config_key, "")
    if value:
        print(f"[access] WARNUNG: {env_key} kommt aus config.json ({config_key}) — "
              f"bitte nach .env verschieben und aus config.json entfernen", flush=True)
    return value


class AccessGuard:
    def __init__(self, token: str, allowed_networks: list[str]):
        if not token or len(token) < 32:
            raise SystemExit("[access] JARVIS_ACCESS_TOKEN fehlt oder ist kuerzer als 32 Zeichen")
        self._key = hashlib.sha256(token.encode()).digest()
        self._token = token
        self.networks = [ipaddress.ip_network(n) for n in allowed_networks]

    def ip_allowed(self, host: str | None) -> bool:
        try:
            ip = ipaddress.ip_address(host)
        except (ValueError, TypeError):
            return False
        return any(ip in n for n in self.networks)

    def check_token(self, candidate: str) -> bool:
        return hmac.compare_digest(candidate.encode(), self._token.encode())

    def issue_cookie(self) -> str:
        expires = str(int(time.time()) + COOKIE_MAX_AGE)
        sig = hmac.new(self._key, expires.encode(), hashlib.sha256).hexdigest()
        return f"{expires}.{sig}"

    def cookie_valid(self, value: str | None) -> bool:
        if not value or "." not in value:
            return False
        expires, sig = value.split(".", 1)
        if not expires.isdigit() or int(expires) < time.time():
            return False
        expected = hmac.new(self._key, expires.encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(sig, expected)


LOGIN_PAGE = """<!doctype html>
<html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Jarvis Anmeldung</title>
<style>
body{{background:#0a0e14;color:#cfe8ff;font-family:-apple-system,system-ui,sans-serif;
display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0;padding:16px}}
form{{width:100%;max-width:340px;display:flex;flex-direction:column;gap:12px}}
input,button{{font-size:16px;padding:12px;border-radius:8px;border:1px solid #2a4a6a;background:#111a24;color:#cfe8ff}}
button{{background:#1f6feb;border-color:#1f6feb;cursor:pointer}}
.err{{color:#ff7b72;min-height:1.2em}}
</style></head><body>
<form method="post" action="/login" autocomplete="off">
<h1>J.A.R.V.I.S.</h1>
<label for="t">Zugangs-Token</label>
<input id="t" name="token" type="password" required autofocus>
<button type="submit">Anmelden</button>
<div class="err">{error}</div>
</form></body></html>"""
