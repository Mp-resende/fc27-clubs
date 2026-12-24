"""Imagens para compartilhar (marca e endereço sempre visíveis)."""

from __future__ import annotations

import io
import pathlib
from typing import Any

from font_roboto import RobotoBold
from PIL import Image, ImageDraw, ImageFont, UnidentifiedImageError

BG, CARD, MINT, CYAN, TEXT, MUTED = "#08090D", "#131722", "#00F59B", "#38BDF8", "#EEF1F8", "#94A3B8"
ASSETS = pathlib.Path(__file__).resolve().parents[1] / "dashboard" / "static" / "assets"
LETTER = {"V": ("VITÓRIA", MINT), "E": ("EMPATE", "#FBBF24"), "D": ("DERROTA", "#F87171")}


def _font(size: int) -> Any:
    # Roboto (Apache 2.0) tem os acentos; a fonte padrão do Pillow não.
    return ImageFont.truetype(RobotoBold, size)


def _text(draw: ImageDraw.ImageDraw, width: int, y: int, text: str, size: int, fill: str = TEXT) -> None:
    text = str(text)
    while size > 18 and draw.textlength(text, font=_font(size)) > width - 100:
        size -= 4
    draw.text((width / 2, y), text, font=_font(size), fill=fill, anchor="mm")


def _canvas(size: tuple[int, int], title: str, site: str):
    image = Image.new("RGB", size, BG)
    draw = ImageDraw.Draw(image)
    width, height = size
    draw.rectangle([0, 0, width, 14], fill=MINT)
    try:
        logo = Image.open(ASSETS / "upzin-simbolo.png").convert("RGBA")
        logo.thumbnail((110, 110))
        image.paste(logo, ((width - logo.width) // 2, 50), logo)
    except OSError:
        pass
    top = (height - 1080) // 2
    _text(draw, width, 200 + top // 3, "UPZIN SCOUTS", 34, CYAN)
    _text(draw, width, 290 + top // 2, title, 70)
    _text(draw, width, height - 70, site, 36, MINT)
    return image, draw, width, top


def _png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "PNG", optimize=True)
    return buffer.getvalue()


def result_card(club: str, card: dict, size: tuple[int, int], site: str) -> bytes:
    image, draw, width, top = _canvas(size, club, site)
    label, color = LETTER[card["letter"]]
    _text(draw, width, 420 + top, label, 56, color)
    _text(draw, width, 600 + top, f"{card['goals_for']}  x  {card['goals_against']}", 220)
    _text(draw, width, 790 + top, f"contra {card['opponent']}", 52, MUTED)
    _text(draw, width, 870 + top, card["type"], 36, MUTED)
    return _png(image)


def star_card(club: str, card: dict, stat: Any, size: tuple[int, int], site: str) -> bytes:
    image, draw, width, top = _canvas(size, club, site)
    _text(draw, width, 420 + top, "CRAQUE DO JOGO", 56, MINT)
    _text(draw, width, 540 + top, stat.playername, 100)
    _text(draw, width, 710 + top, f"{stat.rating:.1f}", 180, CYAN)
    _text(draw, width, 850 + top, f"{stat.goals or 0} gol(s)  ·  {stat.assists or 0} assistência(s)", 48)
    _text(draw, width, 920 + top, f"{card['goals_for']} x {card['goals_against']} contra {card['opponent']}", 40, MUTED)
    return _png(image)


def totw_card(club: str, data: dict, size: tuple[int, int], site: str) -> bytes:
    image, draw, width, top = _canvas(size, club, site)
    _text(draw, width, 370 + top, "TIME DA SEMANA", 44, MINT)
    y = 470 + top
    for line in reversed(data["lines"]):  # ataque em cima
        players = line["players"]
        if not players:
            continue
        rows = [players[i:i + 3] for i in range(0, len(players), 3)]
        for group in rows:
            slot = width / len(group)
            for i, p in enumerate(group):
                x = slot * i + slot / 2
                draw.rounded_rectangle([x - 150, y - 42, x + 150, y + 42], 18, fill=CARD)
                name = p["name"] if len(p["name"]) <= 15 else p["name"][:14] + "…"
                draw.text((x, y - 13), name, font=_font(30), fill=TEXT, anchor="mm")
                draw.text((x, y + 21), f"nota {p['avg_rating']}", font=_font(24), fill=CYAN, anchor="mm")
            y += 100
    return _png(image)


def share_card(club: str, local: dict, site: str) -> bytes:
    """Prévia do link (WhatsApp usa a imagem quadrada ou 1200x630)."""
    image = Image.new("RGB", (1200, 630), BG)
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, 0, 1200, 12], fill=MINT)
    _text(draw, 1200, 90, "UPZIN SCOUTS", 36, CYAN)
    _text(draw, 1200, 210, club, 90)
    _text(draw, 1200, 370, f"{local['wins']}V  {local['draws']}E  {local['losses']}D", 110, MINT)
    _text(draw, 1200, 480, f"{local['played']} jogos acompanhados", 40, MUTED)
    _text(draw, 1200, 570, site, 34)
    return _png(image)


def prepare_upload(data: bytes, max_bytes: int) -> bytes:
    """Valida e reduz um print antes de guardar no banco."""
    if len(data) > max_bytes:
        raise ValueError("Imagem muito grande (máximo 10 MB).")
    try:
        image = Image.open(io.BytesIO(data))
        if image.format not in ("PNG", "JPEG", "WEBP") or image.width * image.height > 40_000_000:
            raise ValueError("Envie um print em PNG, JPG ou WEBP.")
        image = image.convert("RGB")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError("O arquivo não é uma imagem válida.") from exc
    image.thumbnail((1600, 1600))
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=80)
    return buffer.getvalue()
