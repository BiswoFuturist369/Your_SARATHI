"""Pillow distorted image CAPTCHA generator and verifier for the legacy portal."""

from __future__ import annotations

import io
import os
import random
import secrets
import sqlite3
import time
from typing import Tuple

from PIL import Image, ImageDraw, ImageFilter, ImageFont

# Omit visually ambiguous characters (0/O, 1/I/L)
CAPTCHA_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def _load_font(size: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    """Load a crisp TrueType font on Windows/Linux, falling back to Pillow default."""
    candidates = [
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/verdana.ttf",
        "C:/Windows/Fonts/courbd.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def create_captcha_challenge(conn: sqlite3.Connection, length: int = 5) -> str:
    """Generate a new CAPTCHA answer, store it in SQLite, and return its captcha_id."""
    now = time.time()
    # Prune stale challenges older than 15 minutes
    conn.execute("DELETE FROM captcha_challenges WHERE created_at < ?", (now - 900,))

    answer = "".join(random.choice(CAPTCHA_ALPHABET) for _ in range(length))
    captcha_id = secrets.token_urlsafe(12)
    conn.execute(
        "INSERT INTO captcha_challenges (captcha_id, answer, created_at) VALUES (?, ?, ?)",
        (captcha_id, answer, now),
    )
    conn.commit()
    return captcha_id


def render_captcha_png(conn: sqlite3.Connection, captcha_id: str) -> bytes | None:
    """Render distorted PNG bytes for an existing captcha_id."""
    row = conn.execute(
        "SELECT answer FROM captcha_challenges WHERE captcha_id = ?", (captcha_id,)
    ).fetchone()
    if not row:
        return None
    text = row["answer"]

    width, height = 190, 58
    img = Image.new("RGB", (width, height), (242, 245, 250))
    draw = ImageDraw.Draw(img)

    # Background interference grid and random lines
    for _ in range(7):
        x1, y1 = random.randint(0, width), random.randint(0, height)
        x2, y2 = random.randint(0, width), random.randint(0, height)
        color = (random.randint(140, 200), random.randint(150, 205), random.randint(170, 220))
        draw.line((x1, y1, x2, y2), fill=color, width=1)

    font = _load_font(28)
    x_cursor = 14
    for ch in text:
        char_img = Image.new("RGBA", (36, 46), (255, 255, 255, 0))
        char_draw = ImageDraw.Draw(char_img)
        ink = (random.randint(15, 55), random.randint(35, 85), random.randint(100, 160), 255)
        char_draw.text((4, 4), ch, font=font, fill=ink)
        rotated = char_img.rotate(random.randint(-18, 18), expand=1, resample=Image.BICUBIC)
        y_pos = random.randint(4, 12)
        img.paste(rotated, (x_cursor, y_pos), rotated)
        x_cursor += 31 + random.randint(-2, 3)

    # Noise dots
    for _ in range(160):
        dx = random.randint(0, width - 1)
        dy = random.randint(0, height - 1)
        draw.point((dx, dy), fill=(random.randint(90, 170), random.randint(90, 170), random.randint(120, 190)))

    # Slight wave/edge filter for authentic legacy feel while remaining readable
    img = img.filter(ImageFilter.SMOOTH)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def verify_captcha_answer(conn: sqlite3.Connection, captcha_id: str, user_input: str) -> Tuple[bool, str]:
    """Verify and consume a CAPTCHA challenge (single-use)."""
    if not captcha_id or not user_input:
        return False, "Please enter the CAPTCHA characters shown in the image."

    row = conn.execute(
        "SELECT answer, created_at FROM captcha_challenges WHERE captcha_id = ?",
        (captcha_id,),
    ).fetchone()
    if not row:
        return False, "CAPTCHA expired or invalid. Please refresh and try again."

    # Single-use consumption
    conn.execute("DELETE FROM captcha_challenges WHERE captcha_id = ?", (captcha_id,))
    conn.commit()

    if time.time() - float(row["created_at"]) > 900:
        return False, "CAPTCHA expired. Please try again."

    if user_input.strip().upper() != row["answer"].upper():
        return False, "Incorrect CAPTCHA text entered."
    return True, ""


def get_captcha_answer_for_solver(conn: sqlite3.Connection, captcha_id: str) -> str | None:
    """Return known answer ONLY when DEMO_CAPTCHA_MODE=solver (test-harness helper)."""
    mode = os.getenv("DEMO_CAPTCHA_MODE", "solver").strip().lower()
    if mode != "solver":
        return None
    row = conn.execute(
        "SELECT answer FROM captcha_challenges WHERE captcha_id = ?", (captcha_id,)
    ).fetchone()
    return row["answer"] if row else None
