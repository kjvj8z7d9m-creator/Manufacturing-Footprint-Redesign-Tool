import { useEffect, useState } from "react";
import { fmt } from "../api";
import { useApi } from "../hooks";
import FootprintMap from "../components/FootprintMap";
import LeverChart from "../components/LeverChart";
import { ErrorBox, Kpi, Panel, Status, Table } from "../components/ui";

const val = (summary: any[], item: string) => summary.find((r) => r.item === item)?.value;

export default function Results() {
  const list = useApi<any[]>("/scenarios");
  const [name, setName] = useState<string | null>(null);
  const [variant, setVariant] = useState("best");
  useEffect(() => {
    if (!name && list.data?.length) setName(list.data.find((s) => s.name === "opti")?.name ?? list.data[0].name);
  }, [list.data, name]);
  const res = useApi<any>(name ? `/scenarios/${name}?variant=${variant}` : null);
  const meta = list.data?.find((s) => s.name === name);
  const r = res.data;
  const s = r?.summary ?? [];

  return (
    <>
      <div className="page-head">
        <h1>Results & map</h1>
        <p>Compare the scenarios, then their near-optimal alternatives (other footprints within 1 % of the best).</p>
      </div>
      <ErrorBox error={list.error ?? res.error} />
      {list.data?.length === 0 && <p>No scenario computed yet — run the optimisation from the Overview page.</p>}

      <div className="scenario-cards">
        {(list.data ?? []).map((sc) => (
          <button key={sc.name} className={`scenario-card ${sc.name === name ? "active" : ""}`}
            onClick={() => { setName(sc.name); setVariant("best"); }}>
            <div className="small muted">{sc.label}</div>
            <div className="big">{fmt.pct(sc.savings_pct)} <span className="small muted">/ year</span></div>
            <div className="small">{fmt.meur(sc.savings, 0)} savings · sites {sc.sites_open}</div>
            <div className="small muted">{sc.description}</div>
          </button>
        ))}
      </div>

      {meta && (
        <div className="row" style={{ marginBottom: 14 }}>
          <span className="muted">Variant:</span>
          <div className="tabs">
            {meta.variants.map((v: string) => (
              <button key={v} className={v === variant ? "active" : ""} onClick={() => setVariant(v)}>
                {v === "best" ? "Best" : v.replace("alt_", "Alternative ")}
              </button>
            ))}
          </div>
          {r?.stamp?.startsWith("NOT") && <span className="stamp-bad">✕ {r.stamp} — demo only</span>}
          <span className="spacer" />
          <span className="small muted">run {r?.run_at} · solver {val(s, "Solver status")} · gap {fmt.pct(val(s, "MIP gap"), 2)}
            · baseline check {val(s, "Baseline check")}</span>
        </div>
      )}

      {r && (
        <>
          <div className="kpis">
            <Kpi label="Annual savings" value={fmt.meur(val(s, "Annual savings (EUR)"), 0)}
              sub={`${fmt.pct(val(s, "Annual savings (%)"))} of ${fmt.meur(val(s, "Baseline annual cost (EUR)"), 0)}`} />
            <Kpi label="One-off costs" value={fmt.meur(val(s, "One-off total (EUR)"), 0)}
              sub={`closures ${fmt.meur(val(s, "One-off: closures (EUR)"), 0)} · transfers ${fmt.meur(val(s, "One-off: transfers (EUR)"), 0)}`} />
            <Kpi label="Simple payback" value={`${fmt.num(val(s, "Simple payback (years)"), 2)} yr`} sub="one-off / recurring savings" />
            <Kpi label="Sites open" value={val(s, "Bottling sites open (before → after)")} sub={`lines ${val(s, "Lines active (before → after)")}`} />
            <Kpi label="Volume moved" value={fmt.mbtl(val(s, "Volume transferred (bottles)"), 0)}
              sub={`max line utilisation ${fmt.pct(val(s, "Max line utilisation"), 0)}`} />
          </div>

          {r.alternatives?.length > 1 && (
            <Panel title="Near-optimal alternatives (same scenario, other footprint)">
              <Table rows={r.alternatives} onRowClick={(a) => setVariant(a.name)} rowKey={(a) => a.name} cols={[
                { key: "name", label: "Variant", render: (a) => <b>{a.name === variant ? "▸ " : ""}{a.name}</b> },
                { key: "annual_cost_eur", label: "Annual cost", align: "right", render: (a) => fmt.meur(a.annual_cost_eur) },
                { key: "delta_vs_best_eur", label: "vs best", align: "right",
                  render: (a) => `${fmt.meur(a.delta_vs_best_eur, 1)} (${fmt.pct(a.delta_vs_best_pct, 2)})` },
                { key: "sites_closed", label: "Closures", align: "right" },
                { key: "also_closed_vs_best", label: "Also closes" }, { key: "kept_open_vs_best", label: "Keeps open" },
              ]} />
            </Panel>
          )}

          <Panel title="Footprint map">
            <FootprintMap sites={r.sites} flows={r.flows} />
          </Panel>

          <div className="grid two">
            <Panel title="Annual cost by lever — baseline vs scenario">
              <LeverChart rows={r.savings_by_lever} />
            </Panel>
            <Panel title="Savings by lever">
              <Table rows={r.savings_by_lever} cols={[
                { key: "label", label: "Lever" },
                { key: "baseline_eur", label: "Baseline", align: "right", render: (x) => fmt.meur(x.baseline_eur) },
                { key: "scenario_eur", label: "Scenario", align: "right", render: (x) => fmt.meur(x.scenario_eur) },
                { key: "savings_eur", label: "Savings", align: "right", render: (x) => fmt.meur(x.savings_eur) },
              ]} />
            </Panel>
          </div>

          <Panel title="Sites — fixed-cost absorption (cost per bottle falls when a site is better filled)">
            <Table rows={r.sites} rowKey={(x) => x.site_id} cols={[
              { key: "site_id", label: "Site" }, { key: "name" }, { key: "country" },
              { key: "status", render: (x) => <Status value={x.status} /> },
              { key: "volume_before", label: "Volume before", align: "right", render: (x) => fmt.mbtl(x.volume_before) },
              { key: "volume_after", label: "after", align: "right", render: (x) => fmt.mbtl(x.volume_after) },
              { key: "utilisation_before", label: "Utilisation before", align: "right", render: (x) => fmt.pct(x.utilisation_before, 0) },
              { key: "utilisation_after", label: "after", align: "right", render: (x) => fmt.pct(x.utilisation_after, 0) },
              { key: "conversion_eur_per_bottle_before", label: "Conversion €/btl before", align: "right", render: (x) => fmt.eur(x.conversion_eur_per_bottle_before) },
              { key: "conversion_eur_per_bottle_after", label: "after", align: "right", render: (x) => fmt.eur(x.conversion_eur_per_bottle_after) },
              { key: "closure_one_off_eur", label: "Closure one-off", align: "right", render: (x) => x.closure_one_off_eur ? fmt.meur(x.closure_one_off_eur) : "" },
            ]} />
          </Panel>

          <Panel title="Largest transfers">
            <Table max={50} rows={[...r.allocation].filter((a) => a.transferred_out > 0).sort((a, b) => b.transferred_out - a.transferred_out)}
              cols={[
                { key: "product_id", label: "Product" }, { key: "brand" }, { key: "quality" }, { key: "site_id", label: "From site" },
                { key: "bottles_before", label: "Before", align: "right", render: (a) => fmt.mbtl(a.bottles_before, 2) },
                { key: "bottles_after", label: "After", align: "right", render: (a) => fmt.mbtl(a.bottles_after, 2) },
                { key: "transferred_out", label: "Moved out", align: "right", render: (a) => fmt.mbtl(a.transferred_out, 2) },
              ]} />
          </Panel>

          <Panel title="Constraints applied in this run">
            <Table rows={r.constraints.filter((c: any) => c.applied)} cols={[
              { key: "constraint_id", label: "Id" }, { key: "type" }, { key: "description" }, { key: "note" },
            ]} />
          </Panel>
        </>
      )}

      {list.data && list.data.length > 1 && (
        <Panel title="Scenario comparison (best variant of each)">
          <Table rows={list.data} onRowClick={(x) => { setName(x.name); setVariant("best"); }} cols={[
            { key: "label", label: "Scenario" },
            { key: "cost", label: "Annual cost", align: "right", render: (x) => fmt.meur(x.cost) },
            { key: "savings", label: "Savings", align: "right", render: (x) => fmt.meur(x.savings) },
            { key: "savings_pct", label: "%", align: "right", render: (x) => fmt.pct(x.savings_pct) },
            { key: "one_off", label: "One-off", align: "right", render: (x) => fmt.meur(x.one_off) },
            { key: "payback_years", label: "Payback (yr)", align: "right", render: (x) => fmt.num(x.payback_years, 2) },
            { key: "sites_open", label: "Sites" }, { key: "lines_active", label: "Lines" },
            { key: "sites_closed", label: "Closed" },
          ]} />
        </Panel>
      )}
    </>
  );
}
