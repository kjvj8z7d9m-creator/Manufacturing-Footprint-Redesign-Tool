import { useEffect, useState } from "react";
import { api, fmtDuration } from "../api";
import { useApi } from "../hooks";
import { Badge, ErrorBox, PageHead, Panel } from "../components/ui";

type Setup = {
  presets: { name: string; label: string; description: string }[];
  objectives: { name: string; label: string }[];
  layers: { name: string; label: string; supported: boolean; default: boolean; note: string }[];
};

/** Launch an optimisation with the options chosen for this run (objective, closure rules, optimised layers). */
export default function RunSetup() {
  const setup = useApi<Setup>("/run-setup");
  const ov = useApi<any>("/overview");
  const [preset, setPreset] = useState("opti");
  const [objective, setObjective] = useState("net_of_one_offs");
  const [allowClosures, setAllowClosures] = useState(true);
  const [maxClosures, setMaxClosures] = useState<string>("");
  const [optimiseDc, setOptimiseDc] = useState(false);
  const [maxDcClosures, setMaxDcClosures] = useState<string>("");
  const [greenfield, setGreenfield] = useState(false);
  const [maxGreenfields, setMaxGreenfields] = useState<string>("");
  const [allowNotReady, setAllowNotReady] = useState(false);
  const [job, setJob] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const runs = useApi<any[]>("/scenarios");
  const [now, setNow] = useState(Date.now());
  // a run launched before leaving the page is picked up again
  useEffect(() => {
    api.get<any[]>("/jobs").then((js) => {
      const live = js.find((j) => j.kind === "optimise" && (j.status === "running" || j.status === "queued"));
      if (live) api.get(`/jobs/${live.id}`).then(setJob);
    }).catch(() => undefined);
  }, []);
  useEffect(() => {
    if (!job || (job.status !== "running" && job.status !== "queued")) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [job]);

  useEffect(() => {
    if (!job || (job.status !== "running" && job.status !== "queued")) return;
    const t = setInterval(() => api.get(`/jobs/${job.id}`).then(setJob).catch(() => undefined), 2000);
    return () => clearInterval(t);
  }, [job]);

  const launch = () => {
    setErr(null);
    const settings: Record<string, any> = { objective, allow_site_closures: allowClosures, optimise_dc: optimiseDc };
    if (allowClosures && maxClosures !== "") settings.max_site_closures = Number(maxClosures);
    if (optimiseDc && maxDcClosures !== "") settings.max_dc_closures = Number(maxDcClosures);
    settings.greenfield = greenfield;
    if (greenfield && maxGreenfields !== "") settings.max_greenfields = Number(maxGreenfields);
    api.post("/jobs", { kind: "optimise", scenario: preset, settings, allow_not_ready: allowNotReady })
      .then(setJob).catch((e) => setErr(e.message));
  };

  const ready = ov.data?.ready;
  const running = job && (job.status === "running" || job.status === "queued");
  const TYPICAL: Record<string, number> = { now: 60, opti: 420, bold: 540 };
  const last = (runs.data ?? []).find((r) => r.name === preset && r.run_seconds)?.run_seconds;
  const expected = last ?? TYPICAL[preset];
  const startedMs = job?.started_at ? new Date(job.started_at.replace(" ", "T")).getTime() : NaN;
  const endMs = job?.finished_at ? new Date(job.finished_at.replace(" ", "T")).getTime() : now;
  const elapsed = Number.isNaN(startedMs) ? null : Math.max(0, (endMs - startedMs) / 1000);
  return (
    <>
      <PageHead overline="Optimisation" title="Run optimisation">
        Choose what the optimiser may change for this run. The constraint register still applies (only validated
        rules); these options never change it. Every run is saved in the Scenario library with its options.
      </PageHead>
      <ErrorBox error={setup.error ?? err} />
      {ov.data && !ready && (
        <div className="error">READINESS = NO — the run will be refused unless you tick “demo only” below
          (results then stamped NOT VALIDATED DATA). See the Overview and Data quality pages.</div>
      )}
      {setup.data && (
        <div className="grid-2">
          <Panel title="1 · Scenario preset">
            {setup.data.presets.map((p) => (
              <label key={p.name} className="radio-row">
                <input type="radio" name="preset" checked={preset === p.name} onChange={() => setPreset(p.name)} />
                <span><b>{p.label}</b><div className="small muted">{p.description}</div></span>
              </label>
            ))}
          </Panel>
          <Panel title="2 · Objective">
            {setup.data.objectives.map((o) => (
              <label key={o.name} className="radio-row">
                <input type="radio" name="objective" checked={objective === o.name} onChange={() => setObjective(o.name)} />
                <span>{o.label}</span>
              </label>
            ))}
            <p className="small muted">With “recurring only”, closures and transfers are free for the optimiser: it
              will close more. Their one-off cost and the payback are still reported.</p>
          </Panel>
          <Panel title="3 · Layers the optimiser may change">
            {setup.data.layers.map((l) => (
              <label key={l.name} className="radio-row">
                <input type="checkbox" disabled={!l.supported || l.name === "bottling"}
                  checked={l.name === "bottling" ? true : l.name === "dc" ? optimiseDc : false}
                  onChange={(e) => l.name === "dc" && setOptimiseDc(e.target.checked)} />
                <span><b>{l.label}</b> {!l.supported && <Badge kind="neutral">fixed in V1</Badge>}
                  <div className="small muted">{l.note}</div></span>
              </label>
            ))}
            {optimiseDc && (
              <div className="form-grid">
                <label>Max DC closures</label>
                <input type="number" min={0} value={maxDcClosures} placeholder="no limit"
                  onChange={(e) => setMaxDcClosures(e.target.value)} />
              </div>
            )}
            {optimiseDc && <p className="small muted">The DC layer makes the model larger: count about 10 minutes.</p>}
          </Panel>
          <Panel title="4 · Rules for bottling sites">
            <label className="radio-row">
              <input type="checkbox" checked={allowClosures} onChange={(e) => setAllowClosures(e.target.checked)} />
              <span>Site closures allowed<div className="small muted">Off: every bottling site stays open (lines can still stop)</div></span>
            </label>
            {allowClosures && (
              <div className="form-grid">
                <label>Max site closures</label>
                <input type="number" min={0} value={maxClosures} placeholder="preset's value"
                  onChange={(e) => setMaxClosures(e.target.value)} />
              </div>
            )}
            <label className="radio-row">
              <input type="checkbox" checked={greenfield} onChange={(e) => setGreenfield(e.target.checked)} />
              <span>Greenfield sites allowed<div className="small muted">Candidates generated from the benchmark
                database (best of each region): the optimiser may open new bottling sites, capex included</div></span>
            </label>
            {greenfield && (
              <div className="form-grid">
                <label>Max greenfield sites</label>
                <input type="number" min={0} value={maxGreenfields} placeholder="no limit"
                  onChange={(e) => setMaxGreenfields(e.target.value)} />
              </div>
            )}
          </Panel>
        </div>
      )}
      <Panel title="Launch">
        <div className="row">
          <button onClick={launch} disabled={!!running}>{running ? "Running…" : "Run optimisation"}</button>
          <label className="small"><input type="checkbox" checked={allowNotReady}
            onChange={(e) => setAllowNotReady(e.target.checked)} /> demo only: run even if READINESS = NO</label>
          <span className="small muted">Expected ≈ {fmtDuration(expected)}{last ? " (last run of this preset)" : " (typical)"}
            {(optimiseDc || greenfield) ? " + a few minutes for the DC / greenfield options" : ""}</span>
          {job && <span className="small"><b>{job.status}</b>{elapsed != null && <> · ⏱ {fmtDuration(elapsed)}</>} {running ? job.current_step : ""}</span>}
          {job?.status === "done" && <a href="#library">→ open the Scenario library</a>}
        </div>
        {job?.log?.length > 0 && <pre className="log">{job.log.slice(-25).join("\n")}</pre>}
      </Panel>
    </>
  );
}
