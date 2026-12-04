#!/bin/bash
# Jarvis — Launch Session (macOS)
# Starts server, opens Chrome with Jarvis UI + configured URLs, plays YouTube

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
CONFIG_PATH="$PROJECT_DIR/config.json"
VENV_PYTHON="$PROJECT_DIR/.venv/bin/python"

# Read config
YOUTUBE_URL=$(jq -r '.youtube_track // empty' "$CONFIG_PATH")
BROWSER_URLS=$(jq -r '.browser_urls[]? // empty' "$CONFIG_PATH" 2>/dev/null)
JARVIS_URL="http://$(jq -r '.server_host // "127.0.0.1"' "$CONFIG_PATH"):$(jq -r '.server_port // 8340' "$CONFIG_PATH")"

# 1. Start server in background — nur wenn er nicht schon laeuft (z. B. als LaunchAgent cloud.auryx.jarvis)
cd "$PROJECT_DIR"
if curl -s -o /dev/null "$JARVIS_URL"; then
    echo "[jarvis] Server laeuft bereits ($JARVIS_URL)"
else
    $VENV_PYTHON server.py &
    SERVER_PID=$!
    echo "[jarvis] Server started (PID $SERVER_PID)"
fi

# 2. Wait for server to be ready
for i in $(seq 1 15); do
    if curl -s "$JARVIS_URL" > /dev/null 2>&1; then
        break
    fi
    sleep 1
done

# 3. Open Chrome with Jarvis UI
open -a "Google Chrome" "$JARVIS_URL"

# 4. Open configured URLs
if [ -n "$BROWSER_URLS" ]; then
    for url in $BROWSER_URLS; do
        sleep 0.5
        open -a "Google Chrome" "$url"
    done
fi

# 5. Open YouTube
if [ -n "$YOUTUBE_URL" ]; then
    open "$YOUTUBE_URL"
fi

# 6. Open VS Code if configured
CODE_APPS=$(jq -r '.apps[]? // empty' "$CONFIG_PATH" 2>/dev/null | grep -i vscode)
if [ -n "$CODE_APPS" ]; then
    open -a "Visual Studio Code" "$PROJECT_DIR"
fi

echo "[jarvis] Session launched — Jarvis is ready!"
[ -n "${SERVER_PID:-}" ] && wait "$SERVER_PID"
