"""Greenfield focus region — scoring maths (pure functions, no I/O).

Inputs: the criteria of config/greenfield_focus.yaml, the weights of a study and a candidates × criteria table of
values (NaN = missing, never filled).

1. Criterion score 0–100 per candidate:
   - `minmax`: (v − min) / (max − min) across the candidates that have a value (best = 100, worst = 0; reversed for
     `lower_is_better`). No spread (one value, or all equal) → `no_spread_score` (neutral, config).
   - `thresholds`: step scale [[threshold, score], ...] (see the config file).
2. Effective weight of a criterion = group share × criterion share inside its group (both normalised; total 100 %).
3. Total score of a candidate = Σ w·s / Σ w over the criteria WITH a value (missing values are left out, not filled);
   coverage = Σ w (with a value) / Σ w (all). Group score: same formula inside the group. Contribution of a group to
   the total (stacked bars) = Σ_group w·s / Σ_all-available w, so the contributions add up to the total.
4. Ranking by total score (ties: higher coverage, then candidate id).
5. Robustness: Monte-Carlo draws (seeded) multiplying every group and criterion weight by U(1 − p, 1 + p) → share
   of draws where each candidate ranks first, rank range; and, for each group and criterion, the share of the total
   weight at which the winner would change (others scaled proportionally).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

DIRECTIONS = ("higher_is_better", "lower_is_better")
SCORINGS = ("minmax", "thresholds")


@dataclass(frozen=True)
class Criterion:
    id: str
    label: str
    group: str
    unit: str
    direction: str
    weight: float
    scoring: str = "minmax"
    thresholds: tuple[tuple[float, float], ...] = ()
    definition: str = ""


@dataclass(frozen=True)
class Group:
    id: str
    label: str
    weight: float


def parse_criteria(cfg: dict) -> tuple[list[Group], list[Criterion]]:
    """Groups and criteria of config/greenfield_focus.yaml, checked (ValueError on a bad entry)."""
    groups, crits, seen = [], [], set()
    for g in cfg.get("groups") or []:
        groups.append(Group(str(g["id"]), str(g.get("label", g["id"])), float(g.get("weight", 0))))
        for c in g.get("criteria") or []:
            cid = str(c["id"])
            if cid in seen:
                raise ValueError(f"criterion id '{cid}' defined twice")
            seen.add(cid)
            direction, scoring = c.get("direction", "higher_is_better"), c.get("scoring", "minmax")
            if direction not in DIRECTIONS:
                raise ValueError(f"criterion '{cid}': direction must be one of {DIRECTIONS}")
            if scoring not in SCORINGS:
                raise ValueError(f"criterion '{cid}': scoring must be one of {SCORINGS}")
            th = tuple((float(a), float(b)) for a, b in (c.get("thresholds") or []))
            if scoring == "thresholds" and not th:
                raise ValueError(f"criterion '{cid}': scoring 'thresholds' needs a thresholds list")
            crits.append(Criterion(cid, str(c.get("label", cid)), groups[-1].id, str(c.get("unit", "")), direction,
                                   float(c.get("weight", 0)), scoring, th, str(c.get("definition", ""))))
    if not crits:
        raise ValueError("no criterion defined")
    return groups, crits


def effective_weights(groups: list[Group], crits: list[Criterion], group_w: dict | None = None,
                      crit_w: dict | None = None) -> pd.Series:
    """Effective weight of every criterion (sums to 1, or 0 everywhere if all weights are 0)."""
    gw = {g.id: max(0.0, float((group_w or {}).get(g.id, g.weight))) for g in groups}
    cw = {c.id: max(0.0, float((crit_w or {}).get(c.id, c.weight))) for c in crits}
    in_group = {g.id: sum(cw[c.id] for c in crits if c.group == g.id) for g in groups}
    g_tot = sum(w for gid, w in gw.items() if in_group[gid] > 0)
    out = {}
    for c in crits:
        share_g = gw[c.group] / g_tot if g_tot > 0 and in_group[c.group] > 0 else 0.0
        out[c.id] = share_g * (cw[c.id] / in_group[c.group] if in_group[c.group] > 0 else 0.0)
    return pd.Series(out, dtype=float)


def criterion_scores(values: pd.DataFrame, crits: list[Criterion], no_spread_score: float = 50.0) -> pd.DataFrame:
    """Candidates × criteria scores 0–100 (NaN where the value is missing)."""
    out = pd.DataFrame(index=values.index, columns=[c.id for c in crits], dtype=float)
    for c in crits:
        v = pd.to_numeric(values[c.id], errors="coerce") if c.id in values else pd.Series(np.nan, index=values.index)
        if c.scoring == "thresholds":
            th = sorted(c.thresholds)

            def step(x: float, th=th, c=c) -> float:
                if pd.isna(x):
                    return np.nan
                ok = [s for t, s in th if (x >= t if c.direction == "higher_is_better" else x <= t)]
                return float(max(ok)) if ok else 0.0
            out[c.id] = v.map(step)
            continue
        lo, hi = v.min(), v.max()
        if v.notna().sum() == 0:
            out[c.id] = np.nan
        elif hi - lo <= 1e-12:
            out[c.id] = v.where(v.isna(), float(no_spread_score))
        else:
            s = (v - lo) / (hi - lo) * 100.0
            out[c.id] = s if c.direction == "higher_is_better" else 100.0 - s
    return out


def _totals(S: np.ndarray, W: np.ndarray) -> np.ndarray:
    """S: candidates × criteria (NaN = missing); W: draws × criteria → draws × candidates totals (NaN if no value)."""
    avail = ~np.isnan(S)
    num = W @ np.where(avail, S, 0.0).T
    den = W @ avail.T.astype(float)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(den > 0, num / den, np.nan)


def _rank(totals: np.ndarray, coverage: np.ndarray, ids: list[str]) -> np.ndarray:
    """Ranks (1 = best) per row of `totals` (draws × candidates); NaN totals last."""
    order_ids = np.argsort(np.argsort(np.array(ids)))
    t = np.where(np.isnan(totals), -np.inf, totals)
    ranks = np.empty_like(t, dtype=int)
    for i in range(t.shape[0]):
        o = np.lexsort((order_ids, -coverage, -t[i]))
        ranks[i, o] = np.arange(1, t.shape[1] + 1)
    return ranks


@dataclass
class Scorecard:
    weights: pd.DataFrame        # criterion rows: group, label, weight_input, effective_weight
    group_weights: pd.DataFrame  # group rows: weight_input, share
    scores: pd.DataFrame         # candidates × criteria, 0–100
    candidates: pd.DataFrame     # candidate rows: total, rank, coverage, group scores and contributions
    missing: pd.DataFrame        # items to collect: candidate_id, criterion_id, ...


def score(values: pd.DataFrame, groups: list[Group], crits: list[Criterion], group_w: dict | None = None,
          crit_w: dict | None = None, no_spread_score: float = 50.0, min_coverage: float = 0.6) -> Scorecard:
    """`values`: index = candidate_id, one column per criterion id (NaN = missing)."""
    w = effective_weights(groups, crits, group_w, crit_w)
    S = criterion_scores(values, crits, no_spread_score)
    ids = list(values.index.astype(str))
    Sm = S[w.index].to_numpy(dtype=float)
    avail = ~np.isnan(Sm)
    wv = w.to_numpy()
    total = _totals(Sm, wv[None, :])[0] if len(ids) else np.array([])
    coverage = (avail * wv).sum(axis=1) / wv.sum() if wv.sum() > 0 else np.zeros(len(ids))
    ranks = _rank(total[None, :], coverage, ids)[0] if len(ids) else np.array([], dtype=int)
    cand = pd.DataFrame(dict(candidate_id=ids, total_score=total, rank=ranks, coverage=coverage,
                             n_missing=(~avail & (wv > 0)).sum(axis=1)))
    cand["low_coverage"] = cand.coverage < float(min_coverage)
    den = (avail * wv).sum(axis=1)
    for g in groups:
        m = np.array([c.group == g.id for c in crits])
        gw_num = (np.where(avail[:, m], Sm[:, m], 0.0) * wv[m]).sum(axis=1)
        gw_den = (avail[:, m] * wv[m]).sum(axis=1)
        with np.errstate(invalid="ignore", divide="ignore"):
            cand[f"score_{g.id}"] = np.where(gw_den > 0, gw_num / gw_den, np.nan)
            cand[f"contrib_{g.id}"] = np.where(den > 0, gw_num / den, np.nan)
    gw_in = {g.id: max(0.0, float((group_w or {}).get(g.id, g.weight))) for g in groups}
    gsh = w.groupby(pd.Series({c.id: c.group for c in crits})).sum()
    gdf = pd.DataFrame([dict(group_id=g.id, label=g.label, weight_input=gw_in[g.id], share=float(gsh.get(g.id, 0.0)))
                        for g in groups])
    wdf = pd.DataFrame([dict(criterion_id=c.id, group_id=c.group, label=c.label, unit=c.unit, direction=c.direction,
                             scoring=c.scoring,
                             weight_input=max(0.0, float((crit_w or {}).get(c.id, c.weight))),
                             effective_weight=float(w[c.id])) for c in crits])
    miss = [dict(candidate_id=cid, criterion_id=c.id, criterion=c.label, group_id=c.group, unit=c.unit,
                 effective_weight=float(w[c.id]), definition=c.definition)
            for i, cid in enumerate(ids) for j, c in enumerate(crits) if not avail[i, j] and w[c.id] > 0]
    miss_df = pd.DataFrame(miss, columns=["candidate_id", "criterion_id", "criterion", "group_id", "unit",
                                          "effective_weight", "definition"])
    return Scorecard(wdf, gdf, S, cand.sort_values("rank").reset_index(drop=True), miss_df)


def robustness(values: pd.DataFrame, groups: list[Group], crits: list[Criterion], group_w: dict | None = None,
               crit_w: dict | None = None, draws: int = 500, perturbation: float = 0.25, seed: int = 42,
               no_spread_score: float = 50.0, flip_step: float = 0.01) -> dict[str, pd.DataFrame]:
    """Monte-Carlo perturbation of the weights (deterministic with `seed`) and winner-flip thresholds."""
    ids = list(values.index.astype(str))
    S = criterion_scores(values, crits, no_spread_score)
    base_w = effective_weights(groups, crits, group_w, crit_w)
    Sm = S[base_w.index].to_numpy(dtype=float)
    avail = ~np.isnan(Sm)
    cov = (avail * base_w.to_numpy()).sum(axis=1)
    empty = dict(draws=pd.DataFrame(columns=["candidate_id", "share_first", "rank_min", "rank_max", "rank_median"]),
                 flips=pd.DataFrame(columns=["kind", "id", "label", "current_share", "flip_share", "new_winner"]))
    if not ids or base_w.sum() <= 0:
        return empty
    rng = np.random.default_rng(int(seed))
    p = float(perturbation)
    gw0 = np.array([max(0.0, float((group_w or {}).get(g.id, g.weight))) for g in groups])
    cw0 = np.array([max(0.0, float((crit_w or {}).get(c.id, c.weight))) for c in crits])
    gidx = np.array([[g.id for g in groups].index(c.group) for c in crits])
    n = int(draws)
    gwd = gw0[None, :] * rng.uniform(1 - p, 1 + p, size=(n, len(groups)))
    cwd = cw0[None, :] * rng.uniform(1 - p, 1 + p, size=(n, len(crits)))
    # normalise: criterion share inside its group × group share
    in_g = np.zeros((n, len(groups)))
    np.add.at(in_g.T, gidx, cwd.T)
    has = in_g > 0
    g_tot = (gwd * has).sum(axis=1, keepdims=True)
    with np.errstate(invalid="ignore", divide="ignore"):
        Wd = np.where(has[:, gidx], (gwd / g_tot)[:, gidx] * cwd / in_g[:, gidx], 0.0)
    Wd = np.nan_to_num(Wd)
    ranks = _rank(_totals(Sm, Wd), cov, ids)
    d = pd.DataFrame(dict(candidate_id=ids, share_first=(ranks == 1).mean(axis=0), rank_min=ranks.min(axis=0),
                          rank_max=ranks.max(axis=0), rank_median=np.median(ranks, axis=0)))

    # winner flips: one item's share of the total weight scanned from 0 to 100 %, the others scaled proportionally
    w0 = base_w.to_numpy()
    winner = ids[int(np.argmin(_rank(_totals(Sm, w0[None, :]), cov, ids)[0]))]
    items = [("group", g.id, g.label, np.array([c.group == g.id for c in crits])) for g in groups]
    items += [("criterion", c.id, c.label, np.array([x.id == c.id for x in crits])) for c in crits]
    steps = np.round(np.arange(0.0, 1.0 + 1e-9, float(flip_step)), 6)
    rows = []
    for kind, iid, label, m in items:
        cur = float(w0[m].sum())
        inside, outside = w0 * m, w0 * ~m
        if cur <= 0 and inside.sum() == 0:
            # an item weighted 0: spread its share evenly over its criteria
            inside = m.astype(float)
        si, so = inside.sum(), outside.sum()
        if si <= 0 or so <= 0:
            rows.append(dict(kind=kind, id=iid, label=label, current_share=cur, flip_share=np.nan, new_winner=None))
            continue
        W = steps[:, None] * (inside / si)[None, :] + (1 - steps)[:, None] * (outside / so)[None, :]
        rk = _rank(_totals(Sm, W), cov, ids)
        win = [ids[int(np.argmin(r))] for r in rk]
        best, nw = np.nan, None
        for t, wnr in zip(steps, win, strict=True):
            if wnr != winner and (np.isnan(best) or abs(t - cur) < abs(best - cur)):
                best, nw = float(t), wnr
        rows.append(dict(kind=kind, id=iid, label=label, current_share=cur, flip_share=best, new_winner=nw))
    return dict(draws=d, flips=pd.DataFrame(rows))
