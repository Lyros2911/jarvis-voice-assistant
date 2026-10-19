"""
Jarvis V2 — Screen Capture
Takes screenshots and describes them via Claude Vision.
"""

import base64
import io
import os
import subprocess
import tempfile


def capture_screen() -> bytes:
    """Capture the entire screen, return PNG bytes."""
    if os.name == 'nt':
        from PIL import ImageGrab
        img = ImageGrab.grab()
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()
    else:
        tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        tmp.close()
        try:
            subprocess.run(["screencapture", "-x", tmp.name], check=True, timeout=5)
            with open(tmp.name, "rb") as f:
                return f.read()
        finally:
            os.unlink(tmp.name)


async def describe_screen(llm_chat) -> str:
    """Capture screen and describe it with the configured vision model (llm_chat from server.py)."""
    png_bytes = capture_screen()
    b64 = base64.b64encode(png_bytes).decode("utf-8")

    return await llm_chat(
        "",
        [{
            "role": "user",
            "content": "Beschreibe kurz auf Deutsch was auf diesem Bildschirm zu sehen ist. Maximal 2-3 Saetze. Nenne die wichtigsten offenen Programme und Inhalte.",
        }],
        max_tokens=300,
        image_png_b64=b64,
    )
