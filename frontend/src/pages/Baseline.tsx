import { useMemo, useState } from "react";
import { api, fmt } from "../api";
import { useApi } from "../hooks";
import BaselineMap, { NetFlow, NetNode } from "../components/BaselineMap";
import FlowSankey from "../components/FlowSankey";
import { ErrorBox, Insight, Kpi, PageHead, Panel, Status, Table } from "../components/ui";

const COMPONENT_LABEL: Record<string, string> = {
  site_fixed: "Site fixed costs", line_fixed: "Line fixed costs", variable_conversion: "Variable conversion",
  dry_goods: "Dry goods", bulk_transport: "Bulk transport", fg_transport: "Finished-goods transport", TOTAL: "Total",
};
const APPROVAL: Record<string, [string, string]> = {
  approved: ["validated", "Current data = latest approved baseline"],
  data_changed_since_approval: ["warning", "Data changed since approval"],
  never_approved: ["for_information", "No baseline approved yet"],
};

function Approval({ data, onDone }: { data: any; onDone: () => void }) {
  const list = useApi<any[]>("/baselines");
  const [name, setName] = useState("");
  const [author, setAuthor] = useState("");
  const [dataOk, setDataOk] = useState(false);
  const [mapOk, setMapOk] = useState(false);
  const [comment, setComment] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const ready = data.ready;
  const approve = () => {
    setErr(null); setMsg(null);
    api.post("/baseline/approve", { name, author, checklist: { data_validated_with_client: dataOk, map_reviewed_with_client: mapOk, comment } })
      .then((m) => { setMsg(`Approved as ${m.id}${m.provisional ? " (provisional: READINESS = NO)" : ""}.`); list.reload(); onDone(); })
      .catch((e) => setErr(e.message));
  };
  const [kind, label] = APPROVAL[data.approval?.status] ?? APPROVAL.never_approved;
  return (
    <div className="grid two">
      <Panel title="Approve this baseline" actions={<Status value={kind} label={label} />}>
        <p className="small muted">
          Saves a named snapshot in <code>data/05_baselines/</code>: the consolidated Excel, the model review and a fingerprint of
          the data, so the scenarios can say which baseline they were run on.
          {!ready && <> <b>READINESS = NO</b>: the snapshot will be marked <b>provisional</b>.</>}
        </p>
        <ErrorBox error={err} />
        {msg && <p><Status value="done" label={msg} /></p>}
        <div className="form-grid">
          <label>Name</label>
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Baseline FY25 — steering committee 1" />
          <label>Approved by</label>
          <input value={author} onChange={(e) => setAuthor(e.target.value)} placeholder="Your name" />
          <label>Checklist</label>
          <div>
            <label className="row"><input type="checkbox" checked={dataOk} onChange={(e) => setDataOk(e.target.checked)} /> Data validated with the client</label>
            <label className="row"><input type="checkbox" checked={mapOk} onChange={(e) => setMapOk(e.target.checked)} /> Map and flows reviewed with the client</label>
          </div>
          <label>Comment</label>
          <input value={comment} onChange={(e) => setComment(e.target.value)} placeholder="Optional" />
          <span />
          <div className="row">
            <button disabled={!name.trim() || !author.trim() || !dataOk || !mapOk} onClick={approve}>Approve baseline</button>
          </div>
        </div>
      </Panel>
      <Panel title="Approved baselines">
        <ErrorBox error={list.error} />
        {list.data && !list.data.length && <p className="muted">None yet.</p>}
        {!!list.data?.length && (
          <Table rows={list.data} cols={[
            { key: "name", label: "Name" }, { key: "author", label: "By" },
            { key: "approved_at", label: "Approved", render: (r) => r.approved_at?.replace("T", " ") },
            { key: "provisional", label: "Data", render: (r) => r.provisional ? <Status value="warning" label="provisional" /> : <Status value="ok" label="ready" /> },
            { key: "matches_current_data", label: "Current data", render: (r) => r.matches_current_data
              ? <Status value="validated" label="same" /> : <Status value="neutral" label="changed" /> },
            { key: "id", label: "Id" },
          ]} />
        )}
      </Panel>
    </div>
  );
}

export default function Baseline() {
  const { data, error, reload } = useApi<any>("/baseline");
  const [category, setCategory] = useState("");
  const [site, setSite] = useState("");
  const [flowType, setFlowType] = useState("all");
  const [dcLevel, setDcLevel] = useState("dc");
  const qs = new URLSearchParams({ category, site, flow_type: flowType, dc_level: dcLevel }).toString();
  const sk = useApi<any>(data?.network ? `/baseline/sankey?${qs}` : null);
  const nodes: NetNode[] = data?.network?.nodes ?? [];
  const allFlows: NetFlow[] = data?.network?.flows ?? [];
  const flows = useMemo(() => allFlows.filter((f) => (!category || f.category === category) && (!site || f.site_id === site)),
    [allFlows, category, site]);
  const categories = useMemo(() => [...new Set(allFlows.map((f) => f.category))].sort(), [allFlows]);
  const sites = useMemo(() => nodes.filter((n) => n.site_type === "bottling").sort((a, b) => a.name.localeCompare(b.name)), [nodes]);
  const k = data?.kpis;
  const filteredVol = flows.reduce((s, f) => s + f.bottles, 0);
  const noDc = flows.filter((f) => !f.dc_id).reduce((s, f) => s + f.bottles, 0);

  return (
    <>
      <PageHead overline="Today's footprint" title="Baseline"
        actions={data && <Status value={data.ready ? "YES" : "NO"} label={data.ready ? "Ready to optimise" : "Not ready"} />}>
        The as-is network the scenarios are measured against: cost, volumes, sites and flows. Review it with the client, then
        approve a named snapshot.
      </PageHead>
      <ErrorBox error={error} />
      {data && (
        <Insight>
          Today's footprint costs <b>{fmt.meur(k.total_cost_eur, 0)}</b> a year for <b>{fmt.mbtl(k.volume_bottles, 0)}</b> across{" "}
          {k.sites_with_volume} bottling sites at <b>{fmt.pct(k.utilisation, 0)}</b> utilisation.{" "}
          {APPROVAL[data.approval?.status]?.[1]}.
        </Insight>
      )}
      {data && (
        <div className="kpis">
          <Kpi label="Annual cost" value={fmt.meur(k.total_cost_eur, 0)} sub={`${fmt.eur(k.cost_per_bottle_eur)} / bottle`} />
          <Kpi label="Volume" value={fmt.mbtl(k.volume_bottles, 0)} sub="bottled a year" />
          <Kpi label="Bottling sites" value={k.sites_with_volume} sub={`${k.bottling_sites} in the master`} />
          <Kpi label="Lines" value={fmt.num(k.lines)} sub="active lines" />
          <Kpi label="Utilisation" value={fmt.pct(k.utilisation, 0)} sub="volume / capacity" />
        </div>
      )}
      {data?.network_missing && <div className="error">The model review has no network yet — run the data pipeline again.</div>}
      {data && (
        <div className="grid two-one">
          <Panel title="Cost by component (M€ a year)">
            <Table rows={data.totals} cols={[
              { key: "component", label: "Component", render: (r) => r.component === "TOTAL" ? <b>Total</b> : COMPONENT_LABEL[r.component] ?? r.component },
              { key: "eur_known_sites", label: "M€", align: "right", render: (r) => fmt.meur(r.eur_known_sites) },
              { key: "share", label: "Share", align: "right", render: (r) => fmt.pct(r.eur_known_sites / (k.total_cost_eur || 1), 0) },
              { key: "coverage_pct", label: "Coverage", align: "right", render: (r) => `${r.coverage_pct} %` },
            ]} />
          </Panel>
          <Panel title="Filters">
            <div className="form-grid" style={{ gridTemplateColumns: "110px 1fr" }}>
              <label>Category</label>
              <select value={category} onChange={(e) => setCategory(e.target.value)}>
                <option value="">All categories</option>
                {categories.map((c) => <option key={c}>{c}</option>)}
              </select>
              <label>Bottling site</label>
              <select value={site} onChange={(e) => setSite(e.target.value)}>
                <option value="">All sites</option>
                {sites.map((s) => <option key={s.site_id} value={s.site_id}>{s.name} ({s.site_id})</option>)}
              </select>
              <label>Flows</label>
              <div className="segmented">
                {[["all", "All"], ["bulk", "Bulk"], ["finished", "Finished goods"]].map(([v, l]) => (
                  <button key={v} className={flowType === v ? "active" : ""} onClick={() => setFlowType(v)}>{l}</button>
                ))}
              </div>
            </div>
            <p className="small muted">
              Selection: {fmt.mbtl(filteredVol, 1)} of {fmt.mbtl(k.volume_bottles, 1)}.
              {noDc > 0 && <> {fmt.mbtl(noDc, 2)} with no DC flow (no demand or market without DC) — shown as "No DC flow".</>}
            </p>
          </Panel>
        </div>
      )}
      {data?.network && (
        <Panel title="Network today — sites and flows" exportRows={[{ name: "sites", rows: nodes }, { name: "flows", rows: flows }]}>
          <BaselineMap nodes={nodes} flows={flows} flowType={flowType} />
        </Panel>
      )}
      <div className="grid two">
      {data?.network && (
        <Panel title="Flows today — distillery → bottling → distribution" exportRows={sk.data?.links ?? []} actions={
          <div className="segmented">
            <button className={dcLevel === "dc" ? "active" : ""} onClick={() => setDcLevel("dc")}>By DC</button>
            <button className={dcLevel === "region" ? "active" : ""} onClick={() => setDcLevel("region")}>By DC region</button>
          </div>}>
          <ErrorBox error={sk.error} />
          {sk.data && <FlowSankey nodes={sk.data.nodes} links={sk.data.links} />}
          {sk.data && <p className="small muted">Total of the selection: {fmt.mbtl(sk.data.total_bottles, 2)} — each layer of the diagram adds up to it. {data.network.note}</p>}
        </Panel>
      )}
      {data && (
        <Panel title="Bottling sites">
          <div className="scroll-box">
          <Table rows={data.by_site} rowKey={(r) => r.site_id} cols={[
            { key: "name", label: "Site", render: (r) => <>{r.name} <span className="muted small">{r.site_id}</span></> },
            { key: "country", label: "Country" },
            { key: "volume_bottles", label: "Volume", align: "right", render: (r) => fmt.mbtl(r.volume_bottles) },
            { key: "lines", label: "Lines", align: "right" },
            { key: "utilisation", label: "Utilisation", align: "right", render: (r) => fmt.pct(r.utilisation, 0) },
            { key: "total_eur", label: "Cost", align: "right", render: (r) => fmt.meur(r.total_eur) },
            { key: "conversion_eur_per_bottle", label: "Conversion / btl", align: "right", render: (r) => fmt.eur(r.conversion_eur_per_bottle) },
            { key: "complete", label: "Cost complete", render: (r) => <Status value={r.complete ? "yes" : "no"} /> },
          ]} />
          </div>
        </Panel>
      )}
      </div>
      {data && <Approval data={data} onDone={reload} />}
    </>
  );
}
