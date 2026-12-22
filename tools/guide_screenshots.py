"""Tutorial screenshots: each dashboard page with numbered red markers and arrows on the elements to click.

Usage (dashboard running on port 8011 with the demo data; needs `pip install playwright` and Chrome):
    python tools/guide_screenshots.py frontend/public/guide && (cd frontend && npm run build)
"""
import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import sync_playwright

OUT = Path(sys.argv[1])
BASE = "http://127.0.0.1:8011/"
W, H = 1440, 1080
RED = (200, 16, 46)
FONT = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 22)

def side(n): return ("css", f'.side-nav button:has-text("{n}")')
def tab(n): return ("css", f'.subtabs button:has-text("{n}")')
def btn(n): return ("any", n)
def txt(n): return ("head", n)

STEPS = {
    "overview": ["overview", [("css", ".notif-bell"), ("css", ".topbar .pill"), ("css", ".theme-toggle"), ("css", ".side-foot .collapse")]],
    "project": ["project", [tab("Import"), btn("Generate blank template"), txt("Drop the client's files here"), btn("Suggest mapping")]],
    "quality": ["quality", [tab("Data quality"), ("css", "main select >> nth=0"), ("css", "main table tbody tr >> nth=0"), btn("Suggest")]],
    "cog": ["cog", [txt("Benchmark database"), btn("Download empty template"), btn("Import another format"), btn("Run Center of Gravity")]],
    "baseline": ["baseline", [side("Baseline"), txt("Flows today"), txt("Approve this baseline")]],
    "constraints": ["constraints", [tab("Constraints"), ("css", "main .panel.strip >> nth=0"), btn("Translate"), tab("Assumptions")]],
    "run": ["run", [side("Optimisation"), ("css", "main select >> nth=0"), txt("closure"), btn("Run optimisation")]],
    "results": ["results", [tab("Scenarios & map"), ("css", ".scenario-card >> nth=0"), ("css", "main .export-btn >> nth=0"), btn("PowerPoint pack")]],
    "library": ["library", [tab("Scenario library"), ("css", "main table tbody tr >> nth=0")]],
    "greenfield": ["greenfield", [side("Greenfield focus"), btn("New study"), btn("Values template"), btn("Save weights")]],
}


def arrow(d, start, end, width=5):
    d.line([start, end], fill=RED, width=width)
    ang = math.atan2(end[1] - start[1], end[0] - start[0])
    L = 18
    for s in (-0.45, 0.45):
        d.line([end, (end[0] - L * math.cos(ang + s), end[1] - L * math.sin(ang + s))], fill=RED, width=width)


def annotate(img, boxes):
    d = ImageDraw.Draw(img)
    for n, b in boxes:
        x, y, w, h = b["x"], b["y"], b["width"], b["height"]
        d.rounded_rectangle([x - 4, y - 4, x + w + 4, y + h + 4], radius=8, outline=RED, width=4)
        # badge placed away from the element, towards the page centre, then an arrow to the box edge
        cx, cy = x + w / 2, y + h / 2
        dx = -1 if cx > W * 0.6 else 1
        dy = 1 if cy < 140 else -1
        bx = min(max(cx + dx * (w / 2 + 70), 30), W - 30)
        by = min(max(cy + dy * (h / 2 + 55), 30), img.height - 30)
        ex = x - 6 if bx < x else (x + w + 6 if bx > x + w else cx)
        ey = y - 6 if by < y else (y + h + 6 if by > y + h else cy)
        arrow(d, (bx, by), (ex, ey))
        d.ellipse([bx - 20, by - 20, bx + 20, by + 20], fill=RED, outline=(255, 255, 255), width=3)
        t = str(n)
        tw = d.textlength(t, font=FONT)
        d.text((bx - tw / 2, by - 13), t, fill=(255, 255, 255), font=FONT)


with sync_playwright() as p:
    br = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
    ctx = br.new_context(viewport={"width": W, "height": H})
    ctx.add_init_script("localStorage.setItem('navPinned','1'); localStorage.setItem('theme','light');")
    page = ctx.new_page()
    for name, (hash_, targets) in STEPS.items():
        page.goto(BASE + "#" + hash_)
        page.wait_for_timeout(3500)
        boxes = []
        for i, (kind, v) in enumerate(targets, 1):
            cands = ([page.locator(f'button:has-text("{v}")').first, page.locator(f'a:has-text("{v}")').first,
                      page.get_by_text(v, exact=False).first] if kind == "any" else
                     [page.locator(v).first] if kind == "css" else
                     [page.locator(f'h2:has-text("{v}")').first, page.locator(f'b:has-text("{v}")').first,
                      page.locator(f'label:has-text("{v}")').first, page.get_by_text(v, exact=False).first])
            for loc in cands:
                try:
                    if loc.count() and loc.is_visible():
                        b = loc.bounding_box()
                        if b and 0 <= b["y"] and b["y"] + b["height"] <= 1900:
                            boxes.append((i, b))
                            break
                except Exception:
                    pass
        shot = OUT / f"{name}.png"
        page.screenshot(path=str(shot), full_page=True)
        img = Image.open(shot).convert("RGB")
        bottom = max([H] + [int(b["y"] + b["height"] + 90) for _, b in boxes])
        img = img.crop((0, 0, W, min(img.height, bottom, 1900)))
        global_h = img.height
        annotate(img, boxes)
        img.resize((1200, int(global_h * 1200 / W)), Image.LANCZOS).save(OUT / f"{name}.jpg", quality=80)
        shot.unlink()
        print(name, [n for n, _ in boxes])
    br.close()
