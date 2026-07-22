-- Jarvis Autostart — starts clap-trigger via Terminal for TCC mic permission inheritance
-- Same pattern as Whisper dictation autostart

tell application "Terminal"
	activate
	do script "cd /Users/gottfriedhammerl/Projects/active/jarvis-voice-assistant && nohup .venv/bin/python scripts/clap-trigger.py > /tmp/jarvis-clap.log 2>&1 & disown && exit"
end tell

-- Give Terminal a moment to launch the process, then hide
delay 2
tell application "Terminal"
	set visible of window 1 to false
end tell
