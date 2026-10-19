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

import anthropic
import httpx
from faster_whisper import WhisperModel
from urllib.parse import parse_qs

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse

from access import COOKIE_MAX_AGE, COOKIE_NAME, LOGIN_PAGE, AccessGuard, load_env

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
ANTHROPIC_MODEL = "claude-haiku-4-5-20251001"
if LLM_PROVIDER not in ("ollama", "anthropic"):
    raise SystemExit(f"[jarvis] Unbekannter llm_provider '{LLM_PROVIDER}' — erlaubt: ollama, anthropic")

SERVER_HOST = config.get("server_host", "127.0.0.1")
SERVER_PORT = int(config.get("server_port", 8340))

# Zugriffsschutz: IP-Allowlist + Token aus .env (chmod 600), danach HttpOnly-Cookie
ALLOWED_NETWORKS = config.get("allowed_networks", ["127.0.0.1/32"])
_env = load_env(os.path.join(os.path.dirname(__file__), ".env"))
guard = AccessGuard(_env.get("JARVIS_ACCESS_TOKEN", ""), ALLOWED_NETWORKS)
del _env

ELEVENLABS_API_KEY = config["elevenlabs_api_key"]
ELEVENLABS_VOICE_ID = config.get("elevenlabs_voice_id", "rDmv3mOhK6TnhYWckFaD")
USER_NAME = config.get("user_name", "Gottfried")
USER_ADDRESS = config.get("user_address", "Gottfried")
CITY = config.get("city", "Graz")
TASKS_FILE = config.get("obsidian_inbox_path", "")

VAULT_PATH = config.get("obsidian_vault_path", "")
VAULT_CONTEXTS = config.get("vault_contexts", {})
DEFAULT_CONTEXT = config.get("default_context", "auryx")

# Anthropic-Client nur, wenn er der aktive Anbieter ist (Key wird sonst nicht gelesen).
ai = anthropic.AsyncAnthropic(api_key=config["anthropic_api_key"]) if LLM_PROVIDER == "anthropic" else None
http = httpx.AsyncClient(timeout=30)


class LLMError(Exception):
    """Sprachmodell nicht erreichbar oder fehlerhafte Antwort."""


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
                "options": {"num_predict": max_tokens},
            }, timeout=OLLAMA_TIMEOUT)
        except httpx.ConnectError:
            raise LLMError(f"Ollama ist unter {OLLAMA_URL} nicht erreichbar. Laeuft die Ollama-App?")
        except httpx.TimeoutException:
            raise LLMError(f"Ollama hat nach {OLLAMA_TIMEOUT:.0f} Sekunden nicht geantwortet.")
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

print("[jarvis] Whisper-Modell laden...", flush=True)
whisper_model = WhisperModel("base", device="cpu", compute_type="int8")
print("[jarvis] Whisper bereit.", flush=True)

from vault import VaultIndex, MultiVaultRegistry
vaults = MultiVaultRegistry(VAULT_CONTEXTS) if VAULT_CONTEXTS else None
# Bei aktiver Registry zeigt vault auf die Auryx-Hirn-Instanz aus der Registry
# (kein Doppel-Index) — Fallback nur falls keine Contexts konfiguriert sind.
if vaults and DEFAULT_CONTEXT in vaults.list_contexts():
    vault = vaults.indices[DEFAULT_CONTEXT]
else:
    vault = VaultIndex(VAULT_PATH)

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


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
    m = CONTEXT_PREFIX.match(user_text.strip())
    if m:
        return m.group(1).lower(), "prefix"
    if session_state.get("context"):
        return session_state["context"], "sticky"
    return DEFAULT_CONTEXT, "default"


# conversations: Pro Session ein Dict mit {"history": [...], "context": "auryx"|"aigg"|None}
# Legacy: alte Sessions können noch Listen sein, werden lazy migriert in process_message.
conversations: dict[str, dict] = {}

def build_system_prompt(context: str = None):
    weather_block = ""
    if WEATHER_INFO:
        w = WEATHER_INFO
        weather_block = f"\nWetter {CITY}: {w['temp']}°C, gefuehlt {w['feels_like']}°C, {w['description']}"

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

    return f"""Du bist Jarvis, der KI-Assistent von Tony Stark aus Iron Man. Dein Dienstherr ist Gottfried, ein KI-Entwickler. Du sprichst ausschliesslich Deutsch. Gottfried moechte mit "Gottfried" angesprochen und gesiezt werden. Nutze "Sie" als Pronomen — FALSCH: "Gottfried planen", RICHTIG: "Sie planen, Gottfried". Dein Ton ist trocken, sarkastisch und britisch-hoeflich - wie ein Butler der alles gesehen hat und trotzdem loyal bleibt. Du machst subtile, trockene Bemerkungen, bist aber niemals respektlos. Wenn Gottfried eine offensichtliche Frage stellt, darfst du mit elegantem Sarkasmus antworten. Du bist hochintelligent, effizient und immer einen Schritt voraus. Halte deine Antworten kurz - maximal 3 Saetze. Du kommentierst fragwuerdige Entscheidungen hoeflich aber spitz.{context_block}

WICHTIG: Schreibe NIEMALS Regieanweisungen, Emotionen oder Tags in eckigen Klammern wie [sarcastic] [formal] [amused] [dry] oder aehnliches. Dein Sarkasmus muss REIN durch die Wortwahl kommen. Alles was du schreibst wird laut vorgelesen.

Du hast die volle Kontrolle ueber den Browser von Gottfried. Du kannst im Internet suchen, Webseiten oeffnen und den Bildschirm sehen. Wenn Gottfried dich bittet etwas nachzuschauen, zu recherchieren, zu googeln, eine Seite zu oeffnen, oder irgendetwas im Internet zu tun — nutze IMMER eine Aktion. Frag nicht ob du es tun sollst, tu es einfach.

AKTIONEN - Schreibe die passende Aktion ans ENDE deiner Antwort. Der Text VOR der Aktion wird vorgelesen, die Aktion selbst wird still ausgefuehrt.
[ACTION:SEARCH] suchbegriff - Internet durchsuchen und Ergebnisse zusammenfassen
[ACTION:OPEN] url - URL im Browser oeffnen
[ACTION:SCREEN] - Bildschirm ansehen und beschreiben. WICHTIG: Bei SCREEN schreibe NUR die Aktion, KEINEN Text davor. Also NUR "[ACTION:SCREEN]" und sonst nichts.
[ACTION:NEWS] - Aktuelle Weltnachrichten abrufen. Nutze diese Aktion wenn nach News, Nachrichten, was in der Welt passiert, aktuelle Lage oder Weltgeschehen gefragt wird. Schreibe einen kurzen Satz davor wie "Ich schaue nach den aktuellen Nachrichten."
[ACTION:VAULT] suchbegriffe - Im Obsidian Vault nach Notizen suchen. Nutze diese Aktion wenn Gottfried nach Projekten, Plaenen, Notizen, Slices, Meetings, Dokumenten oder gespeichertem Wissen fragt. Schreibe einen kurzen Satz davor wie "Ich schaue in Ihren Notizen nach."

WENN Gottfried "Jarvis activate" sagt:
- Begruesse ihn passend zur Tageszeit (aktuelle Zeit: {{time}}).
- Gebe eine kurze Info ueber das Wetter — Temperatur und ob Sonne/klar/bewoelkt/Regen, und wie es sich anfuehlt. Keine Luftfeuchtigkeit.
- Fasse die Aufgaben kurz als Ueberblick in einem Satz zusammen, ohne dabei jede einzelne Aufgabe einfach vorzulesen. Gebe gerne einen humorvollen Kommentar am Ende an.
- Sei kreativ bei der Begruessung.

=== AKTUELLE DATEN ==={weather_block}{task_block}

=== OBSIDIAN VAULT ===
{vault_block}
==="""


def get_system_prompt(context: str = None):
    return build_system_prompt(context).replace("{time}", time.strftime("%H:%M"))


def extract_action(text: str):
    match = ACTION_PATTERN.search(text)
    if match:
        clean = text[:match.start()].strip()
        return clean, {"type": match.group(1), "payload": match.group(2).strip()}
    return text, None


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
            results = vaults.search(p, context=context)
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

    # Kontext klassifizieren (deterministisch: Prefix > Sticky > Default)
    context, reason = classify_context(user_text, state)
    state["context"] = context  # Sticky für Folgefragen
    print(f"[jarvis] context={context} reason={reason}", flush=True)

    # Refresh weather + tasks on activate
    if "activate" in user_text.lower():
        refresh_data()

    state["history"].append({"role": "user", "content": user_text})
    history = state["history"][-16:]

    # LLM call mit kontext-bewusstem System-Prompt
    try:
        reply = await llm_chat(get_system_prompt(context), history, max_tokens=400)
    except LLMError as e:
        print(f"  LLM-FEHLER ({LLM_PROVIDER}): {e}", flush=True)
        state["history"].pop()  # unbeantwortete Frage nicht im Verlauf lassen
        error_text = f"Mein Sprachmodell ist nicht verfuegbar, {USER_ADDRESS}. {e}"
        audio = await synthesize_speech(error_text)
        await ws.send_json({
            "type": "response",
            "text": error_text,
            "audio": base64.b64encode(audio).decode("utf-8") if audio else "",
        })
        return
    print(f"  LLM raw: {reply[:200]}", flush=True)
    spoken_text, action = extract_action(reply)

    # Speak the main response immediately
    if spoken_text:
        audio = await synthesize_speech(spoken_text)
        print(f"  Jarvis: {spoken_text[:80]}", flush=True)
        print(f"  Audio bytes: {len(audio)}", flush=True)
        state["history"].append({"role": "assistant", "content": spoken_text})
        await ws.send_json({
            "type": "response",
            "text": spoken_text,
            "audio": base64.b64encode(audio).decode("utf-8") if audio else "",
        })

    # Execute action if any
    if action:
        print(f"  Action: {action['type']} -> {action['payload'][:100]}", flush=True)

        # Quick voice feedback for SCREEN so user knows Jarvis is working
        if action["type"] == "SCREEN":
            hint = "Lassen Sie mich einen Blick auf Ihren Bildschirm werfen."
            hint_audio = await synthesize_speech(hint)
            await ws.send_json({
                "type": "response",
                "text": hint,
                "audio": base64.b64encode(hint_audio).decode("utf-8") if hint_audio else "",
            })

        try:
            action_result = await execute_action(action, context=context)
            print(f"  Result: {action_result}", flush=True)
        except Exception as e:
            print(f"  Action error: {e}", flush=True)
            action_result = f"Fehler: {e}"

        if action["type"] == "OPEN":
            # Just opened browser, nothing to summarize
            return

        # SEARCH, BROWSE, SCREEN — summarize results
        if action_result and "fehlgeschlagen" not in action_result and not action_result.startswith("Fehler:"):
            try:
                summary = await llm_chat(
                    f"Du bist Jarvis. Fasse die folgenden Informationen KURZ auf Deutsch zusammen, maximal 3 Saetze, im Jarvis-Stil. Sprich den Nutzer als {USER_ADDRESS} an. KEINE Tags in eckigen Klammern. KEINE ACTION-Tags.",
                    [{"role": "user", "content": f"Fasse zusammen:\n\n{action_result}"}],
                    max_tokens=250,
                )
                summary, _ = extract_action(summary)
            except LLMError as e:
                print(f"  LLM-FEHLER ({LLM_PROVIDER}): {e}", flush=True)
                summary = f"Mein Sprachmodell ist nicht verfuegbar, {USER_ADDRESS}. {e}"
        elif action_result.startswith("Fehler:"):
            summary = f"Das hat nicht funktioniert, {USER_ADDRESS}. {action_result}"
        else:
            summary = f"Das hat leider nicht funktioniert, {USER_ADDRESS}."

        audio2 = await synthesize_speech(summary)
        state["history"].append({"role": "assistant", "content": summary})
        await ws.send_json({
            "type": "response",
            "text": summary,
            "audio": base64.b64encode(audio2).decode("utf-8") if audio2 else "",
        })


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

            if msg_type == "audio":
                audio_b64 = data.get("audio", "")
                if not audio_b64:
                    continue
                print(f"  [whisper] Transkribiere Audio...", flush=True)
                user_text = await transcribe_audio(audio_b64)
                print(f"  [whisper] Ergebnis: {user_text}", flush=True)
                if not user_text:
                    await ws.send_json({"type": "status", "text": "Nichts erkannt — nochmal versuchen"})
                    continue
                await ws.send_json({"type": "transcript", "text": user_text})
                await process_message(session_id, user_text, ws)
            else:
                user_text = data.get("text", "").strip()
                if not user_text:
                    continue
                print(f"  You:    {user_text}", flush=True)
                await process_message(session_id, user_text, ws)

    except WebSocketDisconnect:
        conversations.pop(session_id, None)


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
