"""P3 entry point: constraint register + cost model → model review Excel.

Usage (from the repo root, after ingestion and quality):
    python -m backend.model.run

Writes data/model/model_review.xlsx and data/model/model_review.json (read by the dashboard later):
- READINESS          can the optimisation run? (quality status + constraint feasibility)
- CONSTRAINTS        the register, with status and the effect of every rule (preview for non-validated ones)
- CONSTRAINT_CHECKS  feasibility / consistency issues raised by the constraints
- ASSUMPTIONS        every assumption in one place: data completion, cost model rules, parameters
- BASELINE_TOTALS    baseline (as-is) annual cost by component, with coverage
- BASELINE_BY_SITE   cost by site and component, utilisation, fixed / variable cost per bottle
- ABSORPTION_CURVE   conversion cost per bottle of each site as a function of utilisation
- COST_GAPS          inputs missing to compute a cost (never filled silently)
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

import pandas as pd
import yaml
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from backend.paths import data_dir, display, sub

from .constraints import compile_constraints, load_register
from .costs import baseline_cost, load_cost_rules, unit_costs
from .io import ROOT, load_consolidated
from .network import baseline_network, fg_flows_by_site_dc

DEFAULT_XLSX = sub(data_dir(), "consolidated") / "consolidated.xlsx"
DEFAULT_OUT = sub(data_dir(), "model")

HEADER_FILL = PatternFill("solid", fgColor="1F3864")
STATUS_FILL = {"validated": "C6EFCE", "proposed": "FFE699", "to_validate": "FFE699", "disabled": "D9D9D9",
               "rejected": "F8CBAD", "blocking": "F8CBAD", "warning": "FFE699", "info": "DDEBF7"}


def assumptions_table(data, uc) -> pd.DataFrame:
    rows = []
    cfg = yaml.safe_load((ROOT / "config" / "assumptions.yaml").read_text(encoding="utf-8")) or {}
    lin = data.controls.get("_lineage", pd.DataFrame(columns=["source_type", "source_id"]))
    used = lin[lin.source_type == "assumption"].groupby("source_id").size() if len(lin) else pd.Series(dtype=int)
    for target, rule in (cfg.get("fill") or {}).items():
        values = rule.get("values") or rule.get("factors") or rule.get("value")
        rows.append(dict(area="data completion", item=target, value=json.dumps(values, ensure_ascii=False),
                         rationale=rule.get("rationale", ""), owner=rule.get("owner", ""), status="to_validate",
                         rows_affected=int(used.get(f"assumptions.yaml:{target}", 0)),
                         source="config/assumptions.yaml"))
    rows.append(dict(area="data completion", item="default_liters_per_bottle",
                     value=str(cfg.get("default_liters_per_bottle")),
                     rationale="Fallback bottle size to convert litres / cases into bottles", owner="client",
                     status="to_validate", rows_affected=None, source="config/assumptions.yaml"))
    for name, r in (load_cost_rules().get("rules") or {}).items():
        rows.append(dict(area="cost model", item=name, value="", rationale=" ".join(str(r.get("statement", "")).split()),
                         owner=r.get("owner", ""), status=r.get("status", "to_validate"), rows_affected=None,
                         source="config/cost_model.yaml" + (f" — {r['source']}" if r.get("source") else "")))
    for k, v in uc.params.items():
        rows.append(dict(area="parameters", item=k, value=str(v), rationale="", owner="consultant",
                         status="to_validate", rows_affected=None, source="parameters table (template)"))
    rows.append(dict(area="parameters", item="annualisation_factor", value=f"{uc.annualisation:.4f}",
                     rationale="Share of a one-off cost counted each year (derived from the parameters)",
                     owner="consultant", status="derived", rows_affected=None, source="computed"))
    return pd.DataFrame(rows)


def _write(xw, name: str, df: pd.DataFrame, status_col: str | None = None, widths: dict | None = None):
    df.to_excel(xw, sheet_name=name, index=False)
    ws = xw.sheets[name]
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = HEADER_FILL
    for j, col in enumerate(df.columns, start=1):
        w = (widths or {}).get(col)
        if w is None:
            sample = df[col].astype(str).head(100)
            w = min(70, max(len(str(col)), *(sample.str.len().tolist() or [0])) + 2)
        ws.column_dimensions[get_column_letter(j)].width = w
    if status_col and status_col in df.columns:
        j = list(df.columns).index(status_col) + 1
        for i, v in enumerate(df[status_col], start=2):
            if v in STATUS_FILL:
                ws.cell(row=i, column=j).fill = PatternFill("solid", fgColor=STATUS_FILL[v])
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = ws.dimensions


def run(xlsx: Path | str = DEFAULT_XLSX,
        out_dir: Path | str = DEFAULT_OUT, register_path: Path | str | None = None) -> dict:
    data = load_consolidated(xlsx)
    reg = load_register(register_path) if register_path else load_register()
    comp = compile_constraints(data, reg)
    uc = unit_costs(data)
    base = baseline_cost(data, uc)

    qa_path = Path(xlsx).with_name("qa_report.json")
    qa_status = json.loads(qa_path.read_text(encoding="utf-8"))["status"] if qa_path.exists() else "unknown"
    n_block_constraints = int((comp.findings.severity == "blocking").sum()) if len(comp.findings) else 0
    ready = qa_status != "blocking" and n_block_constraints == 0
    readiness = pd.DataFrame([
        dict(check="Data quality status", result=qa_status, detail="see VALIDATION_LOG in the consolidated Excel"),
        dict(check="Blocking constraint issues", result=n_block_constraints, detail="see CONSTRAINT_CHECKS"),
        dict(check="Unreadable constraints", result=len(reg.errors), detail="see CONSTRAINT_CHECKS"),
        dict(check="Constraints applied (validated)", result=int(comp.impact.applied.sum()), detail=""),
        dict(check="Constraints awaiting validation (proposed)", result=int((comp.impact.status == "proposed").sum()),
             detail="not applied until validated in config/constraints.yaml"),
        dict(check="Forbidden product × line pairs", result=len(comp.forbidden), detail=""),
        dict(check="Sites locked open", result=", ".join(sorted(comp.locked_open)) or "-", detail=""),
        dict(check="Options", result=", ".join(f"{k}={v}" for k, v in comp.options.items()), detail=""),
        dict(check="Baseline sites with a complete cost", result=f"{int(base.by_site.complete.sum())} / {len(base.by_site)}",
             detail="see COST_GAPS"),
        dict(check="READY TO OPTIMISE", result="YES" if ready else "NO",
             detail="The optimisation (P4) refuses to run until this is YES"),
        dict(check="Generated on", result=datetime.now().strftime("%Y-%m-%d %H:%M"), detail=""),
    ])

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "model_review.xlsx"
    assumptions = assumptions_table(data, uc)
    with pd.ExcelWriter(path, engine="openpyxl") as xw:
        _write(xw, "READINESS", readiness, widths={"check": 44, "result": 40, "detail": 70})
        _write(xw, "CONSTRAINTS", comp.impact, "status", widths={"description": 70, "note": 30})
        _write(xw, "CONSTRAINT_CHECKS", comp.findings, "severity", widths={"message": 90})
        _write(xw, "ASSUMPTIONS", assumptions, "status", widths={"value": 50, "rationale": 90, "source": 40})
        _write(xw, "BASELINE_TOTALS", base.totals)
        _write(xw, "BASELINE_BY_SITE", base.by_site.round(4))
        _write(xw, "ABSORPTION_CURVE", base.absorption_curve.round(4))
        _write(xw, "COST_GAPS", uc.gaps, widths={"message": 70})

    summary = dict(ready=ready, quality_status=qa_status, readiness=readiness.to_dict("records"),
                   constraints=comp.impact.to_dict("records"), constraint_checks=comp.findings.to_dict("records"),
                   assumptions=assumptions.to_dict("records"), baseline_totals=base.totals.to_dict("records"),
                   baseline_by_site=base.by_site.to_dict("records"),
                   baseline_network=baseline_network(data, uc, base), baseline_fg_flows=fg_flows_by_site_dc(base))
    (out_dir / "model_review.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1, default=str),
                                                encoding="utf-8")
    return dict(path=path, ready=ready, readiness=readiness, compiled=comp, baseline=base, unit_costs=uc, data=data,
                quality_status=qa_status)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Constraint register + cost model review")
    ap.add_argument("--xlsx", default=str(DEFAULT_XLSX))
    args = ap.parse_args(argv)
    res = run(args.xlsx)
    print(f"Model review: {display(Path(res['path']))}")
    print(res["readiness"].to_string(index=False))
    print()
    print(res["baseline"].totals.assign(M_eur=lambda d: (d.eur_known_sites / 1e6).round(1))
          [["component", "M_eur", "coverage_pct"]].to_string(index=False))


if __name__ == "__main__":
    main()
