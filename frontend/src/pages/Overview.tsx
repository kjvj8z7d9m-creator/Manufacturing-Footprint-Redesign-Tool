import { fmt } from "../api";
import { useApi } from "../hooks";
import { JobRunner } from "../components/Jobs";
import { ErrorBox, Kpi, Panel, Status, Table, PageHead, Insight } from "../components/ui";

export default function Overview() {
  const { data, error, reload } = useApi<any>("/overview");
  const total = data?.baseline_totals?.find((r: any) => r.component === "TOTAL")?.eur_known_sites;
  return (
    <>
      <PageHead overline="Control tower" title="Programme overview">From the client's files to a validated footprint: data → quality → rules → optimisation.</PageHead>
      <ErrorBox error={error} />
      {data && (
        <Insight>
          {data.ready
            ? <>The data is <b>ready to optimise</b>: no blocking point, {data.to_validate} item{data.to_validate === 1 ? "" : "s"} still to confirm.</>
            : <>The data is <b>not ready</b>: {data.blocking} blocking point{data.blocking === 1 ? "" : "s"} to resolve before any optimisation.</>}
          {data.scenarios.length > 0 && <> {data.scenarios.length} scenarios computed — best saving {fmt.pct(Math.max(...data.scenarios.map((x: any) => x.savings_pct ?? 0)))} a year.</>}
        </Insight>
      )}
      {data && (
        <div className="kpis">
          <Kpi label="Data quality" value={<Status value={data.quality_status} />} sub={`checked ${data.quality_generated_at}`} />
          <Kpi label="Ready to optimise" value={<Status value={data.ready ? "YES" : "NO"} />} sub="model review" />
          <Kpi label="Items to validate" value={fmt.num(data.to_validate)} sub={`${data.blocking} blocking`} />
          <Kpi label="Baseline annual cost" value={fmt.meur(total, 0)} sub="today's footprint" />
          <Kpi label="Scenarios computed" value={data.scenarios.length} sub={data.scenarios.map((s: any) => s.name).join(", ")} />
        </div>
      )}
      <JobRunner scenarios={(data?.scenarios ?? []).map((s: any) => s.name)} onDone={reload} />
      {data && (
        <Panel title="Readiness (model review)">
          <Table rows={data.readiness} cols={[
            { key: "check", label: "Check" },
            { key: "result", label: "Result",
              render: (r) => ["YES", "NO", "ok", "warning", "blocking"].includes(String(r.result))
                ? <Status value={String(r.result)} /> : String(r.result ?? "") },
            { key: "detail", label: "Detail" },
          ]} />
        </Panel>
      )}
      {data?.scenarios?.length > 0 && (
        <Panel title="Scenarios">
          <Table rows={data.scenarios} cols={[
            { key: "label", label: "Scenario" },
            { key: "savings", label: "Annual savings", align: "right", render: (r) => fmt.meur(r.savings) },
            { key: "savings_pct", label: "%", align: "right", render: (r) => fmt.pct(r.savings_pct) },
            { key: "one_off", label: "One-off costs", align: "right", render: (r) => fmt.meur(r.one_off) },
            { key: "payback_years", label: "Payback (years)", align: "right", render: (r) => fmt.num(r.payback_years, 2) },
            { key: "sites_open", label: "Sites open" },
            { key: "run_at", label: "Run at" },
            { key: "stamp", label: "Data", render: (r) => r.stamp?.startsWith("NOT") ? <Status value="not validated" /> : <Status value="validated" /> },
            { key: "reproducible", label: "Reproducible", render: (r) => r.reproducible == null ? "–"
              : r.reproducible === "yes" ? <Status value="yes" /> : <Status value="no" label="not guaranteed" /> },
          ]} />
        </Panel>
      )}
    </>
  );
}
