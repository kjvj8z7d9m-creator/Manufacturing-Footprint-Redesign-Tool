"""PowerPoint pack of the scenario results (steering-committee ready), built from data/scenarios/*.

Usage (from the repo root, after the optimisation — and the sensitivity analysis, if wanted):
    python -m backend.reporting.deck                  # → data/reports/footprint_pack_<date>.pptx

Reads only the result files (results.json, sensitivity.json); recomputes nothing. Charts are native PowerPoint
charts (editable); the network map is a picture drawn from the site coordinates on Natural Earth land outlines
(config/reference/land_110m.geojson, public domain) — no internet access needed.
Fonts: Cambria (titles) and Calibri (text), shipped with Office.
"""
from __future__ import annotations

import argparse
import io
import json
from datetime import datetime
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import yaml  # noqa: E402
from matplotlib.patches import Polygon as MplPolygon  # noqa: E402
from pptx import Presentation  # noqa: E402
from pptx.chart.data import CategoryChartData  # noqa: E402
from pptx.dml.color import RGBColor  # noqa: E402
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION  # noqa: E402
from pptx.enum.shapes import MSO_SHAPE  # noqa: E402
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN  # noqa: E402
from pptx.util import Emu, Inches, Pt  # noqa: E402

from backend.optimization import library  # noqa: E402
from backend.paths import data_dir  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
SCEN_DIR = data_dir() / "scenarios"
OUT_DIR = data_dir() / "reports"
LAND = ROOT / "config" / "reference" / "land_110m.geojson"

# palette (same identity as the dashboard; role colours validated for colour-blind readers)
INK, COPPER, WHITE = "0E1726", "B5762A", "FFFFFF"
TEXT, MUTED, LINE, PANEL = "1B2230", "5C6270", "DAD5C8", "F4F2ED"
RECEIVING, LOSING, CLOSURE, STABLE, REF = "2F6DB5", "D98A2B", "B8394A", "A7A596", "B9B3A3"
HEAD, BODY = "Cambria", "Calibri"
W, H = Inches(13.333), Inches(7.5)
MX = Inches(0.6)


def rgb(h: str) -> RGBColor:
    return RGBColor.from_string(h)


def meur(v, d=0):
    return "–" if v is None else f"{v / 1e6:,.{d}f} M€"


def pct(v, d=1):
    return "–" if v is None else f"{v * 100:.{d}f} %"


def short(name: str) -> str:
    return (name or "").replace("Arventis ", "")


def val(summary: list[dict], item: str):
    return next((r["value"] for r in summary if r["item"] == item), None)


# --------------------------------------------------------------------------- #
# Data
# --------------------------------------------------------------------------- #
def load_results(root: Path = SCEN_DIR) -> list[dict]:
    order = list((yaml.safe_load((ROOT / "config" / "scenarios.yaml").read_text(encoding="utf-8")) or {})
                 .get("scenarios", {}))
    out = []
    # newest non-archived run of each scenario (see backend/optimization/library.py)
    for meta in library.latest_runs(root).values():
        d = root / meta["run_id"]
        r = json.loads((d / "results.json").read_text(encoding="utf-8"))
        sens = d / "sensitivity.json"
        r["sensitivity"] = json.loads(sens.read_text(encoding="utf-8")) if sens.exists() else None
        out.append(r)
    return sorted(out, key=lambda r: order.index(r["scenario"]) if r["scenario"] in order else 99)


def site_role(s: dict) -> str:
    if s["status"] == "CLOSED":          # a GREENFIELD site receives volume
        return "closure"
    b, a = s.get("volume_before") or 0, s.get("volume_after") or 0
    return "receiving" if a > b * 1.05 + 1 else "losing" if a < b * 0.95 - 1 else "stable"


def site_transfers(allocation: list[dict]) -> list[dict]:
    """Site → site moves, product by product (a product's losses spread over its gains, pro rata) — the same
    reading as the dashboard map."""
    by_p: dict[str, list] = {}
    for r in allocation:
        by_p.setdefault(r["product_id"], []).append(r)
    pairs: dict[tuple, dict] = {}
    for rows in by_p.values():
        losers = [r for r in rows if r["change"] < -1]
        gainers = [r for r in rows if r["change"] > 1]
        gain = sum(g["change"] for g in gainers)
        if not gain:
            continue
        for lo in losers:
            for g in gainers:
                p = pairs.setdefault((lo["site_id"], g["site_id"]), dict(src=lo["site_id"], dst=g["site_id"],
                                                                         bottles=0.0, products=0))
                p["bottles"] += -lo["change"] * g["change"] / gain
                p["products"] += 1
    return sorted(pairs.values(), key=lambda p: -p["bottles"])


# --------------------------------------------------------------------------- #
# Map picture
# --------------------------------------------------------------------------- #
def map_png(r: dict, width_in: float = 7.6, height_in: float = 4.6) -> io.BytesIO:
    sites = [s for s in r["sites"] if s.get("lat") is not None]
    land = json.loads(LAND.read_text(encoding="utf-8"))
    fig, ax = plt.subplots(figsize=(width_in, height_in), dpi=200)
    fig.patch.set_facecolor("white")
    ax.set_facecolor("#EEF2F5")
    for f in land["features"]:
        geom = f["geometry"]
        polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
        for poly in polys:
            ax.add_patch(MplPolygon(poly[0], closed=True, facecolor="#E4E1D8", edgecolor="#CFCABD", lw=0.3))
    lats, lons = [s["lat"] for s in sites], [s["lon"] for s in sites]
    pad_x, pad_y = 12, 8
    ax.set_xlim(min(lons) - pad_x, max(lons) + pad_x)
    ax.set_ylim(min(lats) - pad_y, max(lats) + pad_y)
    ax.set_aspect(1.25)
    pos = {s["site_id"]: (s["lon"], s["lat"]) for s in sites}
    moves = [m for m in site_transfers(r["allocation"]) if m["src"] in pos and m["dst"] in pos][:35]
    mmax = max([m["bottles"] for m in moves] or [1])
    for m in moves:
        (x1, y1), (x2, y2) = pos[m["src"]], pos[m["dst"]]
        cx, cy = (x1 + x2) / 2 - (y2 - y1) * 0.18, (y1 + y2) / 2 + (x2 - x1) * 0.18
        ts = [i / 24 for i in range(25)]
        xs = [(1 - t) ** 2 * x1 + 2 * (1 - t) * t * cx + t * t * x2 for t in ts]
        ys = [(1 - t) ** 2 * y1 + 2 * (1 - t) * t * cy + t * t * y2 for t in ts]
        ax.plot(xs, ys, color="#" + INK, lw=0.5 + 2.2 * m["bottles"] / mmax, alpha=0.45, ls=(0, (3, 2)), zorder=2)
    vmax = max(max(s.get("volume_after") or 0, s.get("volume_before") or 0) for s in sites) or 1
    colours = dict(closure=CLOSURE, receiving=RECEIVING, losing=LOSING, stable=STABLE)
    for s in sorted(sites, key=lambda s: -(s.get("volume_before") or 0)):
        role = site_role(s)
        v = s["volume_before"] if role == "closure" else s["volume_after"]
        ax.scatter(s["lon"], s["lat"], s=12 + 260 * ((v or 0) / vmax), color="#" + colours[role],
                   edgecolor="white", linewidth=0.8, zorder=3, alpha=0.95)
        if role == "closure":
            ax.annotate("✕ " + short(s["name"]), (s["lon"], s["lat"]), xytext=(5, 3), textcoords="offset points",
                        fontsize=6.5, color="#" + INK, fontweight="bold", zorder=4)
    ax.set_xticks([]), ax.set_yticks([])
    for sp in ax.spines.values():
        sp.set_visible(False)
    fig.tight_layout(pad=0.2)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor="white")
    plt.close(fig)
    buf.seek(0)
    return buf


# --------------------------------------------------------------------------- #
# Slide helpers
# --------------------------------------------------------------------------- #
def _text(slide, x, y, w, h, text, size=14, bold=False, color=TEXT, font=BODY, align=PP_ALIGN.LEFT,
          anchor=MSO_ANCHOR.TOP, italic=False):
    tb = slide.shapes.add_textbox(x, y, w, h)
    tf = tb.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = anchor
    lines = text if isinstance(text, list) else [text]
    for i, line in enumerate(lines):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        run = p.add_run()
        run.text = line
        f = run.font
        f.size, f.bold, f.italic, f.name = Pt(size), bold, italic, font
        f.color.rgb = rgb(color)
    return tb


def _title(slide, title, kicker=None):
    if kicker:
        _text(slide, MX, Inches(0.45), Inches(12), Inches(0.3), kicker.upper(), size=11, bold=True, color=COPPER)
    _text(slide, MX, Inches(0.75), Inches(12.1), Inches(1.0), title, size=26, font=HEAD, color=INK)


def _footer(slide, n, stamp):
    _text(slide, MX, Inches(7.05), Inches(9), Inches(0.25),
          f"Maison Arventis Spirits — fictional data · {stamp}", size=9, color=MUTED)
    _text(slide, Inches(11.7), Inches(7.05), Inches(1.0), Inches(0.25), str(n), size=9, color=MUTED, align=PP_ALIGN.RIGHT)


def _card(slide, x, y, w, h, label, value, sub=None):
    box = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, x, y, w, h)
    box.adjustments[0] = 0.08
    box.fill.solid()
    box.fill.fore_color.rgb = rgb(PANEL)
    box.line.fill.background()
    box.shadow.inherit = False
    _text(slide, x + Inches(0.2), y + Inches(0.15), w - Inches(0.4), Inches(0.3), label.upper(), size=10, bold=True,
          color=MUTED)
    _text(slide, x + Inches(0.2), y + Inches(0.42), w - Inches(0.4), Inches(0.5), value, size=24, font=HEAD, color=INK)
    if sub:
        _text(slide, x + Inches(0.2), y + Inches(0.95), w - Inches(0.4), Inches(0.3), sub, size=10, color=MUTED)


def _table(slide, x, y, w, rows: list[list[str]], col_w: list[float], size=11, right_cols=()):
    t = slide.shapes.add_table(len(rows), len(rows[0]), x, y, w, Inches(0.3 * len(rows))).table
    for j, cw in enumerate(col_w):
        t.columns[j].width = Emu(int(w * cw / sum(col_w)))
    for i, row in enumerate(rows):
        for j, v in enumerate(row):
            c = t.cell(i, j)
            c.fill.solid()
            c.fill.fore_color.rgb = rgb(INK if i == 0 else (WHITE if i % 2 else PANEL))
            c.margin_left = c.margin_right = Inches(0.08)
            c.margin_top = c.margin_bottom = Inches(0.03)
            tf = c.text_frame
            tf.word_wrap = True
            p = tf.paragraphs[0]
            p.alignment = PP_ALIGN.RIGHT if j in right_cols else PP_ALIGN.LEFT
            run = p.add_run()
            run.text = str(v)
            run.font.size = Pt(size)
            run.font.name = BODY
            run.font.bold = i == 0
            run.font.color.rgb = rgb(WHITE if i == 0 else TEXT)
    return t


def _style_chart(chart, legend=True):
    chart.font.size = Pt(11)
    chart.font.name = BODY
    chart.font.color.rgb = rgb(MUTED)
    chart.has_legend = legend
    if legend:
        chart.legend.position = XL_LEGEND_POSITION.BOTTOM
        chart.legend.include_in_layout = False
    va = chart.value_axis
    va.has_major_gridlines = True
    va.major_gridlines.format.line.color.rgb = rgb(LINE)
    va.format.line.fill.background()
    va.tick_labels.font.size = Pt(10)
    ca = chart.category_axis
    ca.format.line.color.rgb = rgb(LINE)
    ca.tick_labels.font.size = Pt(10)


# --------------------------------------------------------------------------- #
# Slides
# --------------------------------------------------------------------------- #
def build(results: list[dict], out: Path) -> Path:
    if not results:
        raise SystemExit("No scenario results in data/scenarios — run the optimisation first.")
    prs = Presentation()
    prs.slide_width, prs.slide_height = W, H
    blank = prs.slide_layouts[6]
    stamp = results[0]["stamp"]
    n = 0

    def new(dark=False):
        nonlocal n
        s = prs.slides.add_slide(blank)
        n += 1
        if dark:
            s.background.fill.solid()
            s.background.fill.fore_color.rgb = rgb(INK)
        else:
            _footer(s, n, stamp)
        return s

    best = max(results, key=lambda r: val(r["summary"], "Annual savings (EUR)") or 0)
    opti = next((r for r in results if r["scenario"] == "opti"), results[len(results) // 2])
    today = val(opti["summary"], "Baseline annual cost (EUR)")

    # 1. title
    s = new(dark=True)
    _text(s, MX, Inches(2.2), Inches(12), Inches(0.4), "FOOTPRINT REDESIGN · BOTTLING", size=13, bold=True, color=COPPER)
    _text(s, MX, Inches(2.7), Inches(12), Inches(1.4), "Three footprint scenarios for the bottling network",
          size=40, font=HEAD, color=WHITE)
    _text(s, MX, Inches(4.3), Inches(12), Inches(0.9),
          [f"Maison Arventis Spirits — fictional data · {datetime.now():%d %B %Y}", stamp], size=14, color="C9CCD3")
    s.notes_slide.notes_text_frame.text = ("Pack generated by backend/reporting/deck.py from data/scenarios. "
                                           "Every figure comes from the optimisation result files.")

    # 2. executive summary
    s = new()
    closed_o = val(opti["summary"], "Sites closed")
    n_closed = 0 if closed_o in (None, "-") else len(closed_o.split(", "))
    _title(s, f"{opti['scenario_label'].split(' — ')[0]} saves {meur(val(opti['summary'], 'Annual savings (EUR)'))} a year "
              f"({pct(val(opti['summary'], 'Annual savings (%)'))}) by closing {n_closed} of 35 sites; one-off costs "
              f"repay in {val(opti['summary'], 'Simple payback (years)'):.1f} years", "Executive summary")
    rows = [["Scenario", "Annual savings", "%", "One-off costs", "Payback", "Sites", "Lines"]]
    for r in results:
        sm = r["summary"]
        rows.append([r["scenario_label"], meur(val(sm, "Annual savings (EUR)")), pct(val(sm, "Annual savings (%)")),
                     meur(val(sm, "One-off total (EUR)")), f"{val(sm, 'Simple payback (years)'):.1f} yr",
                     val(sm, "Bottling sites open (before → after)"), val(sm, "Lines active (before → after)")])
    _table(s, MX, Inches(2.0), Inches(8.0), rows, [3.2, 1.4, 0.8, 1.4, 1.0, 1.0, 1.0], size=12, right_cols=(1, 2, 3, 4))
    _card(s, Inches(9.0), Inches(2.0), Inches(3.7), Inches(1.45), "Today's annual cost", meur(today),
          "35 sites, 103 lines")
    _card(s, Inches(9.0), Inches(3.65), Inches(3.7), Inches(1.45), "Largest saving",
          meur(val(best["summary"], "Annual savings (EUR)")), best["scenario_label"])
    sens = opti.get("sensitivity")
    if sens:
        lo = min(c["savings_pct"] for c in sens["cases"])
        hi = max(c["savings_pct"] for c in sens["cases"])
        _card(s, Inches(9.0), Inches(5.3), Inches(3.7), Inches(1.45), "Opti — sensitivity range",
              f"{pct(lo, 0)} – {pct(hi, 0)}", f"{len(sens['cases'])} cases, one assumption changed each")
    _text(s, MX, Inches(5.0), Inches(8.0), Inches(1.6), [
        "Now keeps every site and re-allocates volume; Opti caps closures at 8; Bold leaves the footprint free.",
        "All scenarios apply the same validated rules (origin, gold ≠ crystal, French sites kept with ≥ 50 % of their "
        "volume, lines ≤ 85 % of capacity).",
    ], size=13, color=TEXT)

    # 3. comparison chart
    s = new()
    _title(s, "Most of the saving is already in reach without closing a site; closures add the rest at a one-off cost",
           "Scenario comparison")
    cd = CategoryChartData()
    cd.categories = [r["scenario_label"].split(" — ")[0] for r in results]
    cd.add_series("Annual savings (M€)", [round(val(r["summary"], "Annual savings (EUR)") / 1e6, 1) for r in results])
    cd.add_series("One-off costs (M€)", [round(val(r["summary"], "One-off total (EUR)") / 1e6, 1) for r in results])
    gf = s.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, MX, Inches(1.9), Inches(8.2), Inches(4.9), cd)
    ch = gf.chart
    _style_chart(ch)
    for ser, colour in zip(ch.series, (RECEIVING, LOSING)):
        ser.format.fill.solid()
        ser.format.fill.fore_color.rgb = rgb(colour)
        ser.data_labels.show_value = True
        ser.data_labels.number_format = '#,##0'
        ser.data_labels.number_format_is_linked = False
        ser.data_labels.position = XL_LABEL_POSITION.OUTSIDE_END
        ser.data_labels.font.size = Pt(11)
    ch.plots[0].gap_width = 80
    notes = []
    for r in results:
        sm = r["summary"]
        notes.append(f"{r['scenario_label']}: sites {val(sm, 'Bottling sites open (before → after)')}, "
                     f"payback {val(sm, 'Simple payback (years)'):.1f} years.")
    _text(s, Inches(9.2), Inches(2.0), Inches(3.5), Inches(4.5), notes, size=13)

    # 4+. per scenario: map + KPIs, then the bridge
    for r in results:
        sm = r["summary"]
        label = r["scenario_label"]
        closed = [x for x in r["sites"] if x["status"] != "open"]
        receivers = sorted([x for x in r["sites"] if site_role(x) == "receiving"],
                           key=lambda x: -(x["volume_after"] - x["volume_before"]))
        s = new()
        msg = (f"closes {len(closed)} site{'s' if len(closed) > 1 else ''} and consolidates onto "
               f"{', '.join(short(x['name']) for x in receivers[:3])}" if closed
               else f"keeps every site; volume moves mainly to {', '.join(short(x['name']) for x in receivers[:3])}")
        _title(s, f"{label.split(' — ')[0]} {msg}", label)
        s.shapes.add_picture(map_png(r), MX, Inches(1.85), width=Inches(7.9))
        legend = [("Closed", CLOSURE), ("Receives volume", RECEIVING), ("Gives volume", LOSING), ("Stable", STABLE)]
        lx: int = MX
        for name, colour in legend:
            dot = s.shapes.add_shape(MSO_SHAPE.OVAL, lx, Inches(6.72), Inches(0.14), Inches(0.14))
            dot.fill.solid()
            dot.fill.fore_color.rgb = rgb(colour)
            dot.line.fill.background()
            _text(s, lx + Inches(0.2), Inches(6.67), Inches(1.6), Inches(0.25), name, size=10, color=MUTED)
            lx += Inches(1.75)
        _text(s, lx, Inches(6.67), Inches(1.6), Inches(0.25), "- - transfers", size=10, color=MUTED)
        cx = Inches(8.85)
        _card(s, cx, Inches(1.85), Inches(3.85), Inches(1.3), "Annual savings", meur(val(sm, "Annual savings (EUR)")),
              f"{pct(val(sm, 'Annual savings (%)'))} of {meur(today)}")
        _card(s, cx, Inches(3.3), Inches(3.85), Inches(1.3), "One-off costs", meur(val(sm, "One-off total (EUR)")),
              f"payback {val(sm, 'Simple payback (years)'):.1f} years")
        _card(s, cx, Inches(4.75), Inches(3.85), Inches(1.3), "Sites · lines",
              f"{val(sm, 'Bottling sites open (before → after)')}", f"lines {val(sm, 'Lines active (before → after)')}")
        _text(s, cx, Inches(6.2), Inches(3.85), Inches(0.7),
              "Closed: " + (", ".join(short(x["name"]) for x in closed) or "none"), size=11, color=TEXT)
        s.notes_slide.notes_text_frame.text = (
            "Map: circles = bottling sites, size = volume after the change (before, for closed sites). "
            "Dashed arcs = largest site-to-site moves, read product by product from the allocation.")

        s = new()
        lev = r["savings_by_lever"]
        top = sorted([x for x in lev if x["lever"] != "TOTAL"], key=lambda x: -x["savings_eur"])[:2]
        lc = lambda t: t[0].lower() + t[1:]
        _title(s, f"{label.split(' — ')[0]}: the saving comes mainly from {lc(top[0]['label'])} and "
                  f"{lc(top[1]['label'])}", f"{label} — savings by lever")
        _bridge(s, lev)
        rows = [["Lever", "Today", "Scenario", "Savings"]]
        rows += [[x["label"].replace(" (line variable × complexity)", ""), meur(x["baseline_eur"], 1),
                  meur(x["scenario_eur"], 1), meur(x["savings_eur"], 1)] for x in lev]
        _table(s, Inches(8.0), Inches(1.95), Inches(4.75), rows, [2.6, 1.1, 1.1, 1.1], size=10, right_cols=(1, 2, 3))

    # sensitivity
    for r in results:
        sens = r.get("sensitivity")
        if not sens:
            continue
        s = new()
        cases = sens["cases"]
        robust = sens.get("site_robustness", [])
        always = [x["site"] for x in robust if x["closed_in_cases"] == x["cases"]]
        swing = [x["site"] for x in robust if x["closed_in_cases"] < x["cases"]]
        hold = f"; {len(always)} closures hold in every case" if robust else ""
        _title(s, f"{r['scenario_label'].split(' — ')[0]} stays between {pct(min(c['savings_pct'] for c in cases), 0)} and "
                  f"{pct(max(c['savings_pct'] for c in cases), 0)} savings when one assumption moves{hold}",
               f"{r['scenario_label']} — sensitivity")
        cd = CategoryChartData()
        cd.categories = [c["case"] for c in cases][::-1]
        cd.add_series("Annual savings (%)", [round(c["savings_pct"] * 100, 1) for c in cases][::-1])
        gf = s.shapes.add_chart(XL_CHART_TYPE.BAR_CLUSTERED, MX, Inches(1.9), Inches(7.4), Inches(4.9), cd)
        ch = gf.chart
        _style_chart(ch, legend=False)
        ser = ch.series[0]
        ser.format.fill.solid()
        ser.format.fill.fore_color.rgb = rgb(RECEIVING)
        ser.points[len(cases) - 1].format.fill.solid()
        ser.points[len(cases) - 1].format.fill.fore_color.rgb = rgb(INK)          # the reference case
        ser.data_labels.show_value = True
        ser.data_labels.number_format = '0.0"%"'
        ser.data_labels.number_format_is_linked = False
        ser.data_labels.position = XL_LABEL_POSITION.OUTSIDE_END
        ch.plots[0].gap_width = 60
        _text(s, Inches(8.4), Inches(1.95), Inches(4.3), Inches(0.3), "CLOSED IN EVERY CASE", size=10, bold=True,
              color=MUTED)
        _text(s, Inches(8.4), Inches(2.3), Inches(4.3), Inches(1.4), ", ".join(always) or "none", size=14, color=INK)
        _text(s, Inches(8.4), Inches(3.7), Inches(4.3), Inches(0.3), "SWING SITES (DEPEND ON THE ASSUMPTIONS)", size=10,
              bold=True, color=MUTED)
        _text(s, Inches(8.4), Inches(4.05), Inches(4.3), Inches(1.4), ", ".join(swing) or "none", size=14, color=INK)
        _text(s, Inches(8.4), Inches(5.6), Inches(4.3), Inches(1.0),
              "Each case re-solves the scenario with one assumption changed; today's cost is re-costed with the "
              "same change.", size=11, color=MUTED, italic=True)

    # alternatives
    alt_rows = [["Scenario", "Footprint", "Annual cost", "vs best", "Also closes", "Keeps open"]]
    names = {x["site_id"]: short(x["name"]) for x in results[0]["sites"]}
    for r in results:
        for a in r.get("alternatives", [])[1:]:
            alt_rows.append([r["scenario_label"].split(" — ")[0], a["name"].replace("alt_", "Alternative "),
                             meur(a["annual_cost_eur"], 1), f"+{pct(a['delta_vs_best_pct'], 2)}",
                             ", ".join(names.get(x, x) for x in a["also_closed_vs_best"].split(", ") if x != "-") or "–",
                             ", ".join(names.get(x, x) for x in a["kept_open_vs_best"].split(", ") if x != "-") or "–"])
    if len(alt_rows) > 1:
        s = new()
        worst = max(a["delta_vs_best_pct"] for r in results for a in r.get("alternatives", [])[1:])
        _title(s, f"Several footprints cost within {pct(worst, 1)} of the best: the choice between them is a "
                  "business call, not an optimisation result", "Near-optimal footprints")
        _table(s, MX, Inches(2.0), Inches(12.1), alt_rows, [1.3, 1.3, 1.4, 1.0, 3.0, 3.0], size=12, right_cols=(2, 3))

    # method & reproducibility
    s = new()
    _title(s, "Every figure is traceable: validated rules only, one cost model, reproducible results", "Method")
    rules = [c for c in opti["constraints"] if c.get("applied")]
    rows = [["Rule", "Description"]] + [[c["constraint_id"], c["description"]] for c in rules]
    _table(s, MX, Inches(1.95), Inches(7.6), rows, [0.8, 6.8], size=10)
    sm = opti["summary"]
    _text(s, Inches(8.6), Inches(1.95), Inches(4.1), Inches(4.8), [
        "Cost model: site and line fixed costs paid per open site / active line (fixed-cost absorption); "
        "conversion, dry goods, bulk and finished-goods transport per bottle.",
        f"Consistency check: today's allocation costed by the model = baseline cost ({val(sm, 'Baseline check')}).",
        f"Solver: {val(sm, 'Solver')}; stopped on a {pct(val(sm, 'MIP gap'), 2)} gap; reproducible: "
        f"{val(sm, 'Reproducible')}.",
        f"Data fingerprint {str(val(sm, 'Data fingerprint'))[:12]}… · model {str(val(sm, 'Model fingerprint'))[:12]}…",
        "Not modelled yet: greenfield, co-packing, line conversion; multi-year phasing; customs duties.",
    ], size=12, color=TEXT)

    # next steps (dark)
    transfer_note = next((r_["note"] for r_ in opti["summary"] if r_["item"] == "One-off: transfers (EUR)"), "")
    transfer_note = transfer_note.replace("EUR per bottle moved", "€ per bottle") or "transfer cost per bottle"
    s = new(dark=True)
    _text(s, MX, Inches(1.0), Inches(12), Inches(0.4), "NEXT STEPS", size=13, bold=True, color=COPPER)
    _text(s, MX, Inches(1.5), Inches(12), Inches(1.0), "Decisions to take before the recommendation is final",
          size=32, font=HEAD, color=WHITE)
    _text(s, MX, Inches(2.9), Inches(11.5), Inches(3.8), [
        "1.  Confirm the closure ambition (Opti caps closures at 8) and the swing sites shown by the sensitivity.",
        f"2.  Replace the transfer-cost assumption ({transfer_note}) with an estimate per line moved.",
        "3.  Decide whether to model the options: greenfield, co-packing, line conversion.",
        "4.  Validate the remaining items of the validation log with the client.",
    ], size=18, color="E6E2D8")

    out.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(out))
    return out


def _bridge(slide, lev: list[dict]):
    """Waterfall (native stacked column): invisible base + visible step."""
    total = next(x for x in lev if x["lever"] == "TOTAL")
    short_names = {"site_fixed": "Site fixed", "line_fixed": "Line fixed", "variable_conversion": "Conversion",
                   "dry_goods": "Dry goods", "bulk_transport": "Bulk", "fg_transport": "FG transport",
                   "closure_annualised": "Closures", "transfer_annualised": "Transfers"}
    cats, base, up, down, tot = ["Today"], [0.0], [0.0], [0.0], [round(total["baseline_eur"] / 1e6, 1)]
    level = total["baseline_eur"] / 1e6
    for x in lev:
        if x["lever"] == "TOTAL" or abs(x["savings_eur"]) < 5e5:
            continue
        d = -x["savings_eur"] / 1e6
        nxt = level + d
        cats.append(short_names.get(x["lever"], x["label"]))
        base.append(round(min(level, nxt), 1))
        down.append(round(-d, 1) if d < 0 else 0.0)
        up.append(round(d, 1) if d > 0 else 0.0)
        tot.append(0.0)
        level = nxt
    cats.append("Scenario")
    base.append(0.0)
    up.append(0.0)
    down.append(0.0)
    tot.append(round(total["scenario_eur"] / 1e6, 1))
    cd = CategoryChartData()
    cd.categories = cats
    cd.add_series("base", base)
    cd.add_series("Annual cost (M€)", tot)
    cd.add_series("Saving (M€)", down)
    cd.add_series("Extra cost (M€)", up)
    gf = slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_STACKED, MX, Inches(1.9), Inches(7.1), Inches(4.9), cd)
    ch = gf.chart
    _style_chart(ch)
    ch.plots[0].gap_width = 45
    ch.plots[0].overlap = 100
    for ser, colour in zip(ch.series, (None, INK, RECEIVING, LOSING)):
        if colour is None:
            ser.format.fill.background()
            ser.format.line.fill.background()
            continue
        ser.format.fill.solid()
        ser.format.fill.fore_color.rgb = rgb(colour)
        ser.data_labels.show_value = True
        ser.data_labels.number_format = '#,##0;;;'          # hide zeros
        ser.data_labels.number_format_is_linked = False
        ser.data_labels.position = XL_LABEL_POSITION.INSIDE_END
        ser.data_labels.font.size = Pt(10)
        ser.data_labels.font.color.rgb = rgb(WHITE if colour == INK else TEXT)
    # hide the "base" series from the legend
    from lxml import etree  # noqa: PLC0415
    leg = ch._chartSpace.chart.find(".//{http://schemas.openxmlformats.org/drawingml/2006/chart}legend")
    if leg is not None:
        ns = "http://schemas.openxmlformats.org/drawingml/2006/chart"
        le = etree.SubElement(leg, f"{{{ns}}}legendEntry")
        idx = etree.SubElement(le, f"{{{ns}}}idx")
        idx.set("val", "0")
        etree.SubElement(le, f"{{{ns}}}delete").set("val", "1")
        leg.remove(le)
        leg.insert(1, le)


def main(argv=None):
    ap = argparse.ArgumentParser(description="PowerPoint pack of the scenario results")
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)
    out = Path(args.out) if args.out else OUT_DIR / f"footprint_pack_{datetime.now():%Y%m%d_%H%M}.pptx"
    path = build(load_results(), out)
    print(f"Pack: {path.relative_to(ROOT) if path.is_relative_to(ROOT) else path}")


if __name__ == "__main__":
    main()
