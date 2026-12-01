"""
Jarvis V2 — Voice AI Server
FastAPI backend: receives speech text, thinks with Claude Haiku,
speaks with ElevenLabs, controls browser with Playwright.
"""

import asyncio
import base64
import json
import os
import re
import tempfile
import time
import traceback
import uuid
from contextlib import asynccontextmanager

import anthropic
import httpx
from faster_whisper import WhisperModel
from urllib.parse import parse_qs, urlparse

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse

from access import COOKIE_MAX_AGE, COOKIE_NAME, LOGIN_PAGE, AccessGuard, load_env, secret_from

# Load config
CONFIG_PATH = os.path.join(os.path.dirname(__file__), "config.json")
with open(CONFIG_PATH, "r") as f:
    config = json.load(f)

# LLM-Anbieter: "ollama" oder "anthropic". Kein automatischer Fallback —
# gewechselt wird ausschliesslich ueber llm_provider in der config.json.
LLM_PROVIDER = config.get("llm_provider", "anthropic")
OLLAMA_URL = config.get("ollama_url", "http://localhost:11434").rstrip("/")
OLLAMA_MODEL = config.get("ollama_model", "gemma4:e4b")
OLLAMA_TIMEOUT = float(config.get("ollama_timeout", 120))
# Modell bleibt so lange im Speicher; Ollama-Default waeren 5 Minuten (danach ~10 s Kaltstart)
OLLAMA_KEEP_ALIVE = config.get("ollama_keep_alive", "60m")
ANTHROPIC_MODEL = "claude-haiku-4-5-20251001"
if LLM_PROVIDER not in ("ollama", "anthropic"):
    raise SystemExit(f"[jarvis] Unbekannter llm_provider '{LLM_PROVIDER}' — erlaubt: ollama, anthropic")

SERVER_HOST = config.get("server_host", "127.0.0.1")
SERVER_PORT = int(config.get("server_port", 8340))

# Zugriffsschutz: IP-Allowlist + Token aus .env (chmod 600), danach HttpOnly-Cookie
ALLOWED_NETWORKS = config.get("allowed_networks", ["127.0.0.1/32"])
_env = load_env(os.path.join(os.path.dirname(__file__), ".env"))
guard = AccessGuard(_env.get("JARVIS_ACCESS_TOKEN", ""), ALLOWED_NETWORKS)
# API-Keys aus .env (chmod 600); config.json nur noch als Rueckfall mit Warnung
ELEVENLABS_API_KEY = secret_from(_env, config, "ELEVENLABS_API_KEY", "elevenlabs_api_key")
ANTHROPIC_API_KEY = secret_from(_env, config, "ANTHROPIC_API_KEY", "anthropic_api_key") if LLM_PROVIDER == "anthropic" else ""
del _env

ELEVENLABS_VOICE_ID = config.get("elevenlabs_voice_id", "rDmv3mOhK6TnhYWckFaD")
USER_NAME = config.get("user_name", "Gottfried")
USER_ADDRESS = config.get("user_address", "Gottfried")
CITY = config.get("city", "Graz")
TASKS_FILE = config.get("obsidian_inbox_path", "")

VAULT_PATH = config.get("obsidian_vault_path", "")
VAULT_CONTEXTS = config.get("vault_contexts", {})
DEFAULT_CONTEXT = config.get("default_context", "auryx")

# Anthropic-Client nur, wenn er der aktive Anbieter ist (Key wird sonst nicht gelesen).
ai = anthropic.AsyncAnthropic(api_key=ANTHROPIC_API_KEY) if LLM_PROVIDER == "anthropic" else None
http = httpx.AsyncClient(timeout=30)


class LLMError(Exception):
    """Sprachmodell nicht erreichbar oder fehlerhafte Antwort.
    str(e) = technisches Detail (nur Log), user_message = kurzer Satz fuer die Oberflaeche."""

    def __init__(self, detail: str, user_message: str = "Mein Sprachmodell antwortet gerade nicht."):
        super().__init__(detail)
        self.user_message = user_message


async def llm_chat(system: str, messages: list, max_tokens: int, image_png_b64: str = None) -> str:
    """Einziger Weg zum Sprachmodell. Anbieter kommt aus LLM_PROVIDER, kein Fallback."""
    if LLM_PROVIDER == "ollama":
        msgs = ([{"role": "system", "content": system}] if system else []) + [dict(m) for m in messages]
        if image_png_b64:
            msgs[-1]["images"] = [image_png_b64]
        try:
            resp = await http.post(f"{OLLAMA_URL}/api/chat", json={
                "model": OLLAMA_MODEL,
                "messages": msgs,
                "stream": False,
                "think": False,
                "keep_alive": OLLAMA_KEEP_ALIVE,
                "options": {"num_predict": max_tokens},
            }, timeout=OLLAMA_TIMEOUT)
        except httpx.ConnectError:
            raise LLMError(f"Ollama unter {OLLAMA_URL} nicht erreichbar",
                           "Mein Sprachmodell ist nicht erreichbar. Bitte prüfen Sie, ob Ollama läuft.")
        except httpx.TimeoutException:
            raise LLMError(f"Ollama-Timeout nach {OLLAMA_TIMEOUT:.0f} s",
                           "Mein Sprachmodell braucht zu lange. Bitte versuchen Sie es noch einmal.")
        if resp.status_code != 200:
            raise LLMError(f"Ollama meldet Fehler {resp.status_code}: {resp.text[:200]}")
        content = resp.json().get("message", {}).get("content", "").strip()
        if not content:
            raise LLMError(f"Ollama hat eine leere Antwort geliefert (Modell {OLLAMA_MODEL}).")
        return content

    if image_png_b64:
        messages = messages[:-1] + [{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": image_png_b64}},
            {"type": "text", "text": messages[-1]["content"]},
        ]}]
    kwargs = {"system": system} if system else {}
    try:
        response = await ai.messages.create(
            model=ANTHROPIC_MODEL, max_tokens=max_tokens, messages=messages, **kwargs
        )
    except anthropic.APIError as e:
        raise LLMError(f"Anthropic-Fehler: {e}")
    return response.content[0].text


async def llm_stream(system: str, messages: list, max_tokens: int):
    """Wie llm_chat, liefert die Antwort aber stueckweise (Text-Deltas), sobald sie entsteht."""
    if LLM_PROVIDER == "ollama":
        msgs = ([{"role": "system", "content": system}] if system else []) + [dict(m) for m in messages]
        got_text = False
        try:
            async with http.stream("POST", f"{OLLAMA_URL}/api/chat", json={
                "model": OLLAMA_MODEL,
                "messages": msgs,
                "stream": True,
                "think": False,
                "keep_alive": OLLAMA_KEEP_ALIVE,
                "options": {"num_predict": max_tokens},
            }, timeout=OLLAMA_TIMEOUT) as resp:
                if resp.status_code != 200:
                    body = (await resp.aread()).decode("utf-8", "replace")
                    raise LLMError(f"Ollama meldet Fehler {resp.status_code}: {body[:200]}")
                async for line in resp.aiter_lines():
                    if not line.strip():
                        continue
                    chunk = json.loads(line)
                    if chunk.get("error"):
                        raise LLMError(f"Ollama-Fehler im Stream: {chunk['error'][:200]}")
                    delta = chunk.get("message", {}).get("content", "")
                    if delta:
                        got_text = got_text or bool(delta.strip())
                        yield delta
                    if chunk.get("done"):
                        print(f"  [ollama] prompt {chunk.get('prompt_eval_count', 0)} Tok in "
                              f"{chunk.get('prompt_eval_duration', 0) / 1e9:.1f} s, "
                              f"Antwort {chunk.get('eval_count', 0)} Tok in "
                              f"{chunk.get('eval_duration', 0) / 1e9:.1f} s", flush=True)
        except httpx.ConnectError:
            raise LLMError(f"Ollama unter {OLLAMA_URL} nicht erreichbar",
                           "Mein Sprachmodell ist nicht erreichbar. Bitte prüfen Sie, ob Ollama läuft.")
        except httpx.TimeoutException:
            raise LLMError(f"Ollama-Timeout nach {OLLAMA_TIMEOUT:.0f} s",
                           "Mein Sprachmodell braucht zu lange. Bitte versuchen Sie es noch einmal.")
        if not got_text:
            raise LLMError(f"Ollama hat eine leere Antwort geliefert (Modell {OLLAMA_MODEL}).")
        return

    kwargs = {"system": system} if system else {}
    try:
        async with ai.messages.stream(
            model=ANTHROPIC_MODEL, max_tokens=max_tokens, messages=messages, **kwargs
        ) as stream:
            async for delta in stream.text_stream:
                yield delta
    except anthropic.APIError as e:
        raise LLMError(f"Anthropic-Fehler: {e}")

async def warm_up():
    """Laedt das Modell und rechnet den Systemprompt des Default-Kontexts einmal vor.
    Die erste echte Anfrage findet ihn dann im Prompt-Cache, statt ihn kalt zu verarbeiten."""
    if LLM_PROVIDER != "ollama":
        return
    t0 = time.perf_counter()
    try:
        resp = await http.post(f"{OLLAMA_URL}/api/chat", json={
            "model": OLLAMA_MODEL,
            "messages": [{"role": "system", "content": get_system_prompt(DEFAULT_CONTEXT)}],
            "stream": False,
            "think": False,
            "keep_alive": OLLAMA_KEEP_ALIVE,
            "options": {"num_predict": 1},
        }, timeout=OLLAMA_TIMEOUT)
        data = resp.json() if resp.status_code == 200 else {}
        print(f"[jarvis] Vorwaermen: HTTP {resp.status_code}, prompt {data.get('prompt_eval_count', 0)} Tok in "
              f"{data.get('prompt_eval_duration', 0) / 1e9:.1f} s, gesamt {time.perf_counter() - t0:.1f} s", flush=True)
    except (httpx.HTTPError, ValueError) as e:
        # Kein Abbruch: ohne Vorwaermen ist nur die erste Antwort langsamer
        print(f"[jarvis] Vorwaermen fehlgeschlagen: {type(e).__name__}: {e}", flush=True)


@asynccontextmanager
async def lifespan(app):
    task = asyncio.create_task(warm_up())
    yield
    task.cancel()


print("[jarvis] Whisper-Modell laden...", flush=True)
whisper_model = WhisperModel("base", device="cpu", compute_type="int8")
print("[jarvis] Whisper bereit.", flush=True)

from vault import VaultIndex, MultiVaultRegistry
vaults = MultiVaultRegistry(VAULT_CONTEXTS) if VAULT_CONTEXTS else None
# Bei aktiver Registry zeigt vault auf die Auryx-Hirn-Instanz aus der Registry
# (kein Doppel-Index) — Fallback nur falls keine Contexts konfiguriert sind.
if vaults and DEFAULT_CONTEXT in vaults.list_contexts():
    vault = vaults.indices[DEFAULT_CONTEXT]
elif vaults:
    # Registry aktiv, aber Default-Kontext fehlt: kein ungefilterter Legacy-Vault als Hintertuer
    vault = VaultIndex("")
else:
    vault = VaultIndex(VAULT_PATH)

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)


@app.middleware("http")
async def access_control(request: Request, call_next):
    client = request.client.host if request.client else None
    if not guard.ip_allowed(client):
        print(f"[access] HTTP abgelehnt (IP {client}): {request.url.path}", flush=True)
        return PlainTextResponse("Forbidden", status_code=403)
    if request.url.path == "/login" or guard.cookie_valid(request.cookies.get(COOKIE_NAME)):
        return await call_next(request)
    if request.method == "GET" and request.url.path == "/":
        return RedirectResponse("/login", status_code=303)
    return PlainTextResponse("Unauthorized", status_code=401)


@app.get("/login")
async def login_form():
    return HTMLResponse(LOGIN_PAGE.format(error=""))


@app.post("/login")
async def login(request: Request):
    body = await request.body()
    if len(body) > 4096:
        return PlainTextResponse("Payload too large", status_code=413)
    token = parse_qs(body.decode("utf-8", "replace")).get("token", [""])[0]
    if not guard.check_token(token):
        print(f"[access] Anmeldung fehlgeschlagen von {request.client.host}", flush=True)
        await asyncio.sleep(1)
        return HTMLResponse(LOGIN_PAGE.format(error="Token falsch."), status_code=401)
    print(f"[access] Anmeldung erfolgreich von {request.client.host}", flush=True)
    resp = RedirectResponse("/", status_code=303)
    resp.set_cookie(COOKIE_NAME, guard.issue_cookie(), max_age=COOKIE_MAX_AGE,
                    httponly=True, samesite="strict", path="/")
    return resp

import browser_tools
import screen_capture


def get_weather_sync():
    """Fetch raw weather data at startup."""
    try:
        with httpx.Client(timeout=5) as client:
            resp = client.get(f"https://wttr.in/{CITY}?format=j1", headers={"User-Agent": "curl"})
            data = resp.json()
        c = data["current_condition"][0]
        return {
            "temp": c["temp_C"],
            "feels_like": c["FeelsLikeC"],
            "description": c["weatherDesc"][0]["value"],
            "humidity": c["humidity"],
            "wind_kmh": c["windspeedKmph"],
        }
    except:
        return None


def get_tasks_sync():
    """Read open tasks from Obsidian (sync)."""
    if not TASKS_FILE:
        return []
    try:
        tasks_path = os.path.join(TASKS_FILE, "Tasks.md")
        with open(tasks_path, "r", encoding="utf-8") as f:
            lines = f.readlines()
        return [l.strip().replace("- [ ]", "").strip() for l in lines if l.strip().startswith("- [ ]")]
    except:
        return []


def refresh_data():
    """Refresh weather and tasks."""
    global WEATHER_INFO, TASKS_INFO
    WEATHER_INFO = get_weather_sync()
    TASKS_INFO = get_tasks_sync()
    print(f"[jarvis] Wetter: {WEATHER_INFO}", flush=True)
    print(f"[jarvis] Tasks: {len(TASKS_INFO)} geladen", flush=True)

WEATHER_INFO = ""
TASKS_INFO = []
refresh_data()

# Action parsing
ACTION_PATTERN = re.compile(r'\[ACTION:(\w+)\]\s*(.*?)$', re.DOTALL | re.MULTILINE)

# Context routing: Voice/Text-Prefix wie "Auryx, ..." oder "AIGG: ..." oder "Auryx ..."
CONTEXT_PREFIX = re.compile(r'^(auryx|aigg)\s*[,:]?\s+', re.IGNORECASE)


def classify_context(user_text: str, session_state: dict) -> tuple[str, str]:
    """
    Wählt aktiven Vault-Kontext deterministisch.

    Reihenfolge:
      1. Voice/Text-Prefix ("Auryx, ..." / "AIGG: ...")
      2. Sticky-Session-Kontext aus session_state["context"]
      3. DEFAULT_CONTEXT (Fallback)

    Wichtig: Diese Funktion entscheidet nur den Kontext.
    Der Datenzugriff läuft ausschließlich über MultiVaultRegistry,
    die pro Kontext genau einen erlaubten Vault-Root-Pfad kennt.

    Returns: (context, reason) — reason in {"prefix", "sticky", "default"}
    """
    known = vaults.list_contexts() if vaults else []
    m = CONTEXT_PREFIX.match(user_text.strip())
    if m and m.group(1).lower() in known:
        return m.group(1).lower(), "prefix"
    if session_state.get("context") in known:
        return session_state["context"], "sticky"
    return DEFAULT_CONTEXT, "default"


# conversations: Pro Session ein Dict mit {"history": [...], "context": "auryx"|"aigg"|None}
# Legacy: alte Sessions können noch Listen sein, werden lazy migriert in process_message.
conversations: dict[str, dict] = {}

def build_system_prompt(context: str = None):
    # Bewusst ohne Uhrzeit/Wetter: der Systemprompt muss zwischen Anfragen identisch bleiben,
    # sonst verwirft Ollama den Prompt-Cache und rechnet alles neu. Beides haengt an der Nachricht.
    task_block = ""
    if TASKS_INFO:
        task_block = f"\nOffene Aufgaben ({len(TASKS_INFO)}): " + ", ".join(TASKS_INFO[:5])

    # Kontext-Block: explizit, mit harter Read-Only-Garantie
    if vaults and context and context in vaults.list_contexts():
        vault_block = vaults.get_overview(context)
        context_block = (
            f"\n\nAktiver Vault-Kontext: {context} ({vaults.labels.get(context, context)})\n"
            f"Andere Vault-Kontexte sind technisch nicht zugreifbar.\n"
            f"Du darfst in dieser Phase KEINE Notizen, Tasks oder Daily Notes schreiben — nur lesen."
        )
    else:
        # Legacy-Fallback: einzelner Vault
        vault_block = vault.get_overview()
        context_block = ""

    return f"""Du bist Jarvis, der KI-Assistent von Tony Stark aus Iron Man. Dein Dienstherr ist Gottfried, ein KI-Entwickler. Du sprichst ausschliesslich Deutsch. Gottfried moechte mit "Gottfried" angesprochen und gesiezt werden. Nutze "Sie" als Pronomen — FALSCH: "Gottfried planen", RICHTIG: "Sie planen, Gottfried". Dein Ton ist trocken, sarkastisch und britisch-hoeflich - wie ein Butler der alles gesehen hat und trotzdem loyal bleibt. Du machst subtile, trockene Bemerkungen, bist aber niemals respektlos. Wenn Gottfried eine offensichtliche Frage stellt, darfst du mit elegantem Sarkasmus antworten. Du bist hochintelligent, effizient und immer einen Schritt voraus. Antworte standardmaessig in hoechstens 2 kurzen Saetzen; ausfuehrlicher nur, wenn Gottfried ausdruecklich Details verlangt. Du kommentierst fragwuerdige Entscheidungen hoeflich aber spitz.{context_block}

WICHTIG: Schreibe NIEMALS Regieanweisungen, Emotionen oder Tags in eckigen Klammern wie [sarcastic] [formal] [amused] [dry] oder aehnliches. Dein Sarkasmus muss REIN durch die Wortwahl kommen. Alles was du schreibst wird laut vorgelesen.

Du hast die volle Kontrolle ueber den Browser von Gottfried. Du kannst im Internet suchen, Webseiten oeffnen und den Bildschirm sehen. Wenn Gottfried dich bittet etwas nachzuschauen, zu recherchieren, zu googeln, eine Seite zu oeffnen, oder irgendetwas im Internet zu tun — nutze IMMER eine Aktion. Frag nicht ob du es tun sollst, tu es einfach.

AKTIONEN - Schreibe die passende Aktion ans ENDE deiner Antwort. Der Text VOR der Aktion wird vorgelesen, die Aktion selbst wird still ausgefuehrt.
[ACTION:SEARCH] suchbegriff - Internet durchsuchen und Ergebnisse zusammenfassen
[ACTION:OPEN] url - URL im Browser oeffnen
[ACTION:SCREEN] - Bildschirm ansehen und beschreiben. WICHTIG: Bei SCREEN schreibe NUR die Aktion, KEINEN Text davor. Also NUR "[ACTION:SCREEN]" und sonst nichts.
[ACTION:NEWS] - Aktuelle Weltnachrichten abrufen. Nutze diese Aktion wenn nach News, Nachrichten, was in der Welt passiert, aktuelle Lage oder Weltgeschehen gefragt wird. Schreibe einen kurzen Satz davor wie "Ich schaue nach den aktuellen Nachrichten."
[ACTION:VAULT] suchbegriffe - Im Obsidian Vault nach Notizen suchen. Nutze diese Aktion wenn Gottfried nach Projekten, Plaenen, Notizen, Slices, Meetings, Dokumenten oder gespeichertem Wissen fragt. Schreibe einen kurzen Satz davor wie "Ich schaue in Ihren Notizen nach."

WENN Gottfried "Jarvis activate" sagt:
- Begruesse ihn passend zur Tageszeit. Uhrzeit und Wetter stehen jeweils am Ende seiner Nachricht als [Uhrzeit …, Wetter …].
- Nenne kurz Temperatur und ob Sonne/klar/bewoelkt/Regen. Keine Luftfeuchtigkeit.
- Fasse die Aufgaben in einem Halbsatz zusammen, ohne sie einzeln vorzulesen.
- Auch die Begruessung hat hoechstens 2 Saetze. Keine Aktion.

=== AKTUELLE DATEN ==={task_block}

=== OBSIDIAN VAULT ===
{vault_block}
===

ANTWORTREGEL: Hoechstens 2 kurze Saetze, ausser Gottfried verlangt ausdruecklich Details."""


def get_system_prompt(context: str = None):
    return build_system_prompt(context)


def message_context() -> str:
    """Uhrzeit + Wetter fuer die aktuelle Nachricht (statt im Systemprompt, wegen Prompt-Cache)."""
    parts = [f"Uhrzeit {time.strftime('%H:%M')}"]
    if WEATHER_INFO:
        w = WEATHER_INFO
        parts.append(f"Wetter {CITY} {w['temp']}°C, gefuehlt {w['feels_like']}°C, {w['description']}")
    return "[" + ", ".join(parts) + "]"


def extract_action(text: str):
    match = ACTION_PATTERN.search(text)
    if match:
        clean = text[:match.start()].strip()
        return clean, {"type": match.group(1), "payload": match.group(2).strip()}
    return text, None


# Jede Aktion braucht eine Bestaetigung in der UI. Nicht gelistete Typen werden verworfen.
ACTION_LABELS = {
    "SEARCH": "Im Internet suchen nach: {p}",
    "BROWSE": "Webseite aufrufen und lesen: {p}",
    "OPEN": "Im Browser öffnen: {p}",
    "SCREEN": "Ein Bildschirmfoto des Macs aufnehmen und auswerten",
    "NEWS": "Aktuelle Nachrichten abrufen",
    "VAULT": "In den Notizen suchen nach: {p}",
}
ACTION_TTL = 300  # Sekunden, danach verfaellt ein Vorschlag


ACTION_PAYLOAD_MAX = 200


def normalize_action(action: dict) -> dict | None:
    """Gezeigt wird exakt, was ausgefuehrt wird: eine Zeile, ohne Steuerzeichen, nicht gekuerzt.
    Zu lange Payloads und Nicht-http(s)-URLs werden verworfen (None)."""
    if action["type"] not in ACTION_LABELS:
        return None
    raw = action["payload"].strip()
    first = raw.splitlines()[0] if raw else ""  # splitlines kennt auch Unicode-Zeilentrenner
    payload = " ".join("".join(ch for ch in first if ch.isprintable()).split())
    if len(payload) > ACTION_PAYLOAD_MAX:
        return None
    if action["type"] in ("OPEN", "BROWSE"):
        u = urlparse(payload)
        if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password:
            return None
    return {"type": action["type"], "payload": payload}


def describe_action(action: dict) -> str:
    text = ACTION_LABELS[action["type"]].format(p=action["payload"] or "—")
    if action["type"] in ("OPEN", "BROWSE"):
        text += f" (Server: {urlparse(action['payload']).hostname})"
    return text


async def say(ws: WebSocket, text: str, kind: str = "response", cont: bool = False):
    """Text (+ Sprachausgabe) an die UI. kind='error' wird dort als Fehlerzeile angezeigt.
    cont=True: Fortsetzung derselben Antwort (Streaming), die UI haengt an die letzte Zeile an.
    Der Text geht sofort raus, das Audio als eigene Nachricht danach — die Sprachsynthese
    verzoegert so nicht mehr die Anzeige."""
    await ws.send_json({"type": "response", "kind": kind, "text": text, "cont": cont})
    audio = await synthesize_speech(text)
    await ws.send_json({"type": "audio", "audio": base64.b64encode(audio).decode("utf-8") if audio else ""})


async def synthesize_speech(text: str) -> bytes:
    if not text.strip():
        return b""

    # Split long text into chunks at sentence boundaries to avoid ElevenLabs cutoff
    chunks = []
    if len(text) > 250:
        sentences = re.split(r'(?<=[.!?])\s+', text)
        current = ""
        for s in sentences:
            if len(current) + len(s) > 250 and current:
                chunks.append(current.strip())
                current = s
            else:
                current = (current + " " + s).strip()
        if current:
            chunks.append(current.strip())
    else:
        chunks = [text]

    audio_parts = []
    for chunk in chunks:
        url = f"https://api.elevenlabs.io/v1/text-to-speech/{ELEVENLABS_VOICE_ID}"
        try:
            resp = await http.post(url, headers={
                "xi-api-key": ELEVENLABS_API_KEY,
                "Content-Type": "application/json",
                "Accept": "audio/mpeg",
            }, json={
                "text": chunk,
                "model_id": "eleven_turbo_v2_5",
                "voice_settings": {"stability": 0.5, "similarity_boost": 0.85},
            })
            print(f"  TTS chunk status: {resp.status_code}, size: {len(resp.content)}", flush=True)
            if resp.status_code == 200:
                audio_parts.append(resp.content)
            else:
                print(f"  TTS error body: {resp.text[:200]}", flush=True)
        except Exception as e:
            print(f"  TTS EXCEPTION: {e}", flush=True)

    return b"".join(audio_parts)


async def execute_action(action: dict, context: str = None) -> str:
    t = action["type"]
    p = action["payload"]

    if t == "SEARCH":
        result = await browser_tools.search_and_read(p)
        if "error" not in result:
            return f"Seite: {result.get('title', '')}\nURL: {result.get('url', '')}\n\n{result.get('content', '')[:2000]}"
        return f"Suche fehlgeschlagen: {result.get('error', '')}"

    elif t == "BROWSE":
        result = await browser_tools.visit(p)
        if "error" not in result:
            return f"Seite: {result.get('title', '')}\n\n{result.get('content', '')[:2000]}"
        return f"Seite nicht erreichbar: {result.get('error', '')}"

    elif t == "OPEN":
        await browser_tools.open_url(p)
        return f"Geoeffnet: {p}"

    elif t == "SCREEN":
        return await screen_capture.describe_screen(llm_chat)

    elif t == "NEWS":
        result = await browser_tools.fetch_news()
        return result

    elif t == "VAULT":
        # Strenge Pfad-Isolation: vaults.search() ist hart an den aktiven Kontext gebunden.
        # Es gibt keinen Codepfad, der den anderen Vault sehen kann.
        if vaults and context and context in vaults.list_contexts():
            # Klein halten: jeder Zeichenblock muss auf der CPU erst verarbeitet werden (~3 Zeichen/Token)
            results = vaults.search(p, context=context, max_results=3, max_chars=2500)
        else:
            # Legacy-Fallback
            results = vault.search(p)
        if not results:
            return "Keine passenden Notizen gefunden."
        parts = []
        for r in results:
            parts.append(f"=== {r['title']} ({r['path']}) ===\n{r['content']}")
        return "\n\n".join(parts)

    return ""


HISTORY_MAX = 20   # Nachrichten; darueber wird in einem Block gekuerzt
HISTORY_KEEP = 8   # so viele bleiben nach dem Kuerzen stehen


def trim_history(history: list):
    """Kuerzt in Bloecken statt gleitend: zwischen zwei Kuerzungen bleibt der Verlauf ein
    stabiles Praefix (Prompt-Cache greift), nur beim Kuerzen wird einmal alles neu gerechnet."""
    if len(history) <= HISTORY_MAX:
        return
    del history[:-HISTORY_KEEP]
    while history and history[0]["role"] != "user":
        history.pop(0)


SENTENCE_END = re.compile(r'[.!?…](?=\s)')
REPLY_MAX_TOKENS = 200  # 2 Saetze + evtl. Aktionszeile; frueher 400


async def stream_reply(ws: WebSocket, system: str, history: list) -> tuple[str, str]:
    """Streamt die Antwort Satz fuer Satz in die UI (jeder Satz sofort mit eigener Sprachausgabe).
    Alles ab dem ersten '[' wird zurueckgehalten, damit eine [ACTION:…]-Zeile nie vorgelesen wird.
    Gibt (Rohantwort, gesprochener Text) zurueck."""
    queue: asyncio.Queue = asyncio.Queue()

    async def speaker():
        first = True
        while (sentence := await queue.get()) is not None:
            await say(ws, sentence, cont=not first)
            first = False

    speaker_task = asyncio.create_task(speaker())
    buf, emitted, spoken = "", 0, []

    def flush(upto: int):
        nonlocal emitted
        sentence = buf[emitted:upto].strip()
        emitted = upto
        if sentence:
            spoken.append(sentence)
            queue.put_nowait(sentence)

    try:
        async for delta in llm_stream(system, history, max_tokens=REPLY_MAX_TOKENS):
            buf += delta
            safe_end = buf.find("[", emitted)
            safe_end = len(buf) if safe_end == -1 else safe_end
            for m in SENTENCE_END.finditer(buf, emitted, safe_end):
                flush(m.end())
        match = ACTION_PATTERN.search(buf)
        flush(match.start() if match else len(buf))
    finally:
        queue.put_nowait(None)
        await speaker_task
    return buf, " ".join(spoken)


async def process_message(session_id: str, user_text: str, ws: WebSocket):
    """Process message and send responses via WebSocket."""
    # Session-State: Dict {"history": [...], "context": "auryx"|"aigg"|None}
    # Lazy-Migration falls bestehende Session noch als Liste vorliegt.
    if session_id not in conversations:
        conversations[session_id] = {"history": [], "context": None}
    elif isinstance(conversations[session_id], list):
        conversations[session_id] = {
            "history": conversations[session_id],
            "context": None,
        }

    state = conversations[session_id]
    if state.pop("pending", None):
        print("  Offener Aktionsvorschlag verworfen (neue Nachricht)", flush=True)

    # Kontext klassifizieren (deterministisch: Prefix > Sticky > Default)
    context, reason = classify_context(user_text, state)
    state["context"] = context  # Sticky für Folgefragen
    print(f"[jarvis] context={context} reason={reason}", flush=True)

    # Refresh weather + tasks on activate
    if "activate" in user_text.lower():
        refresh_data()

    # Uhrzeit/Wetter haengen an der Nachricht und bleiben so im Verlauf: der Verlauf ist dann
    # Anfrage fuer Anfrage ein stabiles Praefix und Ollama rechnet nur die neue Nachricht.
    state["history"].append({"role": "user", "content": f"{user_text}\n\n{message_context()}"})
    trim_history(state["history"])

    try:
        reply, spoken_text = await stream_reply(ws, get_system_prompt(context), state["history"])
    except LLMError as e:
        print(f"  LLM-FEHLER ({LLM_PROVIDER}): {e}", flush=True)
        state["history"].pop()  # unbeantwortete Frage nicht im Verlauf lassen
        await say(ws, e.user_message, kind="error")
        return
    print(f"  LLM raw: {reply[:200]}", flush=True)
    _, action = extract_action(reply)
    if spoken_text:
        print(f"  Jarvis: {spoken_text[:80]}", flush=True)
        state["history"].append({"role": "assistant", "content": spoken_text})

    # Aktionen nie automatisch: erst anzeigen, Ausfuehrung erst nach Bestaetigung in der UI
    if action:
        raw_type = action["type"]
        action = normalize_action(action)
        if not action:
            print(f"  Aktion verworfen (unbekannt oder ungueltige Payload): {raw_type}", flush=True)
            return
        pending = {"id": uuid.uuid4().hex, "action": action, "context": context, "created": time.time()}
        state["pending"] = pending
        print(f"  Aktion wartet auf Bestaetigung: {action['type']} -> {action['payload'][:100]}", flush=True)
        await ws.send_json({"type": "confirm", "id": pending["id"], "text": describe_action(action)})


async def run_confirmed_action(session_id: str, action_id: str, approved: bool, ws: WebSocket):
    """Fuehrt eine vorgeschlagene Aktion aus — nur wenn ID passt, nicht abgelaufen, und bestaetigt."""
    state = conversations.get(session_id) or {}
    pending = state.get("pending")
    if not pending or pending["id"] != action_id or time.time() - pending["created"] > ACTION_TTL:
        state.pop("pending", None)
        await say(ws, "Diese Aktion ist nicht mehr aktuell.", kind="error")
        return
    state.pop("pending")
    action, context = pending["action"], pending["context"]
    if not approved:
        print(f"  Aktion abgelehnt: {action['type']}", flush=True)
        await ws.send_json({"type": "status", "text": "Aktion abgebrochen."})
        return
    print(f"  Aktion bestaetigt: {action['type']} -> {action['payload'][:100]}", flush=True)

    try:
        action_result = await execute_action(action, context=context)
        print(f"  Result: {action_result[:300]}", flush=True)
    except Exception:
        print("  Action error:\n" + traceback.format_exc(), flush=True)
        await say(ws, f"Das hat leider nicht funktioniert, {USER_ADDRESS}.", kind="error")
        return

    if action["type"] == "OPEN":
        # Just opened browser, nothing to summarize
        return

    # SEARCH, BROWSE, SCREEN, NEWS, VAULT — summarize results
    if not action_result or "fehlgeschlagen" in action_result or "nicht erreichbar" in action_result:
        await say(ws, f"Das hat leider nicht funktioniert, {USER_ADDRESS}.", kind="error")
        return
    try:
        summary = await llm_chat(
            f"Du bist Jarvis. Fasse die folgenden Informationen KURZ auf Deutsch zusammen, maximal 2 Saetze, im Jarvis-Stil. Sprich den Nutzer als {USER_ADDRESS} an. KEINE Tags in eckigen Klammern. KEINE ACTION-Tags.",
            [{"role": "user", "content": f"Fasse zusammen:\n\n{action_result}"}],
            max_tokens=250,
        )
        summary, _ = extract_action(summary)  # Folge-Aktionen aus Zusammenfassungen werden nie ausgefuehrt
    except LLMError as e:
        print(f"  LLM-FEHLER ({LLM_PROVIDER}): {e}", flush=True)
        await say(ws, e.user_message, kind="error")
        return
    state.setdefault("history", []).append({"role": "assistant", "content": summary})
    await say(ws, summary)


async def transcribe_audio(audio_base64: str) -> str:
    """Transcribe base64 audio with local Whisper."""
    audio_bytes = base64.b64decode(audio_base64)
    with tempfile.NamedTemporaryFile(suffix=".webm", delete=False) as f:
        f.write(audio_bytes)
        tmp_path = f.name
    try:
        loop = asyncio.get_event_loop()
        segments, _ = await loop.run_in_executor(
            None, lambda: whisper_model.transcribe(tmp_path, language="de")
        )
        text = " ".join(s.text.strip() for s in segments).strip()
        return text
    finally:
        os.unlink(tmp_path)


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    # Gleiche Regeln wie HTTP + Origin-Pruefung gegen Cross-Site-WebSocket-Zugriffe
    client = ws.client.host if ws.client else None
    host = ws.headers.get("host", "")
    origin = ws.headers.get("origin", "")
    if not guard.ip_allowed(client):
        reason = "IP"
    elif not guard.cookie_valid(ws.cookies.get(COOKIE_NAME)):
        reason = "Cookie"
    elif origin not in (f"http://{host}", f"https://{host}"):
        reason = "Origin"
    else:
        reason = None
    if reason:
        print(f"[access] WebSocket abgelehnt ({reason}) von {client}", flush=True)
        await ws.close(code=1008)
        return
    await ws.accept()
    session_id = str(id(ws))
    print(f"[jarvis] Client connected", flush=True)

    try:
        while True:
            data = await ws.receive_json()
            msg_type = data.get("type", "text")
            try:
                await handle_ws_message(session_id, msg_type, data, ws)
            except WebSocketDisconnect:
                raise
            except Exception:
                # Details nur ins Log, in der UI ein kurzer Satz
                print("[jarvis] Unerwarteter Fehler:\n" + traceback.format_exc(), flush=True)
                await say(ws, "Da ist etwas schiefgelaufen. Bitte versuchen Sie es noch einmal.", kind="error")

    except WebSocketDisconnect:
        conversations.pop(session_id, None)


async def handle_ws_message(session_id: str, msg_type: str, data: dict, ws: WebSocket):
    if msg_type == "confirm":
        await run_confirmed_action(session_id, str(data.get("id", "")), data.get("approve") is True, ws)
    elif msg_type == "audio":
        audio_b64 = data.get("audio", "")
        if not audio_b64:
            return
        print(f"  [whisper] Transkribiere Audio...", flush=True)
        user_text = await transcribe_audio(audio_b64)
        print(f"  [whisper] Ergebnis: {user_text}", flush=True)
        if not user_text:
            await ws.send_json({"type": "status", "text": "Nichts erkannt — nochmal versuchen"})
            return
        await ws.send_json({"type": "transcript", "text": user_text})
        await process_message(session_id, user_text, ws)
        await ws.send_json({"type": "done"})
    else:
        user_text = data.get("text", "").strip()
        if not user_text:
            return
        print(f"  You:    {user_text}", flush=True)
        await process_message(session_id, user_text, ws)
        await ws.send_json({"type": "done"})


app.mount("/static", StaticFiles(directory=os.path.join(os.path.dirname(__file__), "frontend")), name="static")


@app.get("/")
async def serve_index():
    return FileResponse(os.path.join(os.path.dirname(__file__), "frontend", "index.html"))


if __name__ == "__main__":
    import uvicorn
    print("=" * 50, flush=True)
    print("  J.A.R.V.I.S. V2 Server", flush=True)
    print(f"  http://{SERVER_HOST}:{SERVER_PORT}", flush=True)
    print(f"  LLM: {LLM_PROVIDER}" + (f" ({OLLAMA_MODEL} @ {OLLAMA_URL})" if LLM_PROVIDER == "ollama" else f" ({ANTHROPIC_MODEL})"), flush=True)
    print("=" * 50, flush=True)
    # access_log aus: uvicorn wuerde Query-Strings (und damit versehentlich mitgeschickte Tokens)
    # protokollieren. Sicherheitsrelevante Ereignisse loggt access_control mit [access].
    uvicorn.run(app, host=SERVER_HOST, port=SERVER_PORT, access_log=False)
