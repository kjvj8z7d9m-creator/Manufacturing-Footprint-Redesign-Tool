import { useEffect, useMemo, useState } from "react";
import { fmt } from "../api";
import { useApi } from "../hooks";
import FootprintMap, { ROLE_LABEL, siteRole, siteTransfers } from "../components/FootprintMap";
import SavingsBridge from "../components/SavingsBridge";
import Sensitivity from "../components/Sensitivity";
import { OPEN_RUN_KEY } from "./Library";
import { Badge, ErrorBox, Insight, Kpi, PageHead, Panel, Status, Table } from "../components/ui";

const val = (summary: any[], item: string) => summary.find((r) => r.item === item)?.value;
const ROLE_KIND = { closure: "critical", receiving: "good", losing: "warning", none: "neutral" } as const;
const short = (n: string) => (n ?? "").replace("Arventis ", "");

export default function Results() {
  const list = useApi<any[]>("/scenarios");
  // a run opened from the Scenario library (any run id), else the newest run of each scenario
  const [name, setName] = useState<string | null>(() => {
    try { const r = sessionStorage.getItem(OPEN_RUN_KEY); sessionStorage.removeItem(OPEN_RUN_KEY); return r; }
    catch { return null; }
  });
  const [variant, setVariant] = useState("best");
  useEffect(() => {
    if (!name && list.data?.length) setName(list.data.find((s) => s.name === "opti")?.name ?? list.data[0].name);
  }, [list.data, name]);
  const res = useApi<any>(name ? `/scenarios/${name}?variant=${variant}` : null);
  const meta = list.data?.find((s) => s.name === name || s.run_id === name);
  const sens = useApi<any>(name ? `/scenarios/${name}/sensitivity` : null);
  const r = res.data;
  const s = r?.summary ?? [];
  const siteName = useMemo(() => new Map((r?.sites ?? []).map((x: any) => [x.site_id, short(x.name)])), [r]);
  const moves = useMemo(() => (r ? siteTransfers(r.allocation) : []), [r]);
  const closed = (r?.sites ?? []).filter((x: any) => x.status !== "open");
  const receivers = [...(r?.sites ?? [])].filter((x: any) => siteRole(x) === "receiving")
    .sort((a: any, b: any) => (b.volume_after - b.volume_before) - (a.volume_after - a.volume_before));

  return (
    <>
      <PageHead overline="Optimisation" title="Scenarios & footprint">
        Three ambitions on the same validated data and rules — then, for each, the other footprints that cost
        almost the same (within 1 %), so a tie is never mistaken for a decision.
      </PageHead>
      <ErrorBox error={list.error ?? res.error} />
      {list.data?.length === 0 && <p>No scenario computed yet — run the optimisation from the Overview page.</p>}

      <div className="scenario-cards">
        {(list.data ?? []).map((sc) => (
          <button key={sc.name} className={`scenario-card ${sc.name === name ? "active" : ""}`}
            onClick={() => { setName(sc.name); setVariant("best"); }}>
            <div className="name">{sc.label}</div>
            <div className="big">{fmt.pct(sc.savings_pct)} <small>a year</small></div>
            <div className="small">{fmt.meur(sc.savings, 0)} saved · one-off {fmt.meur(sc.one_off, 0)} · sites {sc.sites_open}</div>
            <div className="small muted" style={{ marginTop: 6 }}>{sc.description}</div>
          </button>
        ))}
      </div>

      {r && val(s, "Reproducible") && val(s, "Reproducible") !== "yes" && (
        <div className="error">⚠ This result is <b>not guaranteed to be reproducible</b>: {s.find((x: any) => x.item === "Reproducible")?.note}</div>
      )}
      {r && (
        <Insight>
          <b>{meta?.label?.split(" — ")[0]}</b>{closed.length
            ? <> closes <b>{closed.length} site{closed.length > 1 ? "s" : ""}</b> ({closed.slice(0, 4).map((x: any) => short(x.name)).join(", ")}{closed.length > 4 ? "…" : ""})</>
            : <> keeps every site open</>} and saves <b>{fmt.meur(val(s, "Annual savings (EUR)"), 0)} a year</b>
          {" "}({fmt.pct(val(s, "Annual savings (%)"))}); one-off costs are repaid in <b>{fmt.num(val(s, "Simple payback (years)"), 1)} years</b>.
          {receivers.length > 0 && <> Volume consolidates mainly onto {receivers.slice(0, 3).map((x: any) => short(x.name)).join(", ")}.</>}
        </Insight>
      )}

      {meta && (
        <div className="row" style={{ marginBottom: 18 }}>
          <div className="segmented">
            {meta.variants.map((v: string) => (
              <button key={v} className={v === variant ? "active" : ""} onClick={() => setVariant(v)}>
                {v === "best" ? "Best footprint" : v.replace("alt_", "Alternative ")}
              </button>
            ))}
          </div>
          {r?.stamp?.startsWith("NOT") && <span className="stamp-bad">✕ {r.stamp} — demo only</span>}
          <span className="spacer" />
          <span className="small muted">Run {r?.run_at} · solver {val(s, "Solver status")} · gap {fmt.pct(val(s, "MIP gap"), 2)}
            {" "}· baseline check {val(s, "Baseline check")}</span>
          {val(s, "Reproducible") === "yes" ? <Status value="yes" label="Reproducible" />
            : <Status value="no" label="Reproducibility not guaranteed" />}
        </div>
      )}

      {r && (
        <>
          <div className="kpis">
            <Kpi label="Annual savings" value={fmt.meur(val(s, "Annual savings (EUR)"), 0)}
              sub={`${fmt.pct(val(s, "Annual savings (%)"))} of ${fmt.meur(val(s, "Baseline annual cost (EUR)"), 0)} today`} />
            <Kpi label="One-off costs" value={fmt.meur(val(s, "One-off total (EUR)"), 0)}
              sub={`closures ${fmt.meur(val(s, "One-off: closures (EUR)"), 0)} · transfers ${fmt.meur(val(s, "One-off: transfers (EUR)"), 0)}`} />
            <Kpi label="Payback" value={<>{fmt.num(val(s, "Simple payback (years)"), 1)}<small>years</small></>} sub="one-off ÷ recurring savings" />
            <Kpi label="Bottling sites" value={val(s, "Bottling sites open (before → after)")} sub={`lines ${val(s, "Lines active (before → after)")}`} />
            <Kpi label="Volume moved" value={<>{fmt.num((val(s, "Volume transferred (bottles)") ?? 0) / 1e6, 0)}<small>M btl</small></>}
              sub={`lines capped at ${fmt.pct(val(s, "Max line utilisation"), 0)} of capacity`} />
          </div>

          <Panel title="Network — sites, transfers and flows">
            <FootprintMap sites={r.sites} flows={r.flows} allocation={r.allocation} />
          </Panel>

          <div className="grid two">
            <Panel title="From today's cost to the scenario (M€ a year)">
              <SavingsBridge rows={r.savings_by_lever} />
            </Panel>
            <Panel title="Savings by lever">
              <Table rows={r.savings_by_lever} cols={[
                { key: "label", label: "Lever" },
                { key: "baseline_eur", label: "Today", align: "right", render: (x) => fmt.meur(x.baseline_eur) },
                { key: "scenario_eur", label: "Scenario", align: "right", render: (x) => fmt.meur(x.scenario_eur) },
                { key: "savings_eur", label: "Savings", align: "right",
                  render: (x) => x.lever === "TOTAL" ? <b>{fmt.meur(x.savings_eur)}</b> : fmt.meur(x.savings_eur) },
              ]} />
            </Panel>
          </div>

          {r.alternatives?.length > 1 && (
            <Panel title="Near-optimal footprints — same scenario, within 1 % of the best">
              <Table rows={r.alternatives} onRowClick={(a) => setVariant(a.name)} rowKey={(a) => a.name} cols={[
                { key: "name", label: "Footprint", render: (a) => <b>{a.name === variant ? "▸ " : ""}{a.name === "best" ? "Best" : a.name.replace("alt_", "Alternative ")}</b> },
                { key: "annual_cost_eur", label: "Annual cost", align: "right", render: (a) => fmt.meur(a.annual_cost_eur) },
                { key: "delta_vs_best_eur", label: "vs best", align: "right",
                  render: (a) => a.rank === 0 ? "–" : `+${fmt.meur(a.delta_vs_best_eur, 1)} (${fmt.pct(a.delta_vs_best_pct, 2)})` },
                { key: "sites_closed", label: "Closures", align: "right" },
                { key: "solver_status", label: "Stopped on", render: (a) => a.solver_status === "time_limit"
                  ? <Status value="no" label="time limit ⚠" /> : a.solver_status === "node_limit" ? "node limit" : "MIP gap" },
                { key: "also_closed_vs_best", label: "Also closes", render: (a) => a.also_closed_vs_best?.split(", ").map((x: string) => siteName.get(x) ?? x).join(", ") },
                { key: "kept_open_vs_best", label: "Keeps open", render: (a) => a.kept_open_vs_best?.split(", ").map((x: string) => siteName.get(x) ?? x).join(", ") },
              ]} />
              <p className="small muted">Click a row to see that footprint on the map. Differences this small are ties: the choice is a business call.</p>
            </Panel>
          )}

          {sens.data ? <Sensitivity data={sens.data} />
            : <p className="small muted">No sensitivity analysis for this scenario yet — Overview → select it → Run sensitivity.</p>}

          <Panel title="Sites — role, utilisation and fixed-cost absorption">
            <Table rows={r.sites} rowKey={(x) => x.site_id} cols={[
              { key: "name", label: "Site", render: (x) => <><b>{short(x.name)}</b> <span className="muted small">{x.site_id} · {x.country}</span></> },
              { key: "role", label: "Role", sortValue: (x) => siteRole(x),
                render: (x) => { const ro = siteRole(x); return <Badge kind={ROLE_KIND[ro]}><span className="dot" />{ROLE_LABEL[ro]}</Badge>; } },
              { key: "volume_before", label: "Volume today", align: "right", render: (x) => fmt.mbtl(x.volume_before) },
              { key: "volume_after", label: "Scenario", align: "right", render: (x) => fmt.mbtl(x.volume_after) },
              { key: "utilisation_before", label: "Util. today", align: "right", render: (x) => fmt.pct(x.utilisation_before, 0) },
              { key: "utilisation_after", label: "Scenario", align: "right", render: (x) => fmt.pct(x.utilisation_after, 0) },
              { key: "conversion_eur_per_bottle_before", label: "€/btl today", align: "right", render: (x) => fmt.eur(x.conversion_eur_per_bottle_before) },
              { key: "conversion_eur_per_bottle_after", label: "Scenario", align: "right", render: (x) => fmt.eur(x.conversion_eur_per_bottle_after) },
              { key: "closure_one_off_eur", label: "Closure one-off", align: "right", render: (x) => x.closure_one_off_eur ? fmt.meur(x.closure_one_off_eur) : "" },
            ]} />
          </Panel>

          <div className="grid two">
            <Panel title="Largest site-to-site transfers">
              <Table max={20} rows={moves} cols={[
                { key: "from", label: "From", render: (m) => siteName.get(m.from) ?? m.from },
                { key: "to", label: "To", render: (m) => siteName.get(m.to) ?? m.to },
                { key: "bottles", label: "Bottles", align: "right", render: (m) => fmt.mbtl(m.bottles, 2) },
                { key: "products", label: "Products", align: "right" },
              ]} />
            </Panel>
            <Panel title="Rules applied in this run">
              <Table rows={r.constraints.filter((c: any) => c.applied)} cols={[
                { key: "constraint_id", label: "Id" }, { key: "description", label: "Rule" },
              ]} />
            </Panel>
          </div>
        </>
      )}

      {list.data && list.data.length > 1 && (
        <Panel title="Scenario comparison">
          <Table rows={list.data} onRowClick={(x) => { setName(x.name); setVariant("best"); }} cols={[
            { key: "label", label: "Scenario", render: (x) => <b>{x.label}</b> },
            { key: "cost", label: "Annual cost", align: "right", render: (x) => fmt.meur(x.cost) },
            { key: "savings", label: "Savings", align: "right", render: (x) => fmt.meur(x.savings) },
            { key: "savings_pct", label: "%", align: "right", render: (x) => fmt.pct(x.savings_pct) },
            { key: "one_off", label: "One-off", align: "right", render: (x) => fmt.meur(x.one_off) },
            { key: "payback_years", label: "Payback (yr)", align: "right", render: (x) => fmt.num(x.payback_years, 2) },
            { key: "sites_open", label: "Sites" }, { key: "lines_active", label: "Lines" },
          ]} />
        </Panel>
      )}
    </>
  );
}
