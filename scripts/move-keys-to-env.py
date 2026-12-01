#!/usr/bin/env python3
"""Zieht die API-Keys aus config.json in die .env (chmod 600) um.

Gibt nie Werte aus, nur Namen, Laenge und sha256-Praefix.
Ablauf: Wert in .env schreiben -> .env neu lesen und vergleichen -> erst dann
aus config.json entfernen. Kein Backup mit Klartext (Rollback braucht keins:
der Wert steht danach in der .env).

Aufruf (im Projektordner):  python3 scripts/move-keys-to-env.py
"""
import hashlib
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from access import load_env  # noqa: E402

CONFIG = os.path.join(ROOT, "config.json")
ENV = os.path.join(ROOT, ".env")
MOVES = [("elevenlabs_api_key", "ELEVENLABS_API_KEY"), ("anthropic_api_key", "ANTHROPIC_API_KEY")]


def fp(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()[:8]


def main() -> int:
    with open(CONFIG) as f:
        cfg = json.load(f)
    if not os.path.exists(ENV):
        open(ENV, "a").close()
    os.chmod(ENV, 0o600)
    env = load_env(ENV)

    to_append = []
    for cfg_key, env_key in MOVES:
        v = cfg.get(cfg_key, "")
        if not v or v.startswith("YOUR_"):
            print(f"{cfg_key}: nicht in config.json, nichts zu tun")
            continue
        if env.get(env_key):
            if env[env_key] != v:
                print(f"ABBRUCH: {env_key} steht schon in .env mit ANDEREM Wert "
                      f"(env sha256:{fp(env[env_key])}, config sha256:{fp(v)}) — bitte von Hand klaeren")
                return 1
            print(f"{env_key}: steht schon gleich in .env")
        else:
            to_append.append((env_key, v))

    if to_append:
        with open(ENV, "rb") as f:
            data = f.read()
        with open(ENV, "a") as f:
            if data and not data.endswith(b"\n"):
                f.write("\n")
            for env_key, v in to_append:
                f.write(f"{env_key}={v}\n")
        os.chmod(ENV, 0o600)

    env = load_env(ENV)
    for cfg_key, env_key in MOVES:
        v = cfg.get(cfg_key, "")
        if v and not v.startswith("YOUR_"):
            if env.get(env_key) != v:
                print(f"ABBRUCH: {env_key} in .env stimmt nach dem Schreiben nicht — config.json bleibt unveraendert")
                return 1
            print(f"{env_key}: in .env (Laenge {len(v)}, sha256:{fp(v)})")
            del cfg[cfg_key]

    tmp = CONFIG + ".tmp"
    with open(tmp, "w") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, CONFIG)
    print("config.json: API-Keys entfernt. Danach Jarvis neu starten und Keys beim Anbieter rotieren.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
