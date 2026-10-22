import { useEffect, useState } from "react";
import { api } from "../api";
import { ErrorBox, Panel, Status } from "./ui";

type Job = { id: string; kind: string; scenario?: string; status: string; current_step: string; log: string[];
  started_at: string; finished_at: string };

/** Launch pipeline steps / optimisation runs and follow their log (one job at a time). */
export function JobRunner({ scenarios, onDone }: { scenarios: string[]; onDone?: () => void }) {
  const [job, setJob] = useState<Job | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [scenario, setScenario] = useState("all");
  const [allowNotReady, setAllowNotReady] = useState(false);

  useEffect(() => {
    api.get<Job[]>("/jobs").then((js) => {
      const live = js.find((j) => j.status === "running" || j.status === "queued");
      if (live) api.get<Job>(`/jobs/${live.id}`).then(setJob);
    }).catch(() => undefined);
  }, []);

  useEffect(() => {
    if (!job || (job.status !== "running" && job.status !== "queued")) return;
    const t = setInterval(() => {
      api.get<Job>(`/jobs/${job.id}`).then((j) => {
        setJob(j);
        if (j.status === "done" || j.status === "failed") onDone?.();
      });
    }, 1500);
    return () => clearInterval(t);
  }, [job, onDone]);

  const start = (kind: string, sc?: string) => {
    setError(null);
    api.post<Job>("/jobs", { kind, scenario: sc, allow_not_ready: allowNotReady }).then(setJob)
      .catch((e) => setError(e.message));
  };
  const busy = job?.status === "running" || job?.status === "queued";

  return (
    <Panel title="Run" actions={job && <Status value={job.status} />}>
      <ErrorBox error={error} />
      <div className="row">
        <button className="secondary" disabled={busy} onClick={() => start("demo_data")}
          title="Regenerates the fictional client files (round 1 + round-2 answers), then ingestion, quality, model review">
          Regenerate demo data
        </button>
        <button className="secondary" disabled={busy} onClick={() => start("pipeline")}
          title="Ingestion → quality → model review">
          Run data pipeline
        </button>
        <span className="spacer" />
        <select value={scenario} onChange={(e) => setScenario(e.target.value)} disabled={busy}>
          <option value="all">All scenarios</option>
          {scenarios.map((s) => <option key={s} value={s}>{s}</option>)}
        </select>
        <label className="small muted row" title="Demo only — results are stamped NOT VALIDATED DATA">
          <input type="checkbox" checked={allowNotReady} onChange={(e) => setAllowNotReady(e.target.checked)} />
          allow not ready
        </label>
        <button className="secondary" disabled={busy || scenario === "all"} onClick={() => start("check", scenario)}
          title="Runs the selected scenario twice in temporary folders and compares everything (takes twice as long)">
          Check reproducibility
        </button>
        <button disabled={busy} onClick={() => start("optimise", scenario)}>Run optimisation</button>
      </div>
      <p className="small muted">
        The optimisation takes about 1–3 minutes per scenario (plus the same per near-optimal alternative).
        It refuses to run while READINESS = NO.
      </p>
      {job && (
        <>
          <div className="small muted">
            {job.kind}{job.scenario ? ` (${job.scenario})` : ""} — started {job.started_at}
            {job.finished_at && `, finished ${job.finished_at}`} {busy && `— ${job.current_step}`}
          </div>
          <pre className="log">{job.log.join("\n")}</pre>
        </>
      )}
    </Panel>
  );
}
