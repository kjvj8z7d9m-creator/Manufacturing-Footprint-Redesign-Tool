import { useEffect, useMemo, useState } from "react";
import { CircleMarker, MapContainer, Polyline, TileLayer, Tooltip } from "react-leaflet";
import { api, fmt } from "../api";
import { useApi } from "../hooks";
import { ErrorBox, Insight, Kpi, PageHead, Panel, Status, Table } from "../components/ui";
import { DropZone, ImportAssist } from "../components/ImportAssist";

const css = (v: string) => getComputedStyle(document.documentElement).getPropertyValue(v).trim() || "#888";
const val = (summary: any[], item: string) => summary?.find((r) => r.item === item)?.value;

type Job = { id: string; status: string; current_step: string; log: string[]; started_at: string; finished_at: string };

/** Settings form + run button + job log (same pattern as components/Jobs.tsx). */
function CogRunner({ archetypes, onDone }: { archetypes: string[]; onDone: () => void }) {
  const [job, setJob] = useState<Job | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [imposed, setImposed] = useState(false);
  const [n, setN] = useState(6);
  const [transportOnly, setTransportOnly] = useState(false);
  const [archetype, setArchetype] = useState("bottling");
  const busy = job?.status === "running" || job?.status === "queued";

  useEffect(() => {
    api.get<any[]>("/jobs").then((js) => {
      const live = js.find((j) => j.kind === "center_of_gravity" && (j.status === "running" || j.status === "queued"));
      if (live) api.get<Job>(`/jobs/${live.id}`).then(setJob);
    }).catch(() => undefined);
  }, []);
  useEffect(() => {
    if (!job || !busy) return;
    const t = setInterval(() => {
      api.get<Job>(`/jobs/${job.id}`).then((j) => {
        setJob(j);
        if (j.status === "done" || j.status === "failed") onDone();
      });
    }, 1500);
    return () => clearInterval(t);
  }, [job, busy, onDone]);

  const start = () => {
    setError(null);
    api.post<Job>("/location/runs", {
      n_sites: imposed || transportOnly ? n : null, transport_only: transportOnly, archetype,
    }).then(setJob).catch((e) => setError(e.message));
  };

  return (
    <Panel title="Run a Center of Gravity" actions={job && <Status value={job.status} />}>
      <ErrorBox error={error} />
      <div className="row">
        <label className="small">Archetype</label>
        <select value={archetype} onChange={(e) => setArchetype(e.target.value)} disabled={busy}>
          {(archetypes.length ? archetypes : ["bottling"]).map((a) => <option key={a}>{a}</option>)}
        </select>
        <div className="segmented">
          <button className={!imposed && !transportOnly ? "active" : ""} disabled={busy || transportOnly}
            onClick={() => setImposed(false)}>Number of sites: free</button>
          <button className={imposed || transportOnly ? "active" : ""} disabled={busy} onClick={() => setImposed(true)}>Imposed</button>
        </div>
        {(imposed || transportOnly) && (
          <input type="number" min={1} max={40} value={n} style={{ width: 70 }} disabled={busy}
            onChange={(e) => setN(Math.max(1, Number(e.target.value) || 1))} />
        )}
        <label className="small row" title="Classic demand-weighted Center of Gravity: transport cost only, capacity not modelled, fixed number of sites (sanity check)">
          <input type="checkbox" checked={transportOnly} disabled={busy} onChange={(e) => setTransportOnly(e.target.checked)} />
          Optimise on transportation costs only
        </label>
        <span className="spacer" />
        <button disabled={busy} onClick={start}>Run Center of Gravity</button>
      </div>
      <p className="small muted">
        Uses only the demand by market (consolidated data) and the generic benchmark database — no client cost.
        Full cost trades transport against site overhead, annualised capex, labour and energy; it takes a few seconds.
      </p>
      {job && (
        <>
          <div className="small muted">started {job.started_at}{job.finished_at && `, finished ${job.finished_at}`}</div>
          <pre className="log">{job.log.join("\n")}</pre>
        </>
      )}
    </Panel>
  );
}

function CogMap({ sites, assignment, candidates }: { sites: any[]; assignment: any[]; candidates: any[] }) {
  const site = css("--copper"), cand = css("--role-none"), line = css("--brand-3");
  const cmax = Math.max(1, ...sites.map((s) => s.capacity_bottles ?? 0));
  const amax = Math.max(1, ...assignment.map((a) => a.bottles ?? 0));
  const markets = useMemo(() => {
    const m = new Map<string, any>();
    assignment.forEach((a) => {
      const x = m.get(a.country) ?? { country: a.country, name: a.country_name, lat: a.market_lat, lon: a.market_lon, bottles: 0 };
      x.bottles += a.bottles;
      m.set(a.country, x);
    });
    return [...m.values()];
  }, [assignment]);
  const mmax = Math.max(1, ...markets.map((m) => m.bottles));
  const name = new Map(sites.map((s) => [s.location_id, s.city]));
  return (
    <>
      <div className="map">
        <MapContainer bounds={[[-45, -125], [65, 150]]} minZoom={2} style={{ height: "100%", width: "100%" }}
          worldCopyJump scrollWheelZoom>
          <TileLayer attribution="&copy; OpenStreetMap contributors" url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" />
          {assignment.map((a, i) => (
            <Polyline key={`a${i}`} positions={[[a.site_lat, a.site_lon], [a.market_lat, a.market_lon]]}
              pathOptions={{ color: line, weight: 0.6 + 3.5 * Math.sqrt(a.bottles / amax), opacity: 0.45 }}>
              <Tooltip sticky>{name.get(a.location_id)} → {a.country_name ?? a.country}: {fmt.mbtl(a.bottles, 2)}
                {" "}· {fmt.num(a.km)} km · {fmt.eur(a.outbound_eur_per_bottle)} / btl</Tooltip>
            </Polyline>
          ))}
          {markets.map((m) => (
            <CircleMarker key={`m${m.country}`} center={[m.lat, m.lon]} radius={1.5 + 5 * Math.sqrt(m.bottles / mmax)}
              pathOptions={{ color: line, fillColor: line, fillOpacity: 0.6, weight: 0 }}>
              <Tooltip>{m.name ?? m.country} — demand {fmt.mbtl(m.bottles, 1)}</Tooltip>
            </CircleMarker>
          ))}
          {candidates.filter((c) => !c.opened).map((c) => (
            <CircleMarker key={`c${c.location_id}`} center={[c.lat, c.lon]} radius={3}
              pathOptions={{ color: cand, fillColor: "transparent", weight: 1.5 }}>
              <Tooltip>{c.city} ({c.country}) — candidate not opened</Tooltip>
            </CircleMarker>
          ))}
          {sites.map((s) => (
            <CircleMarker key={s.location_id} center={[s.lat, s.lon]} radius={6 + 16 * Math.sqrt((s.capacity_bottles ?? 0) / cmax)}
              pathOptions={{ color: "#fffefb", weight: 2, fillColor: site, fillOpacity: 0.9 }}>
              <Tooltip permanent direction="right" offset={[10, 0]} className="site-label">{s.city}</Tooltip>
            </CircleMarker>
          ))}
        </MapContainer>
      </div>
      <div className="legend">
        <span><i style={{ background: site }} />Site opened (size = capacity)</span>
        <span><i style={{ background: "transparent", border: `1.5px solid ${cand}` }} />Candidate not opened</span>
        <span><i style={{ background: line }} />Market (size = demand)</span>
        <span><i className="line" style={{ borderColor: line, borderTopStyle: "solid" }} />Supply (width = bottles)</span>
      </div>
    </>
  );
}

async function uploadTemplate(f: File, confirm: boolean) {
  const body = new FormData();
  body.append("file", f, f.name);
  body.append("confirm", confirm ? "true" : "false");
  const r = await fetch("/api/location/benchmarks/upload", { method: "POST", body });
  return { status: r.status, body: await r.json().catch(() => ({})) };
}

function Benchmarks({ b, onChanged }: { b: any; onChanged: () => void }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [aiOpen, setAiOpen] = useState(false);
  if (!b) return null;
  const send = async (f: File) => {
    setErr(null); setMsg(null);
    if (!/\.xlsx$/i.test(f.name)) { setErr("A filled template (.xlsx) is expected — use “Import another format (AI)” for other files."); return; }
    setBusy(true);
    try {
      let r = await uploadTemplate(f, false);
      if (r.status === 409) {
        const d = r.body.detail;
        if (confirm(`${d.message}\n\n${d.findings_by_severity.blocking} blocking · ${d.findings_by_severity.warning} warning.\n\nReplace the workbook anyway?`))
          r = await uploadTemplate(f, true);
        else { setErr(`Not replaced: ${d.message}`); return; }
      }
      if (r.status === 201) {
        setMsg(`Workbook replaced (${r.body.status})${r.body.backup ? ` — previous one kept as ${r.body.backup}` : ""}.`);
        onChanged();
      } else setErr(typeof r.body.detail === "string" ? r.body.detail : `Upload failed (${r.status})`);
    } finally { setBusy(false); }
  };
  const origin = b.origin === "demo" ? "fictional demo data" : b.origin === "provided" ? "provided by the client / team" : "no workbook yet";
  return (
    <Panel title="Benchmark database" actions={<Status value={b.status === "missing" ? "no" : b.status} label={b.status} />}>
      <div className="grid two" style={{ marginBottom: 10 }}>
        <div>
          <p className="small" style={{ marginTop: 0 }}>
            The Center of Gravity reads <b>one workbook</b>: <code>{b.path}</code><br />
            Folder: <code>{b.folder_abs}</code> · file name <code>{b.file}</code>
          </p>
          <p className="small">
            <Status value={b.origin === "demo" ? "warning" : b.origin === "provided" ? "ok" : "no"} label={origin} />
            {b.modified && <> · last modified {b.modified.replace("T", " ")}</>}
            {b.exists && <> · {b.findings_by_severity.blocking} blocking · {b.findings_by_severity.warning} warning · {b.findings_by_severity.info} info</>}
            {!!b.backups?.length && <> · {b.backups.length} backup(s), latest <code>{b.backups[0]}</code></>}
          </p>
          <div className="row">
            <a className="button secondary" href="/api/location/benchmarks/template">⤓ Download empty template</a>
            <button className="secondary" onClick={() => setAiOpen(!aiOpen)}>Import another format (AI)</button>
          </div>
        </div>
        <div>
          <DropZone accept=".xlsx" busy={busy} onFile={send} label="Drop the filled template here"
            hint={<>replaces <code>{b.file}</code> after validation · previous one kept as {b.file.replace(".xlsx", "")}_&lt;timestamp&gt;.xlsx</>} />
        </div>
      </div>
      <ErrorBox error={err} />
      {msg && <p><Status value="done" label={msg} /></p>}
      {aiOpen && <ImportAssist target="benchmarks" onDone={onChanged} onClose={() => setAiOpen(false)} />}
      {!b.exists && <p className="small">{b.hint}</p>}
      {b.exists && (
        <div className="grid two">
          <Table rows={b.tables} cols={[{ key: "table", label: "Table" }, { key: "rows", label: "Rows", align: "right" },
            { key: "description", label: "Content" }]} />
          <div>
            <p className="small">
              Findings: {b.findings_by_severity.blocking} blocking · {b.findings_by_severity.warning} warning · {b.findings_by_severity.info} info.
              {" "}{b.status === "blocking" ? "The Center of Gravity refuses to run until the blocking points are fixed." : ""}
            </p>
            {b.findings.length > 0 && (
              <Table max={50} rows={b.findings} cols={[
                { key: "severity", label: "Severity", render: (f) => <Status value={f.severity} /> },
                { key: "table", label: "Table" }, { key: "key", label: "Key" }, { key: "field", label: "Field" },
                { key: "message", label: "Finding" },
              ]} />
            )}
          </div>
        </div>
      )}
    </Panel>
  );
}

export default function CenterOfGravity() {
  const bench = useApi<any>("/location/benchmarks");
  const runs = useApi<any[]>("/location/runs");
  const [runId, setRunId] = useState<string | null>(null);
  useEffect(() => {
    if (runs.data?.length && (!runId || !runs.data.some((r) => r.run_id === runId))) setRunId(runs.data[0].run_id);
  }, [runs.data, runId]);
  const res = useApi<any>(runId ? `/location/runs/${runId}` : null);
  const r = res.data;
  const s = r?.summary ?? [];
  const costs = (r?.costs ?? []).filter((c: any) => c.component !== "TOTAL" && Math.abs(c.eur) > 0.5);
  const total = (r?.costs ?? []).find((c: any) => c.component === "TOTAL");
  const transportOnly = String(val(s, "Mode") ?? "").startsWith("transport");
  const onDone = () => { runs.reload(); bench.reload(); setRunId(null); };

  return (
    <>
      <PageHead overline="Location" title="Center of Gravity — ideal footprint">
        Where would we put the plants if we started from scratch? Demand by market + a generic benchmark database
        (labour, energy, real estate, capex, logistics) — before the client's cost data is complete.
      </PageHead>
      <ErrorBox error={bench.error ?? runs.error ?? res.error} />
      <Benchmarks b={bench.data} onChanged={bench.reload} />
      <CogRunner archetypes={bench.data?.archetypes ?? []} onDone={onDone} />

      {runs.data && runs.data.length === 0 && <p className="small muted">No Center of Gravity run yet.</p>}
      {runs.data && runs.data.length > 0 && (
        <Panel title="Runs">
          <Table max={10} rows={runs.data} onRowClick={(x) => setRunId(x.run_id)} rowKey={(x) => x.run_id} cols={[
            { key: "run_id", label: "Run", render: (x) => <b>{x.run_id === runId ? "▸ " : ""}{x.run_id}</b> },
            { key: "mode", label: "Mode" }, { key: "n_sites_mode", label: "Sites" },
            { key: "sites_opened", label: "Opened", align: "right" },
            { key: "total_cost", label: "Annual cost", align: "right", render: (x) => fmt.meur(x.total_cost) },
            { key: "cost_per_bottle", label: "€/btl", align: "right", render: (x) => fmt.eur(x.cost_per_bottle) },
            { key: "solver_status", label: "Solver", render: (x) => <Status value={x.solver_status} /> },
          ]} />
        </Panel>
      )}

      {r && (
        <>
          <Insight>
            <b>{r.sites.length} site{r.sites.length > 1 ? "s" : ""}</b> ({r.sites.map((x: any) => x.city).join(", ")})
            {" "}serve {fmt.mbtl(val(s, "Demand served (bottles)"), 0)} for <b>{fmt.meur(total?.eur, 0)} a year</b>
            {" "}({fmt.eur(total?.eur_per_bottle)} per bottle){transportOnly
              ? <> — transport-only run: sites placed on transport alone; the other costs are what that footprint would imply.</>
              : <>, transport {fmt.pct(costs.find((c: any) => c.component === "transport_outbound")?.share, 0)} of the cost.</>}
            {" "}Benchmarks are generic: this is a direction, not a business case.
          </Insight>
          <div className="kpis">
            <Kpi label="Sites opened" value={r.sites.length} sub={`${val(s, "Number of sites")} · ${val(s, "Candidates")} candidates`} />
            <Kpi label="Annual cost" value={fmt.meur(total?.eur, 0)} sub={`${fmt.eur(total?.eur_per_bottle)} / bottle`} />
            <Kpi label="One-off capex" value={fmt.meur(val(s, "One-off capex of the footprint (EUR)"), 0)} sub="site capex + modules" />
            <Kpi label="Capacity" value={fmt.mbtl(r.sites.reduce((a: number, x: any) => a + (x.capacity_bottles ?? 0), 0), 0)}
              sub={`max utilisation ${fmt.pct(val(s, "Max utilisation of modules"), 0)}`} />
            <Kpi label="Solver" value={<Status value={val(s, "Solver status")} />} sub={`gap ${fmt.pct(val(s, "MIP gap"), 2)} · ${fmt.num(val(s, "Run time (s)"), 1)} s`} />
          </div>
          <Panel title="Footprint — sites, markets and supply" exportRows={[{ name: "sites", rows: r.sites }, { name: "assignment", rows: r.assignment ?? [] }]}>
            <CogMap sites={r.sites} assignment={r.assignment} candidates={r.candidates} />
          </Panel>
          <div className="grid two">
            <Panel title="Cost breakdown (a year)">
              <Table rows={costs} cols={[
                { key: "label", label: "Component" },
                { key: "eur", label: "M€", align: "right", render: (c) => fmt.meur(c.eur) },
                { key: "eur_per_bottle", label: "€/btl", align: "right", render: (c) => fmt.eur(c.eur_per_bottle) },
                { key: "share", label: "Share", render: (c) => (
                  <span className="row" style={{ gap: 6 }}>
                    <span style={{ display: "inline-block", height: 8, width: `${Math.round(120 * (c.share ?? 0))}px`, background: "var(--copper)", borderRadius: 2 }} />
                    {fmt.pct(c.share, 0)}
                  </span>) },
              ]} />
            </Panel>
            <Panel title="Settings and assumptions">
              <Table rows={[...(r.settings ?? []), ...(r.assumptions ?? []).map((a: any) => ({ setting: a.item, value: `${a.value} (${a.origin})` }))]}
                cols={[{ key: "setting", label: "Setting" }, { key: "value", label: "Value" }]} />
            </Panel>
          </div>
          <Panel title="Sites opened">
            <Table rows={r.sites} rowKey={(x) => x.location_id} cols={[
              { key: "city", label: "Location", render: (x) => <><b>{x.city}</b> <span className="muted small">{x.location_id} · {x.country}</span></> },
              { key: "modules", label: "Modules", align: "right" },
              { key: "capacity_bottles", label: "Capacity", align: "right", render: (x) => fmt.mbtl(x.capacity_bottles) },
              { key: "volume_bottles", label: "Volume", align: "right", render: (x) => fmt.mbtl(x.volume_bottles) },
              { key: "utilisation", label: "Util.", align: "right", render: (x) => fmt.pct(x.utilisation, 0) },
              { key: "markets_served", label: "Markets", align: "right" },
              { key: "total_eur", label: "Annual cost", align: "right", render: (x) => fmt.meur(x.total_eur) },
              { key: "cost_eur_per_bottle", label: "€/btl", align: "right", render: (x) => fmt.eur(x.cost_eur_per_bottle) },
              { key: "one_off_capex_eur", label: "One-off capex", align: "right", render: (x) => fmt.meur(x.one_off_capex_eur, 0) },
              { key: "lead_time_months", label: "Lead time", align: "right", render: (x) => `${fmt.num(x.lead_time_months)} m` },
              { key: "confidence", label: "Confidence", render: (x) => <Status value={x.confidence === "low" ? "warning" : "ok"} label={x.confidence} /> },
            ]} />
            {transportOnly && <p className="small muted">Transport-only run: modules are implied by the volume (capacity not modelled).</p>}
          </Panel>
          {r.exclusions?.length > 0 && (
            <Panel title="Left out (never filled)">
              <Table rows={r.exclusions} cols={[{ key: "item", label: "Item" }, { key: "key", label: "Key" }, { key: "reason", label: "Reason" }]} />
            </Panel>
          )}
        </>
      )}
    </>
  );
}
