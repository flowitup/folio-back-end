"""Small generated files for ``scripts/seed_realistic.py``: site photos (JPEG), till
receipts (JPEG), documents (PDF) and an analysis report (HTML).

Everything is drawn locally (Pillow / ReportLab), so no real photo or document is
ever used. Files stay small (tens of KB) to keep the local object store light.
"""

from __future__ import annotations

import io
import random
from collections.abc import Iterable
from datetime import date

from PIL import Image, ImageDraw, ImageFont

_FONT_PATHS = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
)


def _font(size: int) -> ImageFont.ImageFont:
    for path in _FONT_PATHS:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


_PALETTES = [
    ((214, 204, 188), (150, 132, 110)),  # plaster / wood
    ((200, 205, 210), (120, 126, 134)),  # concrete
    ((226, 222, 214), (178, 160, 132)),  # placo / sand
    ((190, 210, 222), (96, 126, 150)),  # tiles
    ((235, 229, 220), (201, 120, 82)),  # brick
]


def site_photo(number: int, site_label: str, caption: str, day: date, seed: int) -> bytes:
    """A 1280x960 'site photo': floor, walls, a few shapes standing in for studs,
    tiles or bricks, and the text "Ảnh công trình N" so testers can tell them apart."""
    rnd = random.Random(seed)
    wall, accent = rnd.choice(_PALETTES)
    img = Image.new("RGB", (1280, 960), wall)
    draw = ImageDraw.Draw(img)
    # floor
    draw.polygon([(0, 700), (1280, 640), (1280, 960), (0, 960)], fill=tuple(max(c - 40, 0) for c in wall))
    # studs / tiles / bricks
    pattern = rnd.choice(["studs", "tiles", "bricks"])
    if pattern == "studs":
        for x in range(80, 1240, rnd.choice([90, 120, 150])):
            draw.rectangle([x, 120, x + 14, 680], fill=accent)
        draw.rectangle([60, 110, 1220, 126], fill=accent)
    elif pattern == "tiles":
        size = rnd.choice([60, 80])
        for y in range(700, 960, size // 2):
            for x in range(0, 1280, size):
                shade = rnd.randint(-12, 12)
                draw.rectangle(
                    [x + 2, y + 2, x + size - 2, y + size // 2 - 2],
                    fill=tuple(min(max(c + shade, 0), 255) for c in accent),
                )
    else:
        for row, y in enumerate(range(160, 680, 40)):
            offset = 0 if row % 2 else 45
            for x in range(-45 + offset, 1280, 90):
                draw.rectangle([x + 2, y + 2, x + 88, y + 38], fill=accent)
    # a ladder or a bucket for life
    lx = rnd.randint(200, 1000)
    draw.line([(lx, 760), (lx + 60, 300)], fill=(70, 70, 70), width=8)
    draw.line([(lx + 70, 760), (lx + 130, 300)], fill=(70, 70, 70), width=8)
    for k in range(6):
        y = 720 - k * 75
        draw.line([(lx + 5 + k * 8, y), (lx + 75 + k * 8, y)], fill=(70, 70, 70), width=6)
    # Caption bands, text centred: galleries crop thumbnails to a square, which cuts the sides.
    draw.rectangle([0, 0, 1280, 96], fill=(20, 24, 31))
    draw.text((640, 34), f"Ảnh công trình {number}", font=_font(40), fill=(255, 255, 255), anchor="mm")
    draw.text(
        (640, 76), f"{site_label} · {day.strftime('%d/%m/%Y')}", font=_font(22), fill=(200, 205, 215), anchor="mm"
    )
    draw.rectangle([0, 900, 1280, 960], fill=(20, 24, 31))
    draw.text((640, 930), caption[:60], font=_font(26), fill=(240, 240, 240), anchor="mm")
    out = io.BytesIO()
    img.save(out, format="JPEG", quality=72)
    return out.getvalue()


def receipt_jpeg(store: str, lines: Iterable[tuple[str, float, float]], total: float, day: date, seed: int) -> bytes:
    """A narrow till receipt photo: store name, lines, TTC total."""
    lines = list(lines)
    rnd = random.Random(seed)
    height = 360 + 34 * len(lines)
    img = Image.new("RGB", (560, height), (250, 249, 245))
    draw = ImageDraw.Draw(img)
    draw.text((30, 24), store.upper(), font=_font(30), fill=(20, 20, 20))
    draw.text(
        (30, 66),
        f"Ticket n° {rnd.randint(100000, 999999)}  {day.strftime('%d/%m/%Y')}",
        font=_font(18),
        fill=(60, 60, 60),
    )
    y = 110
    for desc, qty, price in lines:
        draw.text((30, y), f"{qty:g} x {desc[:30]}", font=_font(17), fill=(30, 30, 30))
        draw.text((440, y), f"{qty * price:8.2f}", font=_font(17), fill=(30, 30, 30))
        y += 34
    draw.line([(30, y + 10), (530, y + 10)], fill=(80, 80, 80), width=2)
    draw.text((30, y + 24), "TOTAL TTC", font=_font(24), fill=(10, 10, 10))
    draw.text((380, y + 24), f"{total:9.2f} €", font=_font(24), fill=(10, 10, 10))
    draw.text((30, y + 80), "CB **** 4821   Merci de votre visite", font=_font(16), fill=(90, 90, 90))
    img = img.rotate(rnd.uniform(-2.5, 2.5), expand=True, fillcolor=(120, 112, 100))
    out = io.BytesIO()
    img.save(out, format="JPEG", quality=70)
    return out.getvalue()


def simple_pdf(title: str, subtitle: str, paragraphs: Iterable[str]) -> bytes:
    """A one-page A4 PDF with a title block and a few paragraphs (ReportLab, Helvetica)."""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    width, height = A4
    c.setFillColorRGB(0.12, 0.16, 0.22)
    c.rect(0, height - 90, width, 90, fill=1, stroke=0)
    c.setFillColorRGB(1, 1, 1)
    c.setFont("Helvetica-Bold", 20)
    c.drawString(40, height - 52, title[:70])
    c.setFont("Helvetica", 11)
    c.drawString(40, height - 74, subtitle[:100])
    c.setFillColorRGB(0.1, 0.1, 0.1)
    y = height - 130
    c.setFont("Helvetica", 11)
    for para in paragraphs:
        words = para.split()
        line = ""
        for word in words:
            candidate = f"{line} {word}".strip()
            if c.stringWidth(candidate, "Helvetica", 11) > width - 80:
                c.drawString(40, y, line)
                y -= 16
                line = word
            else:
                line = candidate
        if line:
            c.drawString(40, y, line)
            y -= 16
        y -= 10
        if y < 80:
            break
    c.setFont("Helvetica-Oblique", 9)
    c.drawString(40, 40, "Document fictif généré pour les tests (données de démonstration).")
    c.showPage()
    c.save()
    return buf.getvalue()


def plan_pdf(title: str, rooms: list[str]) -> bytes:
    """A floor-plan-like PDF: a grid of labelled rectangles."""
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    page = landscape(A4)
    c = canvas.Canvas(buf, pagesize=page)
    width, height = page
    c.setFont("Helvetica-Bold", 18)
    c.drawString(40, height - 50, title[:80])
    c.setLineWidth(3)
    c.rect(40, 60, width - 80, height - 140)
    cols = 3
    cell_w = (width - 80) / cols
    rows = max(1, (len(rooms) + cols - 1) // cols)
    cell_h = (height - 140) / rows
    c.setLineWidth(1.5)
    c.setFont("Helvetica", 12)
    for i, room in enumerate(rooms):
        cx = 40 + (i % cols) * cell_w
        cy = 60 + (rows - 1 - i // cols) * cell_h
        c.rect(cx, cy, cell_w, cell_h)
        c.drawCentredString(cx + cell_w / 2, cy + cell_h / 2, room)
    c.setFont("Helvetica-Oblique", 9)
    c.drawString(40, 30, "Plan indicatif — document fictif de démonstration.")
    c.showPage()
    c.save()
    return buf.getvalue()


def analysis_html(title: str, site_label: str, rows: list[tuple[str, str]], summary: str) -> bytes:
    body_rows = "".join(f"<tr><td>{a}</td><td style='text-align:right'>{b}</td></tr>" for a, b in rows)
    html = f"""<!DOCTYPE html>
<html lang="vi"><head><meta charset="utf-8"><title>{title}</title>
<style>body{{font-family:system-ui,sans-serif;margin:32px;color:#1f2937}}
table{{border-collapse:collapse;min-width:420px}}td{{border-bottom:1px solid #e5e7eb;padding:6px 10px}}
h1{{font-size:22px}}.muted{{color:#6b7280}}</style></head>
<body><h1>{title}</h1><p class="muted">{site_label}</p><p>{summary}</p>
<table>{body_rows}</table>
<p class="muted">Báo cáo mẫu (dữ liệu giả lập để kiểm thử).</p></body></html>"""
    return html.encode("utf-8")
