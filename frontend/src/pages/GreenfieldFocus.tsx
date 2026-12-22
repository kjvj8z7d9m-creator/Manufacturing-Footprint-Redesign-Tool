import { useEffect, useMemo, useRef, useState } from "react";
import { CircleMarker, MapContainer, TileLayer, Tooltip } from "react-leaflet";
import { api, fmt } from "../api";
import { useApi } from "../hooks";
import { ErrorBox, Kpi, PageHead, Panel, Status, Table } from "../components/ui";
import { ImportAssist } from "../components/ImportAssist";

/** Strategy& palette: rank 1–3 in brand reds, others in greys; one colour per criteria group. */
const RANK_COLOURS = ["#A32020", "#DB536A", "#E38597"];
const GREYS = ["#7d7d7d", "#a7a7a7", "#c9c9c9"];
const rankColour = (rank: number | null | undefined) =>
  rank == null ? "#dedede" : rank <= 3 ? RANK_COLOURS[rank - 1] : GREYS[Math.min(GREYS.length - 1, rank - 4)];
const GROUP_COLOURS = ["#A32020", "#DB536A", "#E38597", "#464646", "#a7a7a7", "#7d7d7d"];
const num = (v: any) => (v == null || v === "" ? null : Number(v));

type Weights = { groups: Record<string, number>; criteria: Record<string, number> };

function NewStudy({ onCreated, onCancel }: { onCreated: (id: string) => void; onCancel: () => void }) {
  const runs = useApi<any[]>("/greenfield-focus/runs");
  const [mode, setMode] = useState<"run" | "manual">("run");
  const [label, setLabel] = useState("");
  const [region, setRegion] = useState("");
  const [runId, setRunId] = useState("");
  const [sites, setSites] = useState<string[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const run = runs.data?.find((r) => r.run_id === runId);
  useEffect(() => { if (!runs.data?.length) setMode("manual"); }, [runs.data]);
  useEffect(() => { setSites(run?.opened.map((o: any) => o.site_id) ?? []); if (run?.opened[0]) setRegion(run.opened[0].region ?? ""); }, [runId]);
  const create = () => {
    setErr(null);
    api.post<any>("/greenfield-focus/studies", {
      label, region, from_run: mode === "run" ? runId || null : null, site_ids: mode === "run" ? sites : null, candidates: [],
    }).then((r) => onCreated(r.study.study_id)).catch((e) => setErr(e.message));
  };
  return (
    <Panel title="New focus study">
      <ErrorBox error={err} />
      <div className="row" style={{ marginBottom: 10 }}>
        <input placeholder="Study label" value={label} onChange={(e) => setLabel(e.target.value)} style={{ width: 240 }} />
        <input placeholder="Region (e.g. Europe East)" value={region} onChange={(e) => setRegion(e.target.value)} style={{ width: 200 }} />
        <div className="segmented">
          <button className={mode === "run" ? "active" : ""} disabled={!runs.data?.length} onClick={() => setMode("run")}>From a run's greenfields</button>
          <button className={mode === "manual" ? "active" : ""} onClick={() => setMode("manual")}>Manual candidates</button>
        </div>
      </div>
      {mode === "run" && (
        <div className="row" style={{ marginBottom: 10 }}>
          <select value={runId} onChange={(e) => setRunId(e.target.value)}>
            <option value="">— optimisation run with the greenfield option —</option>
            {(runs.data ?? []).map((r) => <option key={r.run_id} value={r.run_id}>{r.label} · {r.run_id} · {r.opened.length} opened</option>)}
          </select>
          {run?.opened.map((o: any) => (
            <label key={o.site_id} className="small row" style={{ gap: 4 }}>
              <input type="checkbox" checked={sites.includes(o.site_id)}
                onChange={(e) => setSites(e.target.checked ? [...sites, o.site_id] : sites.filter((s) => s !== o.site_id))} />
              {o.name} ({o.country}) · {fmt.mbtl(o.volume_after)}
            </label>
          ))}
          {run && run.opened.length === 0 && <span className="small muted">This run opened no greenfield.</span>}
        </div>
      )}
      {mode === "manual" && <p className="small muted">Add the candidate locations after creating the study, or import them with the values template.</p>}
      <div className="row">
        <button disabled={!label.trim() || (mode === "run" ? !sites.length : !region.trim())} onClick={create}>Create study</button>
        <button className="secondary" onClick={onCancel}>Cancel</button>
      </div>
    </Panel>
  );
}

function FocusMap({ candidates, rank }: { candidates: any[]; rank: Map<string, number> }) {
  const pts = candidates.filter((c) => c.lat != null);
  if (!pts.length) return <p className="small muted">No candidate yet.</p>;
  const lats = pts.map((c) => c.lat), lons = pts.map((c) => c.lon);
  const pad = 0.6;
  const bounds: [[number, number], [number, number]] = [[Math.min(...lats) - pad, Math.min(...lons) - pad], [Math.max(...lats) + pad, Math.max(...lons) + pad]];
  return (
    <>
      <div className="map" style={{ height: 420 }}>
        <MapContainer key={pts.map((c) => c.candidate_id).join()} bounds={bounds} style={{ height: "100%", width: "100%" }} scrollWheelZoom>
          <TileLayer attribution="&copy; OpenStreetMap contributors" url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" />
          {[...pts].sort((a, b) => (rank.get(b.candidate_id) ?? 99) - (rank.get(a.candidate_id) ?? 99)).map((c) => {
            const r = rank.get(c.candidate_id);
            return (
              <CircleMarker key={c.candidate_id} center={[c.lat, c.lon]} radius={r === 1 ? 13 : 9}
                pathOptions={{ color: "#fffefb", weight: 2, fillColor: rankColour(r), fillOpacity: 0.95 }}>
                <Tooltip permanent direction="right" offset={[10, 0]} className="site-label">{r ? `#${r} ` : ""}{c.name}</Tooltip>
              </CircleMarker>
            );
          })}
        </MapContainer>
      </div>
      <div className="legend">
        {RANK_COLOURS.map((c, i) => <span key={c}><i style={{ background: c }} />Rank {i + 1}</span>)}
        <span><i style={{ background: GREYS[0] }} />Rank 4+</span>
      </div>
    </>
  );
}

function Scorecard({ rows, groups }: { rows: any[]; groups: any[] }) {
  return (
    <>
      <div style={{ display: "grid", gap: 8 }}>
        {rows.map((r) => (
          <div key={r.candidate_id} style={{ display: "grid", gridTemplateColumns: "150px 1fr 54px", alignItems: "center", gap: 10 }}>
            <span className="small"><b>#{r.rank}</b> {r.name}</span>
            <div style={{ display: "flex", height: 16, background: "var(--surface-2)", borderRadius: 3, overflow: "hidden" }}
              title={groups.map((g) => `${g.label}: ${fmt.num(r[`score_${g.group_id}`], 0)} / 100`).join(" · ")}>
              {groups.map((g, i) => (
                <div key={g.group_id} style={{ width: `${Math.max(0, r[`contrib_${g.group_id}`] ?? 0)}%`, background: GROUP_COLOURS[i % GROUP_COLOURS.length] }} />
              ))}
            </div>
            <span className="small num" style={{ textAlign: "right" }}>
              <b>{fmt.num(r.total_score, 0)}</b>{r.low_coverage && <span title={`coverage ${fmt.pct(r.coverage, 0)}`} style={{ color: "var(--warning)" }}> ●</span>}
            </span>
          </div>
        ))}
      </div>
      <div className="legend">
        {groups.map((g, i) => <span key={g.group_id}><i className="sq" style={{ background: GROUP_COLOURS[i % GROUP_COLOURS.length] }} />{g.label} ({fmt.pct(g.share, 0)})</span>)}
        <span><i style={{ background: "var(--warning)" }} />low coverage</span>
      </div>
    </>
  );
}

function WeightsPanel({ cfg, weights, result, onChange, onSave, onReset, dirty }: {
  cfg: any; weights: Weights; result: any; onChange: (w: Weights) => void; onSave: () => void; onReset: () => void; dirty: boolean;
}) {
  const eff = new Map<string, number>((result?.criteria ?? []).map((c: any) => [c.criterion_id, c.effective_weight]));
  const gshare = new Map<string, number>((result?.groups ?? []).map((g: any) => [g.group_id, g.share]));
  const gw = (id: string, d: number) => weights.groups[id] ?? d;
  const cw = (id: string, d: number) => weights.criteria[id] ?? d;
  return (
    <Panel title="Weights (workshop)" exportRows={result?.criteria}
      actions={<>
        {dirty && <Status value="warning" label="not saved" />}
        <button className="secondary" onClick={onReset}>Defaults</button>
        <button disabled={!dirty} onClick={onSave}>Save weights</button>
      </>}>
      <div className="grid two">
        {cfg.groups.map((g: any, i: number) => (
          <div key={g.id}>
            <div className="row" style={{ marginBottom: 6 }}>
              <i style={{ width: 10, height: 10, borderRadius: 2, background: GROUP_COLOURS[i % GROUP_COLOURS.length], display: "inline-block" }} />
              <b style={{ width: 150 }}>{g.label}</b>
              <input type="range" min={0} max={100} value={gw(g.id, g.weight)} style={{ flex: 1 }}
                onChange={(e) => onChange({ ...weights, groups: { ...weights.groups, [g.id]: Number(e.target.value) } })} />
              <span className="small num" style={{ width: 44, textAlign: "right" }}><b>{fmt.pct(gshare.get(g.id), 0)}</b></span>
            </div>
            {cfg.criteria.filter((c: any) => c.group === g.id).map((c: any) => (
              <div key={c.id} className="row small" style={{ paddingLeft: 18, gap: 8 }} title={c.definition}>
                <span style={{ width: 142 }} className="muted">{c.label}</span>
                <input type="range" min={0} max={100} value={cw(c.id, c.weight)} style={{ flex: 1 }}
                  onChange={(e) => onChange({ ...weights, criteria: { ...weights.criteria, [c.id]: Number(e.target.value) } })} />
                <span className="num" style={{ width: 44, textAlign: "right" }}>{fmt.pct(eff.get(c.id), 1)}</span>
              </div>
            ))}
          </div>
        ))}
      </div>
    </Panel>
  );
}

function CandidatesEditor({ candidates, onSave }: { candidates: any[]; onSave: (c: any[]) => Promise<void> }) {
  const [rows, setRows] = useState<any[]>(candidates);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => setRows(candidates), [candidates]);
  const dirty = JSON.stringify(rows) !== JSON.stringify(candidates);
  const set = (i: number, k: string, v: any) => setRows(rows.map((r, j) => (j === i ? { ...r, [k]: v } : r)));
  const save = () => {
    setErr(null);
    onSave(rows.map((r) => ({ ...r, lat: num(r.lat), lon: num(r.lon) }))).catch((e) => setErr(e.message));
  };
  const input = (i: number, k: string, w: number) => (
    <input value={rows[i][k] ?? ""} style={{ width: w }} onChange={(e) => set(i, k, e.target.value)} />
  );
  return (
    <Panel title="Candidate locations" actions={<>
      <button className="secondary" onClick={() => setRows([...rows, { name: "", country: "", region: "", lat: "", lon: "", origin: "manual" }])}>+ Add</button>
      <button disabled={!dirty} onClick={save}>Save candidates</button>
    </>}>
      <ErrorBox error={err} />
      <Table rows={rows.map((r, i) => ({ ...r, _i: i }))} rowKey={(r) => `${r._i}`} cols={[
        { key: "candidate_id", label: "Id", render: (r) => <span className="muted small">{r.candidate_id ?? "new"}</span> },
        { key: "name", label: "Name", render: (r) => input(r._i, "name", 160) },
        { key: "country", label: "Country (ISO2)", render: (r) => input(r._i, "country", 60) },
        { key: "region", label: "Region / zone", render: (r) => input(r._i, "region", 140) },
        { key: "lat", label: "Lat", render: (r) => input(r._i, "lat", 80) },
        { key: "lon", label: "Lon", render: (r) => input(r._i, "lon", 80) },
        { key: "origin", label: "Origin", render: (r) => <span className="small" title={r.note}>{r.origin}{r.run_id ? ` · ${r.run_id}` : ""}</span> },
        { key: "sel", label: "", render: (r) => <button className="secondary" style={{ padding: "2px 8px" }}
          onClick={() => setRows(rows.filter((_, j) => j !== r._i))} title="Remove (its values are dropped when saved)">✕</button> },
      ]} />
    </Panel>
  );
}

function ValuesGrid({ cfg, study, values, result, onCommit }: {
  cfg: any; study: any; values: any[]; result: any; onCommit: (entries: any[]) => void;
}) {
  const v = useMemo(() => new Map(values.map((x) => [`${x.candidate_id}|${x.criterion_id}`, x])), [values]);
  const score = useMemo(() => new Map((result?.scores ?? []).map((x: any) => [`${x.candidate_id}|${x.criterion_id}`, x.score])), [result]);
  const cands = study.candidates;
  const rows = cfg.criteria.map((c: any) => ({ ...c, ...Object.fromEntries(cands.map((k: any) => [k.candidate_id, v.get(`${k.candidate_id}|${c.id}`)?.value ?? null])) }));
  return (
    <Panel title="Criteria values">
      <Table rows={rows} max={200} rowKey={(r) => r.id} cols={[
        { key: "label", label: "Criterion", render: (r) => <span title={r.definition}><b>{r.label}</b> <span className="muted small">{r.unit} · {r.direction === "higher_is_better" ? "↑" : "↓"}</span></span> },
        ...cands.map((k: any) => ({
          key: k.candidate_id, label: k.name, align: "right" as const,
          render: (r: any) => {
            const x = v.get(`${k.candidate_id}|${r.id}`);
            const s = score.get(`${k.candidate_id}|${r.id}`) as number | undefined;
            return (
              <input key={`${k.candidate_id}|${r.id}|${x?.value ?? ""}`} defaultValue={x?.value ?? ""} placeholder="missing"
                title={x ? `source: ${x.source}${x.comment ? ` · ${x.comment}` : ""}${s != null ? ` · score ${s.toFixed(0)}` : ""}` : "missing — to collect"}
                style={{ width: 84, textAlign: "right", borderColor: x ? undefined : "var(--brand-3)" }}
                onBlur={(e) => {
                  const nv = e.target.value.trim();
                  if (nv !== String(x?.value ?? "")) onCommit([{ candidate_id: k.candidate_id, criterion_id: r.id, value: nv === "" ? null : nv }]);
                }} />
            );
          },
        })),
      ]} />
      <p className="small muted">Hover a criterion for its definition and source hint. An empty cell stays missing (never filled).</p>
    </Panel>
  );
}

function Uploader({ sid, onDone }: { sid: string; onDone: (r: any) => void }) {
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const send = async (f: File | undefined) => {
    if (!f) return;
    setBusy(true);
    const body = new FormData();
    body.append("file", f, f.name);
    try {
      const r = await fetch(`/api/greenfield-focus/studies/${sid}/values`, { method: "POST", body });
      const js = await r.json().catch(() => ({}));
      onDone(r.ok ? js : { error: js.detail ?? `upload failed (${r.status})` });
    } finally { setBusy(false); }
  };
  return (
    <>
      <button className="secondary" disabled={busy} onClick={() => input.current?.click()}>{busy ? "Importing…" : "⤒ Import values"}</button>
      <input ref={input} type="file" accept=".xlsx" hidden onChange={(e) => { send(e.target.files?.[0]); e.target.value = ""; }} />
    </>
  );
}

export default function GreenfieldFocus() {
  const cfg = useApi<any>("/greenfield-focus/config");
  const list = useApi<any[]>("/greenfield-focus/studies");
  const [sid, setSid] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [data, setData] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [weights, setWeights] = useState<Weights>({ groups: {}, criteria: {} });
  const [live, setLive] = useState<any>(null);
  const [aiOpen, setAiOpen] = useState(false);

  useEffect(() => {
    if (list.data?.length && (!sid || !list.data.some((s) => s.study_id === sid))) setSid(list.data[0].study_id);
  }, [list.data, sid]);
  const load = (id: string) => api.get<any>(`/greenfield-focus/studies/${id}`).then((d) => {
    setData(d); setWeights(d.study.weights ?? { groups: {}, criteria: {} }); setLive(null); setErr(null);
  }).catch((e) => setErr(e.message));
  useEffect(() => { if (sid) load(sid); else setData(null); }, [sid]);

  const saved = JSON.stringify(data?.study?.weights ?? { groups: {}, criteria: {} });
  const dirty = data != null && JSON.stringify(weights) !== saved;
  useEffect(() => {   // live recompute while the weights move (not saved)
    if (!sid || !dirty) { setLive(null); return; }
    const t = setTimeout(() => api.post<any>(`/greenfield-focus/studies/${sid}/compute`, { weights })
      .then((r) => setLive(r.result)).catch((e) => setErr(e.message)), 200);
    return () => clearTimeout(t);
  }, [weights, sid, dirty]);

  const apply = (p: Promise<any>, msg?: string) => p.then((d) => {
    setData(d); setWeights(d.study.weights); setLive(null); setErr(null);
    const f = d.findings ?? d.import_report?.findings ?? [];
    setNote(msg ? `${msg}${f.length ? ` · ${f.map((x: any) => x.message).join(" · ")}` : ""}` : f.length ? f.map((x: any) => x.message).join(" · ") : null);
    list.reload();
  });

  const res = live ?? data?.result;
  const study = data?.study;
  const rank = new Map<string, number>((res?.scorecard ?? []).filter((r: any) => r.total_score != null).map((r: any) => [r.candidate_id, r.rank]));
  const lead = res?.scorecard?.find((r: any) => r.rank === 1 && r.total_score != null);
  const rob = new Map<string, any>((res?.robustness ?? []).map((r: any) => [r.candidate_id, r]));
  const names = new Map<string, string>((study?.candidates ?? []).map((c: any) => [c.candidate_id, c.name]));
  const covAvg = res?.scorecard?.length ? res.scorecard.reduce((a: number, r: any) => a + (r.coverage ?? 0), 0) / res.scorecard.length : null;
  const flips = (res?.flips ?? []).filter((f: any) => f.flip_share != null).sort((a: any, b: any) =>
    Math.abs(a.flip_share - a.current_share) - Math.abs(b.flip_share - b.current_share));

  return (
    <>
      <PageHead overline="Option" title="Greenfield focus region">
        Where exactly in the chosen region? Candidate locations scored on non-financial criteria, with workshop weights.
      </PageHead>
      <ErrorBox error={cfg.error ?? list.error ?? err} />

      <section className="panel strip">
        <div className="strip-row">
          <div className="strip-title">
            <b>Study</b>{" "}
            <select value={sid ?? ""} onChange={(e) => setSid(e.target.value || null)} disabled={!list.data?.length}>
              {!list.data?.length && <option value="">no study yet</option>}
              {(list.data ?? []).map((s) => <option key={s.study_id} value={s.study_id}>{s.label} · {s.region} · {s.candidates} candidates</option>)}
            </select>
            {study?.source_run_id && <span className="small muted"> · from run {study.source_run_id}</span>}
          </div>
          {sid && <>
            <a className="button secondary" href={`/api/greenfield-focus/studies/${sid}/template`}>⤓ Values template</a>
            <Uploader sid={sid} onDone={(r) => r.error ? setErr(r.error) : apply(Promise.resolve(r),
              `Imported ${r.import_report.values} value(s), ${r.import_report.candidates_added} new candidate(s)`)} />
            <button className="secondary" onClick={() => setAiOpen(!aiOpen)}>Import another format (AI)</button>
            <a className="button secondary" href={`/api/greenfield-focus/studies/${sid}/export`}>⤓ Excel export</a>
          </>}
          <button onClick={() => setCreating(true)}>+ New study</button>
        </div>
        {note && <p className="small" style={{ margin: "8px 0 0" }}><Status value="info" label={note} /></p>}
        {cfg.data?.studies_dir && <p className="small muted" style={{ margin: "8px 0 0" }}>
          Study files: <code>{cfg.data.studies_dir_abs}/{sid ?? "<study_id>"}/</code> (study.json, values.json, results.json —
          written by this page). Values come in through the <b>values template</b> (⤓ then ⤒), the <i>Criteria values</i> table,
          or <b>Import another format (AI)</b> for any statistics file (employment by region, labour availability, logistics, energy…).
        </p>}
        {aiOpen && sid && <div style={{ marginTop: 10 }}><ImportAssist target="greenfield_focus" studyId={sid}
          onDone={() => load(sid)} onClose={() => setAiOpen(false)} /></div>}
      </section>

      {creating && <NewStudy onCancel={() => setCreating(false)} onCreated={(id) => { setCreating(false); list.reload(); setSid(id); }} />}
      {list.data?.length === 0 && !creating && <p className="small muted">No focus study yet. Demo: <code>python -m demo_data_generator.greenfield_focus</code></p>}

      {study && res && cfg.data && (
        <>
          <div className="kpis">
            <Kpi label="Leading candidate" value={lead ? lead.name : "–"} sub={lead ? `score ${fmt.num(lead.total_score, 0)} / 100` : "no value yet"} />
            <Kpi label="Robustness" value={lead ? fmt.pct(rob.get(lead.candidate_id)?.share_first, 0) : "–"}
              sub={`first in ${res.robustness_settings.draws} weight draws (±${fmt.pct(res.robustness_settings.perturbation, 0)})`} />
            <Kpi label="Candidates" value={study.candidates.length} sub={study.region} />
            <Kpi label="Data coverage" value={fmt.pct(covAvg, 0)} sub={`${res.missing.length} value(s) to collect`} />
          </div>
          <div className="grid two">
            <Panel title="Candidates map" exportRows={study.candidates}>
              <FocusMap candidates={study.candidates} rank={rank} />
            </Panel>
            <Panel title="Scorecard" exportRows={res.scorecard}>
              <Scorecard rows={res.scorecard.filter((r: any) => r.total_score != null)} groups={res.groups} />
              {res.scorecard.some((r: any) => r.total_score == null) && (
                <p className="small muted">No value yet: {res.scorecard.filter((r: any) => r.total_score == null).map((r: any) => r.name).join(", ")}.</p>
              )}
            </Panel>
          </div>
          <WeightsPanel cfg={cfg.data} weights={weights} result={res} dirty={dirty} onChange={setWeights}
            onReset={() => setWeights({ groups: {}, criteria: {} })}
            onSave={() => apply(api.put(`/greenfield-focus/studies/${sid}/weights`, weights), "Weights saved").catch((e) => setErr(e.message))} />
          <div className="grid two">
            <Panel title="Robustness to the weights">
              <Table rows={[...res.robustness].sort((a, b) => b.share_first - a.share_first)} rowKey={(r) => r.candidate_id} cols={[
                { key: "name", label: "Candidate" },
                { key: "share_first", label: "First in", render: (r) => (
                  <span className="row" style={{ gap: 6 }}>
                    <span style={{ display: "inline-block", height: 8, width: `${Math.round(110 * (r.share_first ?? 0))}px`, background: rankColour(rank.get(r.candidate_id)), borderRadius: 2 }} />
                    {fmt.pct(r.share_first, 0)}
                  </span>) },
                { key: "rank_min", label: "Rank range", render: (r) => r.rank_min === r.rank_max ? `${r.rank_min}` : `${r.rank_min} – ${r.rank_max}` },
              ]} />
            </Panel>
            <Panel title="What weight changes the winner">
              {flips.length === 0 ? <p className="small muted">No single weight change makes another candidate win.</p> : (
                <Table rows={flips.slice(0, 8)} rowKey={(r) => `${r.kind}${r.id}`} cols={[
                  { key: "label", label: "Weight", render: (r) => <>{r.label} <span className="muted small">{r.kind}</span></> },
                  { key: "current_share", label: "Now", align: "right", render: (r) => fmt.pct(r.current_share, 0) },
                  { key: "flip_share", label: "Flips at", align: "right", render: (r) => <b>{fmt.pct(r.flip_share, 0)}</b> },
                  { key: "new_winner_name", label: "New winner" },
                ]} />
              )}
            </Panel>
          </div>
          <CandidatesEditor candidates={study.candidates}
            onSave={(c) => apply(api.put(`/greenfield-focus/studies/${sid}/candidates`, c), "Candidates saved")} />
          <ValuesGrid cfg={cfg.data} study={study} values={data.values} result={res}
            onCommit={(e) => apply(api.patch(`/greenfield-focus/studies/${sid}/values`, e)).catch((x) => setErr(x.message))} />
          {res.missing.length > 0 && (
            <Panel title="Items to collect">
              <Table rows={res.missing.map((m: any) => ({ ...m, name: names.get(m.candidate_id) }))} cols={[
                { key: "name", label: "Candidate" }, { key: "criterion", label: "Criterion" }, { key: "unit", label: "Unit" },
                { key: "effective_weight", label: "Weight", align: "right", render: (m) => fmt.pct(m.effective_weight, 1) },
                { key: "definition", label: "Where to find it" },
              ]} />
            </Panel>
          )}
          {res.cost_view?.some((r: any) => r.operator_cost_per_fte != null || r.electricity_per_mwh != null || r.land_per_m2 != null) && (
            <Panel title="Cost view (from benchmarks)">
              <Table rows={res.cost_view} rowKey={(r) => r.candidate_id} cols={[
                { key: "name", label: "Candidate" }, { key: "country", label: "Country" },
                { key: "operator_cost_per_fte", label: "Operator €/FTE", align: "right", render: (r) => fmt.num(r.operator_cost_per_fte) },
                { key: "technician_cost_per_fte", label: "Technician €/FTE", align: "right", render: (r) => fmt.num(r.technician_cost_per_fte) },
                { key: "electricity_per_mwh", label: "Power €/MWh", align: "right", render: (r) => fmt.num(r.electricity_per_mwh) },
                { key: "land_per_m2", label: "Land €/m²", align: "right", render: (r) => fmt.num(r.land_per_m2) },
                { key: "country_cost_index", label: "Cost index", align: "right", render: (r) => fmt.num(r.country_cost_index, 2) },
              ]} />
              <p className="small muted">Generic benchmark database, by country — shown alongside, not part of the score.</p>
            </Panel>
          )}
        </>
      )}
    </>
  );
}
