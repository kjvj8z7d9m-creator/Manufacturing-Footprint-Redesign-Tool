"""Today's network for the Baseline page: nodes (with coordinates) and flows distillery → bottling site → DC.

Written into data/model/model_review.json by `backend.model.run` (keys `baseline_network`, `baseline_fg_flows`).

Volumes reconcile with the baseline: each (product, bottling site) baseline volume is split across DCs in
proportion to the site → DC flows of the cost model (`Baseline.fg_flows`, rule baseline_fg_flows), so the
bottles leaving a site equal the bottles it bottles today. A volume with no site → DC flow (product without
demand, market without DC) is kept and shown under `dc_id = null` ("no DC flow"), never dropped; a product
without distillery is shown under `distillery_id = null`. Nothing is filled: the gaps stay visible.
"""
from __future__ import annotations

from typing import Any

import pandas as pd

from .costs import Baseline, UnitCosts
from .io import Consolidated

UNASSIGNED_DC = "__no_dc__"
UNKNOWN_DISTILLERY = "__unknown_distillery__"
NODE_TYPES = ("distillery", "bottling", "dc")


def _none(v):
    return None if v in (UNASSIGNED_DC, UNKNOWN_DISTILLERY) or pd.isna(v) else v


def baseline_network(data: Consolidated, uc: UnitCosts, base: Baseline) -> dict[str, Any]:
    prods = data["products"].set_index("product_id")
    ps = base.by_product_site[["product_id", "site_id", "bottles"]].copy()
    fg = base.fg_flows.groupby(["product_id", "site_id", "dc_id"], as_index=False).bottles.sum()
    fg = fg[fg.bottles > 0]
    fg["share"] = fg.bottles / fg.groupby(["product_id", "site_id"]).bottles.transform("sum")
    f = ps.merge(fg[["product_id", "site_id", "dc_id", "share"]], on=["product_id", "site_id"], how="left")
    f["dc_id"] = f.dc_id.fillna(UNASSIGNED_DC)
    f["bottles"] = f.bottles * f.share.fillna(1.0)
    f["category"] = f.product_id.map(prods.category).fillna("unknown")
    f["liquid_type"] = f.product_id.map(prods.liquid_type).fillna("unknown")
    f["distillery_id"] = f.product_id.map(prods.distillery_id).fillna(UNKNOWN_DISTILLERY)
    keys = ["category", "liquid_type", "distillery_id", "site_id", "dc_id"]
    agg = f.groupby(keys, as_index=False).agg(bottles=("bottles", "sum"), products=("product_id", "nunique"))
    flows = [{**{k: _none(r[k]) for k in keys}, "bottles": float(r.bottles), "products": int(r.products)}
             for _, r in agg.iterrows()]

    s = data["sites"]
    used = set(agg.site_id) | set(agg.distillery_id) | set(agg.dc_id)
    nodes_df = s[s.site_type.isin(NODE_TYPES) & (s.site_id.isin(used) | (s.site_type == "bottling"))]
    by_site = base.by_site.set_index("site_id")
    nodes = []
    for _, r in nodes_df.iterrows():
        n = dict(site_id=r.site_id, name=r["name"], site_type=r.site_type, country=r.country, region=r.region,
                 lat=None if pd.isna(r.lat) else float(r.lat), lon=None if pd.isna(r.lon) else float(r.lon))
        if r.site_id in by_site.index:
            b = by_site.loc[r.site_id]
            n.update(volume_bottles=float(b.volume_bottles),
                     capacity_bottles=None if pd.isna(b.capacity_bottles) else float(b.capacity_bottles),
                     utilisation=None if pd.isna(b.utilisation) else float(b.utilisation),
                     lines=None if pd.isna(b.lines) else int(b.lines))
        nodes.append({k: (None if isinstance(v, float) and pd.isna(v) else v) for k, v in n.items()})
    return dict(nodes=nodes, flows=flows, total_bottles=float(ps.bottles.sum()),
                note="Site → DC split follows the cost model's baseline flows, scaled to each site's baseline "
                     "volume; dc_id null = volume with no DC flow (no demand or market without DC).")


def fg_flows_by_site_dc(base: Baseline) -> list[dict]:
    """The cost model's finished-goods flows (demand basis), aggregated by site → DC."""
    g = base.fg_flows.groupby(["site_id", "dc_id"], as_index=False).agg(bottles=("bottles", "sum"),
                                                                       fg_eur=("fg_eur", lambda v: v.sum(min_count=1)))
    return [dict(site_id=r.site_id, dc_id=r.dc_id, bottles=float(r.bottles),
                 fg_eur=None if pd.isna(r.fg_eur) else float(r.fg_eur)) for _, r in g.iterrows()]


# --------------------------------------------------------------------------- #
# Sankey (distillery → bottling site → DC or DC region), computed for the dashboard
# --------------------------------------------------------------------------- #
def filter_flows(flows: list[dict], category: str = "", site: str = "") -> list[dict]:
    return [f for f in flows if (not category or f["category"] == category) and (not site or f["site_id"] == site)]


def sankey(network: dict, category: str = "", site: str = "", flow_type: str = "all",
           dc_level: str = "dc") -> dict[str, Any]:
    """Nodes and links for a 3-layer Sankey. flow_type: all | bulk (distillery → site) | finished (site → DC).
    dc_level: dc | region. Link values in bottles; each layer sums to the filtered baseline volume."""
    if flow_type not in ("all", "bulk", "finished"):
        raise ValueError("flow_type must be all, bulk or finished")
    if dc_level not in ("dc", "region"):
        raise ValueError("dc_level must be dc or region")
    info = {n["site_id"]: n for n in network.get("nodes", [])}
    flows = filter_flows(network.get("flows", []), category, site)

    def label(sid, layer):
        if sid is None:
            return ("Unknown distillery" if layer == "distillery" else "No DC flow")
        if layer == "dc" and dc_level == "region":
            return f"{info.get(sid, {}).get('region') or 'Unknown region'} (DCs)"
        return info.get(sid, {}).get("name") or sid

    def node_id(sid, layer):
        if layer == "dc" and dc_level == "region" and sid is not None:
            return f"dc:{info.get(sid, {}).get('region') or '?'}"
        return f"{layer}:{sid if sid is not None else '-'}"

    nodes: dict[str, dict] = {}
    links: dict[tuple[str, str], float] = {}

    def add(sid, layer):
        k = node_id(sid, layer)
        region_node = layer == "dc" and dc_level == "region"
        nodes.setdefault(k, dict(id=k, name=label(sid, layer), layer=layer, site_id=None if region_node else sid))
        return k

    for f in flows:
        if flow_type in ("all", "bulk"):
            a, b = add(f["distillery_id"], "distillery"), add(f["site_id"], "bottling")
            links[(a, b)] = links.get((a, b), 0.0) + f["bottles"]
        if flow_type in ("all", "finished"):
            a, b = add(f["site_id"], "bottling"), add(f["dc_id"], "dc")
            links[(a, b)] = links.get((a, b), 0.0) + f["bottles"]
    order = {t: i for i, t in enumerate(NODE_TYPES)}
    node_list = sorted(nodes.values(), key=lambda n: (order[n["layer"]], n["name"]))
    return dict(nodes=node_list,
                links=[dict(source=a, target=b, value=v, flow_type="bulk" if a.startswith("distillery:") else "finished")
                       for (a, b), v in sorted(links.items(), key=lambda kv: -kv[1]) if v > 0],
                total_bottles=float(sum(f["bottles"] for f in flows)))
