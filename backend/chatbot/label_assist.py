"""Classification of unrecognised labels (VALIDATION_LOG category unrecognised_label, rule A22, validated 2026-12-22).

For each label the LLM proposes the best target — a site id of the site master (rules A10 / A11), a canonical
value of the vocabulary (A13) or an ISO2 code of the country master (A12) — with a confidence and a one-line
reason, or "no match". Every target is checked server-side against the candidate list: an unknown target is sent
back once, then rejected (never written). Nothing is written by the suggestion: `accept_label` (the consultant's
explicit act) appends the alias to config/site_aliases.csv or config/reference/vocabulary.yaml, marked
`ai_suggested` with who accepted it.

Data sent to the provider: the labels, their kind, the table and file reference where they were found, and the
candidate lists (site ids, names, cities, countries, site types; vocabulary values; country names and codes).
No cost, volume or capacity.
"""
from __future__ import annotations

import re
from pathlib import Path

import pandas as pd

from backend.ingestion import config_writers as cw
from backend.ingestion import normalize as nz

from .assist_common import NOTE, ask, confidence
from .config import LLMSettings
from .translator import ProposalError


def label_kind(item: dict, kinds: dict) -> tuple[str | None, str]:
    """(site | country | vocabulary | None, detail: the site type or the vocabulary name)."""
    k = kinds.get(str(item.get("field") or ""))
    desc = str(item.get("description") or "")
    if k == "site":
        m = re.search(r"\((bottling|distillery|dc)\)", desc)
        return k, m.group(1) if m else ""
    if k == "vocabulary":
        m = re.search(r"'(\w+)' vocabulary", desc)
        return (k, m.group(1)) if m and m.group(1) in cw.VOCAB_KINDS else (None, "")
    return k, ""


def candidates(kind: str, detail: str, sites: pd.DataFrame | None, vocab: dict, countries: pd.DataFrame) -> dict:
    """target → one-line description."""
    if kind == "site":
        if sites is None or not len(sites):
            return {}
        s = sites if not detail else sites[sites.site_type == detail]
        return {str(r.site_id): " | ".join(str(r.get(c) if pd.notna(r.get(c)) else "-")
                                           for c in ("name", "city", "country", "site_type"))
                for _, r in s.iterrows()}
    if kind == "vocabulary":
        return {str(c): ", ".join(map(str, v)) for c, v in (vocab.get(detail) or {}).items()}
    if kind == "country":
        return {str(r.iso2): f"{r.name_en} / {r.name_fr} ({r.iso3})" for _, r in countries.iterrows()}
    return {}


def _label(item: dict) -> str:
    return str(item.get("current_value") or item.get("key") or "").strip()


def prepare(items: list[dict], kinds: dict, sites, vocab, countries) -> tuple[list[dict], list[dict]]:
    """(supported labels with their candidates, unsupported items with the reason)."""
    ok, unsupported = [], []
    for it in items:
        kind, detail = label_kind(it, kinds)
        if it.get("category") != "unrecognised_label":
            unsupported.append(dict(item_id=it.get("item_id"), reason="not an unrecognised_label item"))
        elif kind is None:
            unsupported.append(dict(item_id=it["item_id"], label=_label(it),
                                    reason=f"labels of kind {it.get('field')} are not supported by the assistant"))
        elif not _label(it):
            unsupported.append(dict(item_id=it["item_id"], reason="the item carries no label"))
        else:
            cands = candidates(kind, detail, sites, vocab, countries)
            if not cands:
                unsupported.append(dict(item_id=it["item_id"], label=_label(it),
                                        reason=f"no {kind} candidates in the current data"))
                continue
            ok.append(dict(item_id=it["item_id"], label=_label(it), kind=kind, detail=detail,
                           table=it.get("table"), where=str(it.get("suggested_action") or ""), candidates=cands))
    return ok, unsupported


def build_prompt(labels: list[dict]) -> tuple[str, str]:
    system = "\n".join([
        "You match labels found in a client's files (spirits bottling network) to the reference values of a "
        "data tool. You only PROPOSE: a consultant accepts or rejects each match.",
        "Use ONLY the candidate targets listed, spelled exactly. When no candidate fits with reasonable certainty, "
        "answer target null (no match): a wrong match is worse than none. Internal codes (e.g. 3-letter site "
        "codes) may abbreviate a city.",
        "Answer with ONE JSON object only, no prose, no code fence:",
        '{"suggestions": [{"item_id": "...", "target": "..." or null, "confidence": 0-1, '
        '"reason": "one line: why this target, or why no match"}]}',
    ])
    groups: dict[tuple[str, str], list[dict]] = {}
    for lb in labels:
        groups.setdefault((lb["kind"], lb["detail"]), []).append(lb)
    parts = []
    for (kind, detail), lbs in groups.items():
        what = {"site": f"site ids{f' ({detail} sites)' if detail else ''} — id | name | city | country | type",
                "vocabulary": f"canonical values of '{detail}' — value: known variants",
                "country": "ISO2 country codes — code: names"}[kind]
        parts.append(f"Candidate {what}:")
        parts += [f"{t}: {d}" for t, d in lbs[0]["candidates"].items()]
        parts.append("Labels to match:")
        parts += [f"- item_id {lb['item_id']}: \"{lb['label']}\" (table {lb['table']}; found at {lb['where']})"
                  for lb in lbs]
        parts.append("")
    return system, "\n".join(parts)


def validate(obj: dict, labels: list[dict]) -> tuple[list[dict], list[str]]:
    """One suggestion per label; an unknown target is an error (and is rejected, never returned as a target)."""
    errors: list[str] = []
    by_id = {lb["item_id"]: lb for lb in labels}
    got: dict[str, dict] = {}
    for s in obj.get("suggestions") or []:
        if isinstance(s, dict) and s.get("item_id") in by_id:
            got[s["item_id"]] = s
    out = []
    for iid, lb in by_id.items():
        s = got.get(iid)
        row = dict(item_id=iid, label=lb["label"], kind=lb["kind"], detail=lb["detail"], target=None,
                   target_label="", confidence=None, reason="", rejected="")
        if s is None:
            errors.append(f"item {iid}: no suggestion given (answer target null for no match)")
            row["rejected"] = "no answer from the assistant"
            out.append(row)
            continue
        t = s.get("target")
        row.update(confidence=confidence(s.get("confidence")), reason=str(s.get("reason") or "")[:300])
        if t not in (None, "", "null"):
            cands = lb["candidates"]
            lower = {c.lower(): c for c in cands}
            if str(t) in cands:
                row["target"] = str(t)
            elif str(t).lower() in lower:
                row["target"] = lower[str(t).lower()]
            else:
                errors.append(f"item {iid}: '{t}' is not a candidate {lb['kind']} — use a listed value or null")
                row.update(rejected=f"the assistant proposed '{t}', which is not a known {lb['kind']}: rejected",
                           confidence=None)
            if row["target"]:
                row["target_label"] = cands[row["target"]]
        out.append(row)
    return out, errors


def suggest_labels(items: list[dict], settings: LLMSettings, cfg: dict, sites, vocab, countries) -> dict:
    lcfg = cfg.get("labels", {})
    items = items[: lcfg.get("max_labels", 40)]
    labels, unsupported = prepare(items, lcfg.get("kinds", {}), sites, vocab, countries)
    if not labels:
        raise ProposalError("none of the selected items can be matched by the assistant",
                            [f"{u['item_id']}: {u['reason']}" for u in unsupported])
    system, user = build_prompt(labels)
    rows, _, attempts = ask(settings, system, user, lambda o: validate(o, labels), "label match",
                            max_tokens=2000, partial_ok=True)
    return dict(suggestions=rows, unsupported=unsupported, attempts=attempts, model=settings.model,
                note=NOTE + " 'Accept' writes the alias (config/site_aliases.csv or vocabulary.yaml); "
                            "then run the data pipeline.")


def accept_label(item: dict, target: str, author: str, reason: str, cfg: dict, sites, countries,
                 aliases_path: Path, vocab_path: Path) -> dict:
    """Checks the target against the reference data again, then writes the alias."""
    kind, detail = label_kind(item, cfg.get("labels", {}).get("kinds", {}))
    if item.get("category") != "unrecognised_label" or kind is None:
        raise ProposalError("this item is not a label the assistant can match")
    label = _label(item)
    vocab = nz.load_vocabulary(vocab_path)
    cands = candidates(kind, detail, sites, vocab, countries)
    if target not in cands:
        raise ProposalError(f"'{target}' is not a known {kind}" + (f" ({detail})" if detail else ""))
    why = f"AI suggestion for item {item['item_id']}: {reason}".strip()
    try:
        if kind == "site":
            name = cands[target].split(" | ")[0]
            cw.append_site_alias(aliases_path, label, target, name, author, why)
            where = aliases_path.name
        elif kind == "vocabulary":
            cw.add_vocabulary_variant(vocab_path, detail, target, label, author, why)
            where = f"{vocab_path.name} ({detail})"
        else:
            cw.add_country_alias(vocab_path, label, target, set(countries.iso2), author, why)
            where = f"{vocab_path.name} (country_aliases)"
    except cw.ConfigWriteError as e:
        raise ProposalError(str(e)) from e
    nz.vocabulary.cache_clear()
    return dict(item_id=item["item_id"], label=label, target=target, written_to=where,
                note=f"'{label}' → {target} saved in {where} (marked ai_suggested). Run the data pipeline to apply it.")
