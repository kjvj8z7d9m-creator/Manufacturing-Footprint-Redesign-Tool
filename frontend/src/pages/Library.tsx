import { useState } from "react";
import { api, fmt } from "../api";
import { useApi } from "../hooks";
import { Badge, ErrorBox, PageHead, Panel, Table } from "../components/ui";
import { DeckButton } from "../components/Jobs";
import { fmtDuration } from "../api";

/** Opens a run on the Results page (read there once, then cleared). */
export const OPEN_RUN_KEY = "openRun";

export default function Library() {
  const [showArchived, setShowArchived] = useState(false);
  const runs = useApi<any[]>(`/runs?include_archived=${showArchived}`);
  const [selected, setSelected] = useState<string[]>([]);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const toggle = (id: string) => setSelected((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]));
  const open = (r: any) => {
    try { sessionStorage.setItem(OPEN_RUN_KEY, r.run_id); } catch { /* private mode */ }
    location.hash = "results";
  };
  const archive = (r: any) =>
    api.patch(`/runs/${r.run_id}`, { archived: !r.archived }).then(runs.reload).catch((e) => setErr(e.message));
  const rerun = (r: any) =>
    api.post("/jobs", { kind: "optimise", scenario: r.name, parent: r.run_id })
      .then(() => setMsg(`Rerun of ${r.label} started from ${r.run_id} with today's data and constraints — `
        + "follow it on the Overview page; the new run will appear here, linked to its parent."))
      .catch((e) => setErr(e.message));

  return (
    <>
      <PageHead overline="Optimisation" title="Scenario library">
        Every optimisation run is kept, never overwritten. Reopen any run, rerun it after changing data or
        constraints (the new run keeps a link to its parent), archive what is no longer relevant, and export one run
        or a side-by-side comparison to Excel. A run is flagged <b>potentially obsolete</b> when the consolidated
        data has changed since it was computed.
      </PageHead>
      <ErrorBox error={runs.error ?? err} />
      {msg && <div className="insight">{msg}</div>}
      <Panel title={`Runs (${runs.data?.length ?? 0})`} actions={
        <div className="row">
          <DeckButton />
          <label className="small"><input type="checkbox" checked={showArchived}
            onChange={(e) => setShowArchived(e.target.checked)} /> show archived</label>
          <a className={`button ${selected.length ? "" : "disabled"}`} aria-disabled={!selected.length}
            href={selected.length ? `/api/runs/compare.xlsx?ids=${selected.map(encodeURIComponent).join(",")}` : undefined}>
            Compare {selected.length || ""} in Excel
          </a>
        </div>}>
        {runs.data?.length === 0 && <p className="muted">No run yet — launch the optimisation from the Overview page.</p>}
        <Table rows={runs.data ?? []} rowKey={(r) => r.run_id} cols={[
          { key: "sel", label: "", render: (r) => (
            <input type="checkbox" checked={selected.includes(r.run_id)} onChange={() => toggle(r.run_id)}
              aria-label={`select ${r.run_id}`} />) },
          { key: "label", label: "Scenario", render: (r) => <><b>{r.label}</b><div className="small muted">{r.run_id}</div></> },
          { key: "created_at", label: "Computed", render: (r) => (r.created_at ?? r.run_at ?? "").replace("T", " ").slice(0, 16) },
          { key: "run_seconds", label: "Run time", align: "right", render: (r) => fmtDuration(r.run_seconds) },
          { key: "parent_run_id", label: "Derived from", render: (r) => r.parent_run_id ?? "—" },
          { key: "stamp", label: "Data", render: (r) => (
            <>
              {r.stale === true && <Badge kind="warning">potentially obsolete</Badge>}
              {r.stale === false && <Badge kind="good">current data</Badge>}
              {r.stale == null && <Badge kind="neutral">unknown</Badge>}
              {r.stamp && !String(r.stamp).startsWith("VALIDATED") && <Badge kind="critical">not validated</Badge>}
              {r.baseline_name && <div className="small muted">baseline {r.baseline_name}</div>}
            </>) },
          { key: "savings_pct", label: "Savings", align: "right", sortValue: (r) => r.savings_pct,
            render: (r) => <>{fmt.pct(r.savings_pct)}<div className="small muted">{fmt.meur(r.savings, 0)}</div></> },
          { key: "sites_closed", label: "Sites closed", render: (r) => r.sites_closed ?? "–" },
          { key: "actions", label: "", render: (r) => (
            <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
              <button className="secondary" onClick={() => open(r)}>Open</button>
              <button className="secondary" onClick={() => rerun(r)}
                title="Run this scenario again with today's data and constraints, as a new run linked to this one">Rerun</button>
              <a className="button secondary" href={`/api/runs/${encodeURIComponent(r.run_id)}/results.xlsx`}>Excel</a>
              <button className="secondary" onClick={() => archive(r)}>{r.archived ? "Unarchive" : "Archive"}</button>
            </div>) },
        ]} />
      </Panel>
    </>
  );
}
