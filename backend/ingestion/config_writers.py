"""Writers for the ingestion configuration, used when a consultant ACCEPTS an AI suggestion (rule A22, validated 2026-12-22).

Each writer appends to a file of `config/` without rewriting what is already there (comments and layout are kept),
re-reads the file to check it is still valid and restores the previous content otherwise:

- `append_mapping_sources`  → config/mapping.yaml         (a commented YAML block at the end of `sources:`)
- `append_site_alias`       → config/site_aliases.csv     (one row, `comment` starting with `ai_suggested`)
- `add_vocabulary_variant`  → config/reference/vocabulary.yaml (a variant added to a canonical value + a comment line)
- `add_country_alias`       → config/reference/vocabulary.yaml (`country_aliases:` section, kept last in the file)

Nothing here is called by the pipeline: these files are then read by the next ingestion run, as usual.
"""
from __future__ import annotations

import csv
import json
import re
from datetime import date
from pathlib import Path

import pandas as pd
import yaml

from . import normalize as nz

AI_MARK = "ai_suggested"


class ConfigWriteError(ValueError):
    pass


def _clean(s: str, n: int = 200) -> str:
    """One line of text, safe in a comment or a CSV cell."""
    return re.sub(r"\s+", " ", str(s or "")).strip()[:n]


def _accepted(author: str) -> str:
    author = _clean(author, 80)
    if not author:
        raise ConfigWriteError("author is required")
    return f"accepted by {author} on {date.today().isoformat()}"


def _append_checked(path: Path, text: str, check) -> None:
    """Appends `text`, then `check(parsed_yaml)`; restores the file when the check fails."""
    before = path.read_text(encoding="utf-8")
    sep = "" if before.endswith("\n") else "\n"
    path.write_text(before + sep + text, encoding="utf-8")
    try:
        check(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
    except Exception as e:  # noqa: BLE001 — any failure restores the file
        path.write_text(before, encoding="utf-8")
        raise ConfigWriteError(f"{path.name} not changed: {e}") from e


# --------------------------------------------------------------------------- #
# mapping.yaml
# --------------------------------------------------------------------------- #
def _flow(v) -> str:
    if isinstance(v, dict):
        return yaml.safe_dump(v, default_flow_style=True, sort_keys=False, width=10**6, allow_unicode=True).strip()
    if isinstance(v, (bool, int, float)):
        return json.dumps(v)
    return json.dumps(str(v), ensure_ascii=False)   # a JSON string is a valid YAML double-quoted scalar


SOURCE_ORDER = ("id", "source_type", "table", "file", "csv", "sheet", "header_row", "sheet_scale", "drop_rows",
                "dedupe_exact")


def mapping_block(sources: list[dict], author: str, note: str = "") -> str:
    lines = ["", f"  # proposed by AI assistant, {_accepted(author)}"]
    if note:
        lines.append(f"  # {_clean(note, 300)}")
    for s in sources:
        first = True
        for k in SOURCE_ORDER:
            if k not in s or s[k] is None:
                continue
            lines.append(f"  {'- ' if first else '  '}{k}: {_flow(s[k])}")
            first = False
        lines.append("    columns:")
        for f, rule in s["columns"].items():
            lines.append(f"      {f}: {_flow(rule)}")
    return "\n".join(lines) + "\n"


def append_mapping_sources(path: Path | str, sources: list[dict], author: str, note: str = "") -> str:
    """Appends the source entries at the end of `sources:` (the last key of the file). Returns the block written."""
    path = Path(path)
    current = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    have = {s.get("id") for s in current.get("sources", [])}
    dup = [s["id"] for s in sources if s["id"] in have]
    if dup:
        raise ConfigWriteError(f"source id already in the mapping: {', '.join(dup)}")
    block = mapping_block(sources, author, note)

    def check(parsed):
        got = {s.get("id"): s for s in parsed.get("sources", [])}
        for s in sources:
            if s["id"] not in got:
                raise ValueError("`sources:` is not the last section of the file — add the block by hand")
            if got[s["id"]].get("columns") != s["columns"]:
                raise ValueError(f"source {s['id']} not read back identically")
        if len(parsed.get("sources", [])) != len(current.get("sources", [])) + len(sources):
            raise ValueError("unexpected number of sources after the append")

    _append_checked(path, block, check)
    return block


# --------------------------------------------------------------------------- #
# site_aliases.csv
# --------------------------------------------------------------------------- #
ALIAS_COLUMNS = ["label_in_client_file", "site_id", "site_name", "comment"]


def append_site_alias(path: Path | str, label: str, site_id: str, site_name: str, author: str, reason: str) -> dict:
    path = Path(path)
    label = str(label).strip()
    if not label:
        raise ConfigWriteError("empty label")
    if nz.norm_text(label) in {nz.norm_text(k) for k in nz.load_site_aliases(path)}:
        raise ConfigWriteError(f"'{label}' is already in {path.name}")
    row = dict(label_in_client_file=label, site_id=site_id, site_name=_clean(site_name, 80),
               comment=f"{AI_MARK}: {_accepted(author)} — {_clean(reason)}")
    new = not path.exists() or path.stat().st_size == 0
    if not new and not path.read_bytes().endswith(b"\n"):
        with path.open("a", encoding="utf-8", newline="") as f:
            f.write("\n")
    with path.open("a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=ALIAS_COLUMNS, lineterminator="\n")
        if new:
            w.writeheader()
        w.writerow(row)
    df = pd.read_csv(path, dtype=str, keep_default_na=False)   # the loader must still read it
    if list(df.columns)[:2] != ALIAS_COLUMNS[:2]:
        raise ConfigWriteError(f"{path.name}: unexpected header")
    return row


# --------------------------------------------------------------------------- #
# vocabulary.yaml
# --------------------------------------------------------------------------- #
VOCAB_KINDS = ("quality", "category", "liquid_type", "flow_type")


def add_vocabulary_variant(path: Path | str, kind: str, canonical: str, variant: str, author: str,
                           reason: str) -> str:
    """Adds `variant` (normalised) to the one-line list of `canonical` in section `kind`, with a comment line above."""
    path = Path(path)
    if kind not in VOCAB_KINDS:
        raise ConfigWriteError(f"unknown vocabulary '{kind}'")
    vocab = nz.load_vocabulary(path)
    if canonical not in (vocab.get(kind) or {}):
        raise ConfigWriteError(f"'{canonical}' is not a {kind} of the vocabulary")
    v = nz.norm_text(variant)
    if not v:
        raise ConfigWriteError("empty label")
    for can, variants in vocab[kind].items():
        if v == nz.norm_text(can) or v in {nz.norm_text(x) for x in variants}:
            raise ConfigWriteError(f"'{variant}' is already a variant of {kind} {can}")
    before = path.read_text(encoding="utf-8")
    lines = before.splitlines(keepends=True)
    try:
        start = next(i for i, ln in enumerate(lines) if re.match(rf"^{re.escape(kind)}:\s*(#.*)?$", ln))
    except StopIteration as e:
        raise ConfigWriteError(f"section '{kind}:' not found") from e
    pat = re.compile(rf"^(\s+){re.escape(canonical)}:\s*\[(.*)\]\s*(#.*)?$")
    idx = None
    for i in range(start + 1, len(lines)):
        if re.match(r"^\S", lines[i]):        # next top-level section
            break
        if pat.match(lines[i].rstrip("\n")):
            idx = i
            break
    if idx is None:
        raise ConfigWriteError(f"the variants of {kind} {canonical} are not on one line — add it by hand")
    m = pat.match(lines[idx].rstrip("\n"))
    assert m is not None
    indent, items, comment = m.group(1), m.group(2).strip(), m.group(3)
    items = f"{items}, {json.dumps(v)}" if items else json.dumps(v)
    lines[idx] = f"{indent}{canonical}: [{items}]" + (f"  {comment}" if comment else "") + "\n"
    lines.insert(idx, f"{indent}# {AI_MARK}: \"{v}\" → {canonical}, {_accepted(author)} — {_clean(reason)}\n")
    path.write_text("".join(lines), encoding="utf-8")
    try:
        check = nz.load_vocabulary(path)
        if v not in check[kind][canonical]:
            raise ValueError("variant not read back")
    except Exception as e:  # noqa: BLE001
        path.write_text(before, encoding="utf-8")
        raise ConfigWriteError(f"{path.name} not changed: {e}") from e
    return v


def add_country_alias(path: Path | str, label: str, iso2: str, known_iso2: set[str], author: str,
                      reason: str) -> str:
    """Appends `"label": ISO2` to the `country_aliases:` section, which must be the last section of the file."""
    path = Path(path)
    if iso2 not in known_iso2:
        raise ConfigWriteError(f"'{iso2}' is not an ISO2 code of the country master")
    key = nz.norm_text(label)
    if not key:
        raise ConfigWriteError("empty label")
    vocab = nz.load_vocabulary(path)
    if "country_aliases" not in vocab:
        _append_checked(path, "\n# Country labels → ISO2 (rule A22, validated 2026-12-22). Keep this section LAST.\n"
                              "country_aliases:\n", lambda p: None)
        vocab = nz.load_vocabulary(path)
    if key in {nz.norm_text(k) for k in (vocab.get("country_aliases") or {})}:
        raise ConfigWriteError(f"'{label}' is already a country alias")
    text = f"  {json.dumps(key)}: {json.dumps(iso2)}   # {AI_MARK}: {_accepted(author)} — {_clean(reason)}\n"

    def check(parsed):
        if (parsed.get("country_aliases") or {}).get(key) != iso2:
            raise ValueError("`country_aliases:` is not the last section of the file — add the alias by hand")

    _append_checked(path, text, check)
    return key
