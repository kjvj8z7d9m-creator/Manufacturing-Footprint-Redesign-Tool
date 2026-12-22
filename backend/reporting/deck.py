"""PowerPoint pack of the scenario results (steering-committee ready), built from data/scenarios/*.

Usage (from the repo root, after the optimisation — and the sensitivity analysis, if wanted):
    python -m backend.reporting.deck                  # → data/reports/footprint_pack_<date>.pptx

Reads only the result files (results.json, sensitivity.json); recomputes nothing. Charts are native PowerPoint
charts (editable); the network map is a picture drawn from the site coordinates on Natural Earth land outlines
(config/reference/land_110m.geojson, public domain) — no internet access needed.
Design: the Strategy& template when config/brand/deck_template.pptx exists (kept out of git, like the logo),
else a plain 16:9 file with the same palette. Fonts: Georgia (titles, big numbers) and Arial.
"""
from __future__ import annotations

import argparse
import copy
import io
import json
from datetime import datetime
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import yaml  # noqa: E402
from lxml import etree  # noqa: E402
from matplotlib.patches import Polygon as MplPolygon  # noqa: E402
from pptx import Presentation  # noqa: E402
from pptx.chart.data import CategoryChartData  # noqa: E402
from pptx.dml.color import RGBColor  # noqa: E402
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION  # noqa: E402
from pptx.enum.shapes import MSO_SHAPE  # noqa: E402
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN  # noqa: E402
from pptx.opc.packuri import PackURI  # noqa: E402
from pptx.oxml.ns import qn  # noqa: E402
from pptx.util import Emu, Inches, Pt  # noqa: E402

from backend.optimization import library  # noqa: E402
from backend.paths import data_dir, sub  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
SCEN_DIR = sub(data_dir(), "scenarios")
OUT_DIR = sub(data_dir(), "reports")
LAND = ROOT / "config" / "reference" / "land_110m.geojson"

# Strategy& palette (brand system of the firm template) and semantic map roles (same as the dashboard map)
BURG, ROSE, PINK, PALE = "A32020", "DB536A", "F4D5DA", "FAECEE"
BLACK, DARK, DGREY, MID, LINE, HAIR, LIGHT, WHITE = "000000", "2D2D2D", "464646", "7D7D7D", "BFBFBF", "DEDEDE", "F2F2F2", "FFFFFF"
INK, TEXT, MUTED = BLACK, DGREY, MID
CLOSURE, RECEIVING, LOSING, STABLE = "C8102E", "2E8B57", "E07B20", "A7A7A7"
HEAD, BODY = "Georgia", "Arial"
W, H = Inches(13.333), Inches(7.5)
MX = Inches(0.48)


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
def map_png(r: dict, width_in: float = 8.2, height_in: float = 4.75) -> io.BytesIO:
    sites = [s for s in r["sites"] if s.get("lat") is not None]
    land = json.loads(LAND.read_text(encoding="utf-8"))
    fig, ax = plt.subplots(figsize=(width_in, height_in), dpi=200)
    fig.patch.set_facecolor("white")
    ax.set_facecolor("#FFFFFF")
    for f in land["features"]:
        geom = f["geometry"]
        polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
        for poly in polys:
            ax.add_patch(MplPolygon(poly[0], closed=True, facecolor="#E9E9E9", edgecolor="#D2D2D2", lw=0.3))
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
        lw = 0.6 + 2.2 * m["bottles"] / mmax
        ax.plot(xs, ys, color="#" + DARK, lw=lw, alpha=0.55, zorder=2, solid_capstyle="round")
        k = int(len(xs) * 0.72)
        ax.annotate("", xy=(xs[k + 1], ys[k + 1]), xytext=(xs[k - 1], ys[k - 1]), zorder=2,
                    arrowprops=dict(arrowstyle="-|>", color="#" + DARK, lw=0, alpha=0.7, mutation_scale=5 + 3 * lw))
    vmax = max(max(s.get("volume_after") or 0, s.get("volume_before") or 0) for s in sites) or 1
    colours = dict(closure=CLOSURE, receiving=RECEIVING, losing=LOSING, stable=STABLE)
    for s in sorted(sites, key=lambda s: -(s.get("volume_before") or 0)):
        role = site_role(s)
        v = s["volume_before"] if role == "closure" else s["volume_after"]
        ax.scatter(s["lon"], s["lat"], s=12 + 260 * ((v or 0) / vmax), color="#" + colours[role],
                   edgecolor="white", linewidth=0.8, zorder=3, alpha=0.95)
        if role == "closure":
            ax.scatter(s["lon"], s["lat"], marker="x", s=14, color="white", linewidth=1.2, zorder=4)
            ax.annotate(short(s["name"]), (s["lon"], s["lat"]), xytext=(5, 3), textcoords="offset points",
                        fontsize=6.5, color="#" + BLACK, fontweight="bold", zorder=4)
    from matplotlib.lines import Line2D  # noqa: PLC0415
    handles = [Line2D([], [], marker="o", ls="", color="#" + c, markeredgecolor="white", markersize=6, label=n_)
               for n_, c in (("Closed", CLOSURE), ("Receives volume", RECEIVING), ("Gives volume", LOSING), ("Stable", STABLE))]
    handles.append(Line2D([], [], color="#" + DARK, lw=1.2, label="Transfer (width = bottles)"))
    ax.legend(handles=handles, loc="lower left", fontsize=6, frameon=False, ncol=5, handletextpad=0.3, columnspacing=1.0)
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
# Strategy& deck system: the firm template when present (config/brand/deck_template.pptx), else a plain 16:9 file
# with the same palette and grid. Rules: one message per slide (action title), colour blocks with one highlight,
# text always inside its shape, flat shapes (no shadow), Georgia for titles and big numbers, Arial elsewhere.
# --------------------------------------------------------------------------- #
TEMPLATE = ROOT / "config" / "brand" / "deck_template.pptx"
TEMPLATE_DATES = ("December 21, 2022", "December 21, 2023", "22 July 2020")
L, R_EDGE = 0.48, 12.85          # left / right margins (inches)
BODY_TOP, BODY_BOTTOM = 1.95, 6.75


def _no_style(shape):
    st = shape._element.find(qn("p:style"))
    if st is not None:
        shape._element.remove(st)


def box(slide, x, y, w, h, paras, size=12, color=DGREY, fill=None, line=None, anchor="t", align="l",
        margin=(0.12, 0.12, 0.08, 0.08), font=BODY, bold=False, shape=MSO_SHAPE.RECTANGLE):
    """One shape = its fill + its own text. paras: str | list of str | list of dict(text, size, color, bold, font)."""
    sh = slide.shapes.add_shape(shape, Inches(x), Inches(y), Inches(w), Inches(h))
    _no_style(sh)
    if fill:
        sh.fill.solid()
        sh.fill.fore_color.rgb = rgb(fill)
    else:
        sh.fill.background()
    if line:
        sh.line.color.rgb = rgb(line)
        sh.line.width = Pt(0.75)
    else:
        sh.line.fill.background()
    tf = sh.text_frame
    tf.word_wrap = True
    ml, mr, mt, mb = margin
    tf.margin_left, tf.margin_right, tf.margin_top, tf.margin_bottom = Inches(ml), Inches(mr), Inches(mt), Inches(mb)
    tf.vertical_anchor = {"t": MSO_ANCHOR.TOP, "m": MSO_ANCHOR.MIDDLE, "b": MSO_ANCHOR.BOTTOM}[anchor]
    items = paras if isinstance(paras, list) else [paras]
    for i, it in enumerate(items):
        it = it if isinstance(it, dict) else {"text": it}
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = {"l": PP_ALIGN.LEFT, "c": PP_ALIGN.CENTER, "r": PP_ALIGN.RIGHT}[it.get("align", align)]
        p.space_after = Pt(it.get("space_after", 3))
        run = p.add_run()
        run.text = str(it["text"])
        f = run.font
        f.size, f.name = Pt(it.get("size", size)), it.get("font", font)
        f.bold = it.get("bold", bold)
        f.color.rgb = rgb(it.get("color", color))
    return sh


def label(text_):
    """Small caps label with letter spacing (as a run property)."""
    return {"text": text_.upper(), "size": 8.5, "bold": True}


def table(slide, x, y, w, rows: list[list], col_w: list[float], size=10.5, right_cols=(), highlight=(),
          header_fill=BLACK, row_h=0.32):
    """Native table: black header, light-grey rows, pale-pink highlighted rows, white 3 pt separators."""
    gt = slide.shapes.add_table(len(rows), len(rows[0]), Inches(x), Inches(y), Inches(w), Inches(row_h * len(rows)))
    tbl = gt.table
    tblPr = gt._element.graphic.graphicData.tbl.tblPr
    tblPr.set("firstRow", "0")
    tblPr.set("bandRow", "0")
    for j, cw in enumerate(col_w):
        tbl.columns[j].width = Emu(int(Inches(w) * cw / sum(col_w)))
    for i, row in enumerate(rows):
        tbl.rows[i].height = Inches(row_h)
        for j, v in enumerate(row):
            c = tbl.cell(i, j)
            hl = i in highlight
            fill = header_fill if i == 0 else (PALE if hl else LIGHT)
            c.margin_left = c.margin_right = Inches(0.08)
            c.margin_top = c.margin_bottom = Inches(0)
            c.vertical_anchor = MSO_ANCHOR.MIDDLE
            tf = c.text_frame
            tf.word_wrap = True
            p = tf.paragraphs[0]
            p.alignment = PP_ALIGN.RIGHT if j in right_cols else PP_ALIGN.LEFT
            run = p.add_run()
            run.text = "" if v is None else str(v)
            run.font.size = Pt(size if i else size - 1.5)
            run.font.name = BODY
            run.font.bold = i == 0 or (hl and j == 0)
            run.font.color.rgb = rgb(WHITE if i == 0 else (BURG if hl and j == 0 else DGREY))
            tcPr = c._tc.get_or_add_tcPr()
            for tag in ("a:lnL", "a:lnR", "a:lnT", "a:lnB", "a:solidFill", "a:noFill"):
                for el in tcPr.findall(qn(tag)):
                    tcPr.remove(el)
            for tag in ("a:lnL", "a:lnR", "a:lnT", "a:lnB"):
                ln = etree.SubElement(tcPr, qn(tag), w=str(38100 if tag == "a:lnB" else 0))
                if tag == "a:lnB":
                    sf = etree.SubElement(ln, qn("a:solidFill"))
                    etree.SubElement(sf, qn("a:srgbClr"), val=WHITE)
                else:
                    etree.SubElement(ln, qn("a:noFill"))
            sf = etree.SubElement(tcPr, qn("a:solidFill"))
            etree.SubElement(sf, qn("a:srgbClr"), val=fill)
    return tbl


class Deck:
    def __init__(self, template: Path | None, footer: str, month: str):
        self.footer, self.month, self.n = footer, month, 0
        self.branded = bool(template and Path(template).exists())
        if self.branded:
            self.prs = Presentation(str(template))
            self.layout = {lay.name: lay for lay in self.prs.slide_layouts}
            slides = list(self.prs.slides)
            self.cover_slide = next((s for s in slides if s.slide_layout.name.startswith("Title Slide - Photo Dark")),
                                    slides[0] if slides else None)
            ref = next((s for s in slides if any(sh.name == "Section Footer" for sh in s.shapes)), None)
            self.footer_shapes = [copy.deepcopy(sh._element) for sh in (ref.shapes if ref else [])
                                  if sh.name in ("Section Footer", "Page Number")]
            keep = self.cover_slide
            for s in slides:
                if s is not keep:
                    self._drop(s)
            if keep is not None:      # new slides are named slide<N+1>.xml: the kept one must be slide1
                keep.part.partname = PackURI("/ppt/slides/slide1.xml")
            self._replace_dates()
        else:
            self.prs = Presentation()
            self.prs.slide_width, self.prs.slide_height = W, H
            self.cover_slide, self.footer_shapes = None, []

    def _drop(self, slide):
        lst = self.prs.slides._sldIdLst
        for sid in list(lst):
            if self.prs.part.related_part(sid.rId) is slide.part:
                self.prs.part.drop_rel(sid.rId)
                lst.remove(sid)

    def _replace_dates(self):
        parts: list[Any] = list(self.prs.slide_layouts) + [self.prs.slide_master] + list(self.prs.slides)
        for part in parts:
            for sh in part.shapes:
                if sh.has_text_frame:
                    for p in sh.text_frame.paragraphs:
                        for r in p.runs:
                            for d in TEMPLATE_DATES:
                                if d in r.text:
                                    r.text = r.text.replace(d, self.month)

    def cover(self, title, subtitle):
        if self.branded and self.cover_slide is not None:
            s = self.cover_slide
            for sh in list(s.shapes):
                if sh.has_text_frame and "READ" in sh.text_frame.text.upper() and "DELETE" in sh.text_frame.text.upper():
                    sh._element.getparent().remove(sh._element)
                    continue
                if sh.is_placeholder and sh.placeholder_format.idx == 0:
                    sh.text_frame.text = title
                elif sh.is_placeholder and sh.placeholder_format.idx == 1:
                    sh.text_frame.text = subtitle
                elif sh.name == "Report Date" and sh.has_text_frame:
                    sh.text_frame.text = self.month
                elif sh.is_placeholder and sh.placeholder_format.idx == 10 and sh.has_text_frame:
                    sh.text_frame.text = "Fictional data — demonstration"
            return s
        s = self.prs.slides.add_slide(self.prs.slide_layouts[6])
        s.background.fill.solid()
        s.background.fill.fore_color.rgb = rgb(BLACK)
        box(s, L, 2.3, 9, 0.06, "", fill=BURG)
        box(s, L, 2.5, 11, 1.2, {"text": title, "size": 36, "font": HEAD, "color": WHITE}, margin=(0, 0, 0, 0))
        box(s, L, 3.8, 11, 0.8, [{"text": subtitle, "size": 16, "color": "D9D9D9"},
                                 {"text": self.month, "size": 12, "color": "BFBFBF"}], margin=(0, 0, 0, 0))
        return s

    def slide(self, title, subtitle, dark=False, sticker=None):
        self.n += 1
        if self.branded:
            lay = self.layout.get("Title Only - Black" if dark else "Title Only - White") or self.prs.slide_layouts[5]
            s = self.prs.slides.add_slide(lay)
            for ph in list(s.placeholders):
                idx = ph.placeholder_format.idx
                if idx == 0:
                    ph.text_frame.text = title
                elif idx == 15:
                    ph.text_frame.text = subtitle
                else:
                    ph._element.getparent().remove(ph._element)
            ids = [int(e.get("id")) for e in s.shapes._spTree.iter() if e.tag == qn("p:cNvPr") and e.get("id")]
            nxt = max(ids or [1]) + 1
            for el in self.footer_shapes:
                e = copy.deepcopy(el)
                for tag in ("p:custDataLst", "a:extLst"):
                    for x in e.iter(qn(tag)):
                        x.getparent().remove(x)
                cnv = e.find(".//" + qn("p:cNvPr"))
                cnv.set("id", str(nxt))
                nxt += 1
                s.shapes._spTree.append(e)
                sh = s.shapes[-1]
                txt = str(self.n + 1) if sh.name == "Page Number" else self.footer
                if sh.has_text_frame and sh.text_frame.paragraphs and sh.text_frame.paragraphs[0].runs:
                    runs = sh.text_frame.paragraphs[0].runs
                    runs[0].text = txt
                    for r in runs[1:]:
                        r.text = ""
                    if dark:
                        for r in runs:
                            r.font.color.rgb = rgb(WHITE)
                if sh.name == "Section Footer":
                    sh.width = Inches(4)
        else:
            s = self.prs.slides.add_slide(self.prs.slide_layouts[6])
            if dark:
                s.background.fill.solid()
                s.background.fill.fore_color.rgb = rgb(BLACK)
            box(s, L, 0.35, 12.3, 0.95, {"text": title, "size": 24, "font": HEAD, "color": WHITE if dark else BLACK},
                margin=(0, 0, 0, 0), anchor="b")
            box(s, L, 1.33, 12.3, 0.35, {"text": subtitle, "size": 13, "bold": True, "color": ROSE if dark else BURG},
                margin=(0, 0, 0, 0))
            box(s, L, 7.05, 9, 0.25, {"text": self.footer, "size": 8, "color": "BFBFBF" if dark else MID},
                margin=(0, 0, 0, 0))
            box(s, 11.85, 7.05, 1.0, 0.25, {"text": str(self.n + 1), "size": 8, "color": "BFBFBF" if dark else MID,
                                            "align": "r"}, margin=(0, 0, 0, 0))
        if sticker:
            box(s, 11.44, 0.14, 1.4, 0.26, {"text": sticker, "size": 8, "bold": True, "color": BURG, "align": "c"},
                line=BURG, margin=(0.04, 0.04, 0, 0), anchor="m")
        return s

    def save(self, out: Path):
        out.parent.mkdir(parents=True, exist_ok=True)
        self.prs.save(str(out))
        return out


def _style_chart(chart, legend=True):
    chart.font.size = Pt(10)
    chart.font.name = BODY
    chart.font.color.rgb = rgb(DGREY)
    chart.has_legend = legend
    if legend:
        chart.legend.position = XL_LEGEND_POSITION.BOTTOM
        chart.legend.include_in_layout = False
    va = chart.value_axis
    va.has_major_gridlines = True
    va.major_gridlines.format.line.color.rgb = rgb(HAIR)
    va.format.line.fill.background()
    va.tick_labels.font.size = Pt(9)
    ca = chart.category_axis
    ca.format.line.color.rgb = rgb(LINE)
    ca.tick_labels.font.size = Pt(9.5)


def _kpi(slide, x, y, w, h, lab, value, sub=None, fill=LIGHT, dark=False):
    fg = WHITE if dark else BLACK
    paras = [dict(label(lab), color=PINK if dark else MID),
             {"text": value, "size": 24, "font": HEAD, "color": fg, "space_after": 2}]
    if sub:
        paras.append({"text": sub, "size": 9.5, "color": PINK if dark else DGREY})
    return box(slide, x, y, w, h, paras, fill=fill, margin=(0.16, 0.12, 0.12, 0.08))


def _sowhat(slide, text_, y=6.25, h=0.5):
    return box(slide, L, y, R_EDGE - L, h, [{"text": text_, "size": 11.5, "color": WHITE}], fill=BLACK,
               anchor="m", margin=(0.18, 0.18, 0.04, 0.04))


def _projects(r: dict) -> list[dict]:
    if r.get("projects"):
        return r["projects"]
    names = {x["site_id"]: short(x["name"]) for x in r["sites"]}
    out = [dict(type="Site closure", description=f"Close {short(x['name'])} ({x['country']})", bottles=x["volume_before"],
                one_off_eur=x.get("closure_one_off_eur")) for x in r["sites"] if x["status"] == "CLOSED"]
    out += [dict(type="Volume transfer", description=f"Move {m['products']} product(s) from {names.get(m['src'], m['src'])}"
                 f" to {names.get(m['dst'], m['dst'])}", bottles=m["bottles"], one_off_eur=None)
            for m in site_transfers(r["allocation"])]
    return out


def build(results: list[dict], out: Path, template: Path | None = TEMPLATE) -> Path:
    if not results:
        raise SystemExit("No scenario results in data/scenarios — run the optimisation first.")
    stamp = results[0]["stamp"]
    deck = Deck(template, footer="Footprint redesign — scenario pack · fictional data", month=f"{datetime.now():%B %Y}")
    rec = lambda sm: val(sm, "Recurring savings before one-offs (EUR/year)") or val(sm, "Annual savings (EUR)")  # noqa: E731
    one = lambda sm: val(sm, "One-off total (EUR)") or 0  # noqa: E731
    pay = lambda sm: val(sm, "Simple payback (years)")  # noqa: E731
    yrs = lambda v: "–" if v is None else f"{v:.1f} yr"  # noqa: E731
    opti = next((r for r in results if r["scenario"] == "opti"), results[len(results) // 2])
    best = max(results, key=lambda r: rec(r["summary"]) or 0)
    today = val(opti["summary"], "Baseline annual cost (EUR)")
    n_sites = len([x for x in opti["sites"] if x["status"] != "GREENFIELD"])
    tag = lambda r: r["scenario_label"].split(" — ")[0]  # noqa: E731

    # 1. cover
    deck.cover("Bottling footprint redesign", "Scenario pack — fictional data")

    # 2. executive summary
    sm = opti["summary"]
    closed_o = [x for x in opti["sites"] if x["status"] == "CLOSED"]
    s = deck.slide(f"{tag(opti)} saves {meur(rec(sm))} cash a year by closing {len(closed_o)} of {n_sites} sites, "
                   f"for {meur(one(sm))} one-off repaid in {yrs(pay(sm))}",
                   "Executive summary", sticker=None if stamp.startswith("VALIDATED") else "Illustrative")
    rows = [["Scenario", "Recurring cash savings", "% of op. cost", "One-off cash", "Payback", "Sites", "Lines"]]
    for r in results:
        m = r["summary"]
        rows.append([r["scenario_label"], meur(rec(m)), pct(val(m, "Recurring savings (%)") or (rec(m) or 0) / today),
                     meur(one(m)), yrs(pay(m)), val(m, "Bottling sites open (before → after)"),
                     val(m, "Lines active (before → after)")])
    table(s, L, BODY_TOP, 8.2, rows, [2.6, 1.4, 1.1, 1.1, 0.9, 1.0, 1.1], right_cols=(1, 2, 3, 4),
          highlight=(results.index(opti) + 1,), row_h=0.62)
    _kpi(s, 8.9, BODY_TOP, R_EDGE - 8.9, 1.25, "Today's annual cost", meur(today),
         f"{n_sites} bottling sites · {val(sm, 'Lines active (before → after)').split(' → ')[0]} lines", fill=BURG, dark=True)
    _kpi(s, 8.9, BODY_TOP + 1.37, R_EDGE - 8.9, 1.25, "Largest cash saving", meur(rec(best["summary"])), best["scenario_label"])
    sens = opti.get("sensitivity")
    if sens:
        lo, hi = min(c["savings_pct"] for c in sens["cases"]), max(c["savings_pct"] for c in sens["cases"])
        _kpi(s, 8.9, BODY_TOP + 2.74, R_EDGE - 8.9, 1.25, f"{tag(opti)} — sensitivity range", f"{pct(lo, 0)} – {pct(hi, 0)}",
             f"{len(sens['cases'])} cases, one assumption changed each")
    _sowhat(s, "Cash view: recurring savings exclude annualised one-offs; one-off cash = closures + transfers + "
               "qualifications. Every scenario applies the same validated rules.")

    # 3. comparison chart
    s = deck.slide("Most of the cash saving is in reach without closing a site; closures add the rest at a one-off cost",
                   "Scenario comparison")
    cd = CategoryChartData()
    cd.categories = [tag(r) for r in results]
    cd.add_series("Recurring cash savings (M€ / year)", [round((rec(r["summary"]) or 0) / 1e6, 1) for r in results])
    cd.add_series("One-off cash (M€)", [round(one(r["summary"]) / 1e6, 1) for r in results])
    ch = s.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(L), Inches(BODY_TOP), Inches(8.1), Inches(4.75), cd).chart
    _style_chart(ch)
    for ser, colour in zip(ch.series, (BURG, PINK)):
        ser.format.fill.solid()
        ser.format.fill.fore_color.rgb = rgb(colour)
        ser.data_labels.show_value = True
        ser.data_labels.number_format = '#,##0'
        ser.data_labels.number_format_is_linked = False
        ser.data_labels.position = XL_LABEL_POSITION.OUTSIDE_END
        ser.data_labels.font.size = Pt(10)
    ch.plots[0].gap_width = 70
    y = BODY_TOP
    ramp = (BURG, ROSE, PINK)
    for i, r in enumerate(results[:4]):
        m = r["summary"]
        box(s, 8.85, y, 0.6, 1.05, {"text": f"{i + 1:02d}", "size": 18, "font": HEAD, "color": WHITE if i < 2 else BURG,
                                    "align": "c"}, fill=ramp[min(i, 2)], anchor="m", margin=(0, 0, 0, 0))
        box(s, 9.5, y, R_EDGE - 9.5, 1.05, [{"text": r["scenario_label"], "size": 11, "bold": True, "color": BLACK},
                                           {"text": f"sites {val(m, 'Bottling sites open (before → after)')} · payback "
                                                    f"{yrs(pay(m))}", "size": 10}],
            fill=PALE if r is opti else LIGHT, anchor="m")
        y += 1.17

    # 4+. per scenario: map, bridge, projects
    for r in results:
        m = r["summary"]
        closed = [x for x in r["sites"] if x["status"] == "CLOSED"]
        receivers = sorted([x for x in r["sites"] if site_role(x) == "receiving"],
                           key=lambda x: -(x["volume_after"] - x["volume_before"]))
        msg = (f"closes {len(closed)} site{'s' if len(closed) > 1 else ''} and consolidates onto "
               f"{', '.join(short(x['name']) for x in receivers[:3])}" if closed
               else f"keeps every site; volume moves mainly to {', '.join(short(x['name']) for x in receivers[:3])}")
        s = deck.slide(f"{tag(r)} {msg}", f"{r['scenario_label']} — footprint")
        s.shapes.add_picture(map_png(r, 8.2, 4.75), Inches(L), Inches(BODY_TOP), width=Inches(8.2))
        cx = 8.9
        _kpi(s, cx, BODY_TOP, R_EDGE - cx, 1.12, "Recurring cash savings", meur(rec(m)),
             f"net of annualised one-offs: {meur(val(m, 'Annual savings (EUR)'))}", fill=BURG, dark=True)
        _kpi(s, cx, BODY_TOP + 1.22, R_EDGE - cx, 1.12, "One-off cash", meur(one(m)), f"payback {yrs(pay(m))}")
        _kpi(s, cx, BODY_TOP + 2.44, R_EDGE - cx, 1.12, "Sites · lines", f"{val(m, 'Bottling sites open (before → after)')}",
             f"lines {val(m, 'Lines active (before → after)')}")
        box(s, cx, BODY_TOP + 3.66, R_EDGE - cx, 1.09, [dict(label("Closed"), color=BURG),
                                                         {"text": ", ".join(short(x["name"]) for x in closed) or "none",
                                                          "size": 10.5}], fill=PALE)

        s = deck.slide(_bridge_title(r, tag(r)), f"{r['scenario_label']} — annual cost by lever")
        _bridge(s, r["savings_by_lever"])
        lev = r["savings_by_lever"]
        rows = [["Lever", "Today", "Scenario", "Savings"]]
        rows += [[x["label"].replace(" (line variable × complexity)", ""), meur(x["baseline_eur"], 1),
                  meur(x["scenario_eur"], 1), meur(x["savings_eur"], 1)] for x in lev if abs(x["baseline_eur"]) + abs(x["scenario_eur"]) > 0]
        table(s, 8.2, BODY_TOP, R_EDGE - 8.2, rows, [2.4, 1, 1, 1], size=9.5, right_cols=(1, 2, 3),
              highlight=(len(rows) - 1,), row_h=0.3)

        prj = _projects(r)
        if prj:
            kinds = [("Site closure", "Closures"), ("Volume transfer", "Transfers"), ("Lines stopped", "Lines stopped"),
                     ("Greenfield opening", "Greenfields")]
            n_cl, n_tr = sum(p["type"] == "Site closure" for p in prj), sum(p["type"] == "Volume transfer" for p in prj)
            s = deck.slide(f"{tag(r)} translates into {len(prj)} projects — "
                           + (f"{n_cl} closures and {n_tr} site-to-site transfers" if n_cl else f"{n_tr} transfers, no closure"),
                           f"{r['scenario_label']} — project log (input to the roadmap)")
            top = sorted(prj, key=lambda p: (p["type"] != "Site closure", -(p.get("bottles") or 0)))[:11]
            rows = [["Type", "Project", "Bottles", "One-off cash"]]
            rows += [[p["type"], p["description"], f"{(p.get('bottles') or 0) / 1e6:,.1f} M" if p.get("bottles") else "",
                      meur(p["one_off_eur"], 1) if p.get("one_off_eur") else ""] for p in top]
            table(s, L, BODY_TOP, 8.6, rows, [1.5, 4.6, 1.1, 1.2], size=9.5, right_cols=(2, 3),
                  highlight=tuple(i + 1 for i, p in enumerate(top) if p["type"] == "Site closure"), row_h=0.36)
            y = BODY_TOP
            for i, (k, name) in enumerate(kinds):
                n_k = sum(p["type"] == k for p in prj)
                if not n_k:
                    continue
                cash = sum(p.get("one_off_eur") or 0 for p in prj if p["type"] == k)
                fill = ramp[min(i, 2)] if i < 3 else LIGHT
                dark = fill in (BURG, ROSE)
                box(s, 9.35, y, R_EDGE - 9.35, 1.0, [
                    {"text": f"{n_k}", "size": 26, "font": HEAD, "color": WHITE if dark else BURG, "space_after": 0},
                    {"text": name + (f" · {meur(cash)} one-off" if cash else ""), "size": 10.5,
                     "color": WHITE if dark else DGREY}], fill=fill, anchor="m", margin=(0.18, 0.12, 0.04, 0.04))
                y += 1.1
            box(s, L, 6.4, 8.6, 0.3, {"text": f"Full list ({len(prj)} projects) in results.xlsx → PROJECTS. Sequencing "
                                              "and phasing are set in the roadmap, not by the optimisation.",
                                      "size": 9, "color": DGREY}, margin=(0, 0, 0, 0))

    # sensitivity
    for r in results:
        sens = r.get("sensitivity")
        if not sens:
            continue
        cases = sens["cases"]
        robust = sens.get("site_robustness", [])
        always = [x["site"] for x in robust if x["closed_in_cases"] == x["cases"]]
        swing = [x["site"] for x in robust if x["closed_in_cases"] < x["cases"]]
        hold = f"; {len(always)} closures hold in every case" if robust else ""
        s = deck.slide(f"{tag(r)} stays between {pct(min(c['savings_pct'] for c in cases), 0)} and "
                       f"{pct(max(c['savings_pct'] for c in cases), 0)} savings when one assumption moves{hold}",
                       f"{r['scenario_label']} — sensitivity")
        cd = CategoryChartData()
        cd.categories = [c["case"] for c in cases][::-1]
        cd.add_series("Annual savings (%)", [round(c["savings_pct"] * 100, 1) for c in cases][::-1])
        ch = s.shapes.add_chart(XL_CHART_TYPE.BAR_CLUSTERED, Inches(L), Inches(BODY_TOP), Inches(7.6), Inches(4.75), cd).chart
        _style_chart(ch, legend=False)
        ser = ch.series[0]
        ser.format.fill.solid()
        ser.format.fill.fore_color.rgb = rgb(ROSE)
        ser.points[len(cases) - 1].format.fill.solid()
        ser.points[len(cases) - 1].format.fill.fore_color.rgb = rgb(BURG)
        ser.data_labels.show_value = True
        ser.data_labels.number_format = '0.0"%"'
        ser.data_labels.number_format_is_linked = False
        ser.data_labels.position = XL_LABEL_POSITION.OUTSIDE_END
        ch.plots[0].gap_width = 60
        box(s, 8.4, BODY_TOP, R_EDGE - 8.4, 2.25, [dict(label("Closed in every case"), color=PINK),
                                                    {"text": ", ".join(always) or "none", "size": 13, "font": HEAD,
                                                     "color": WHITE}], fill=BURG)
        box(s, 8.4, BODY_TOP + 2.37, R_EDGE - 8.4, 2.38, [dict(label("Swing sites — depend on the assumptions"), color=BURG),
                                                           {"text": ", ".join(swing) or "none", "size": 13, "font": HEAD,
                                                            "color": BLACK}], fill=PALE)

    # alternatives
    alt_rows = [["Scenario", "Footprint", "Annual cost", "vs best", "Also closes", "Keeps open"]]
    names = {x["site_id"]: short(x["name"]) for x in results[0]["sites"]}
    for r in results:
        for a in r.get("alternatives", [])[1:]:
            alt_rows.append([tag(r), a["name"].replace("alt_", "Alternative "), meur(a["annual_cost_eur"], 1),
                             f"+{pct(a['delta_vs_best_pct'], 2)}",
                             ", ".join(names.get(x, x) for x in a["also_closed_vs_best"].split(", ") if x != "-") or "–",
                             ", ".join(names.get(x, x) for x in a["kept_open_vs_best"].split(", ") if x != "-") or "–"])
    if len(alt_rows) > 1:
        worst = max(a["delta_vs_best_pct"] for r in results for a in r.get("alternatives", [])[1:])
        s = deck.slide(f"Several footprints cost within {pct(worst, 1)} of the best: choosing between them is a "
                       "business call, not an optimisation result", "Near-optimal footprints")
        table(s, L, BODY_TOP, R_EDGE - L, alt_rows, [1.2, 1.3, 1.3, 0.9, 3.2, 3.2], size=10.5, right_cols=(2, 3), row_h=0.4)
        _sowhat(s, "Differences this small are ties: decide on criteria the model does not price (people, risk, client strategy).")

    # method
    sm = opti["summary"]
    s = deck.slide("Every figure is traceable: validated rules only, one cost model, reproducible results", "Method")
    rules = [c for c in opti["constraints"] if c.get("applied")]
    rows = [["Rule", "Description"]] + [[c["constraint_id"], c["description"]] for c in rules][:12]
    table(s, L, BODY_TOP, 7.7, rows, [0.8, 6.9], size=9.5, row_h=0.32)
    cards = [("Cost model", "Fixed costs paid per open site and active line; conversion, dry goods and transport per bottle."),
             ("Consistency", f"Today's allocation costed by the model = baseline cost ({val(sm, 'Baseline check')})."),
             ("Solver", f"{val(sm, 'Solver')}; gap {pct(val(sm, 'MIP gap'), 2)}; reproducible: {val(sm, 'Reproducible')}."),
             ("Not modelled", "Distillery layer, multi-year phasing, customs duties.")]
    y = BODY_TOP
    for i, (t_, d_) in enumerate(cards):
        box(s, 8.4, y, 0.5, 1.08, {"text": f"{i + 1:02d}", "size": 14, "font": HEAD, "color": WHITE, "align": "c"},
            fill=BURG if i == 0 else DGREY, anchor="m", margin=(0, 0, 0, 0))
        box(s, 8.95, y, R_EDGE - 8.95, 1.08, [{"text": t_, "size": 11, "bold": True, "color": BLACK},
                                             {"text": d_, "size": 9.5}], fill=LIGHT, anchor="m")
        y += 1.18

    # next steps (dark)
    s = deck.slide("Four decisions before the recommendation is final", "Next steps", dark=True)
    steps = [("Ambition", "Confirm the closure ambition and the swing sites shown by the sensitivity."),
             ("One-off costs", "Replace the transfer and qualification assumptions with estimates per line moved."),
             ("Options", "Decide which options to keep: DC layer, greenfield, co-packing, line conversion."),
             ("Data", "Close the remaining items of the validation log with the client.")]
    w4 = (R_EDGE - L - 0.15 * 3) / 4
    for i, (t_, d_) in enumerate(steps):
        x = L + i * (w4 + 0.15)
        box(s, x, BODY_TOP, w4, 0.05, "", fill=ROSE)
        box(s, x, BODY_TOP + 0.05, w4, 3.2, [{"text": f"{i + 1:02d}", "size": 26, "font": HEAD, "color": ROSE},
                                            {"text": t_, "size": 15, "font": HEAD, "color": WHITE},
                                            {"text": d_, "size": 11, "color": "D9D9D9"}], fill=DARK,
            margin=(0.2, 0.2, 0.2, 0.1))
    return deck.save(out)


def _bridge_title(r: dict, tag_: str) -> str:
    lev = r["savings_by_lever"]
    top = sorted([x for x in lev if x["lever"] != "TOTAL"], key=lambda x: -x["savings_eur"])[:2]
    lc = lambda t: t[0].lower() + t[1:]  # noqa: E731
    return f"{tag_}: the saving comes mainly from {lc(top[0]['label'])} and {lc(top[1]['label'])}"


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
    gf = slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_STACKED, MX, Inches(1.95), Inches(7.5), Inches(4.8), cd)
    ch = gf.chart
    _style_chart(ch)
    ch.plots[0].gap_width = 45
    ch.plots[0].overlap = 100
    for ser, colour in zip(ch.series, (None, DGREY, BURG, PINK)):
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
        ser.data_labels.font.color.rgb = rgb(WHITE if colour in (DGREY, BURG) else TEXT)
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
