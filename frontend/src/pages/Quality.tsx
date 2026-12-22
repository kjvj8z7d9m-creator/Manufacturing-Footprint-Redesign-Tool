import { useState } from "react";
import { api } from "../api";
import { useApi } from "../hooks";
import { ErrorBox, Panel, Status, Table, PageHead } from "../components/ui";

const STATUSES = ["to_validate", "validated", "rejected", "for_information"];

function DecisionEditor({ item, onSaved }: { item: any; onSaved: () => void }) {
  const [status, setStatus] = useState(item.status);
  const [decision, setDecision] = useState(item.decision ?? "");
  const [by, setBy] = useState(item.validated_by ?? "");
  const [err, setErr] = useState<string | null>(null);
  const save = () =>
    api.put(`/quality/validation-log/${item.item_id}`, { status, decision, validated_by: by })
      .then(onSaved).catch((e) => setErr(e.message));
  return (
    <Panel title={`Decision — ${item.item_id}`}>
      <p className="muted">{item.description}</p>
      <p className="small muted">Suggested action: {item.suggested_action} · affected: {item.affected_keys}</p>
      <ErrorBox error={err} />
      <div className="form-grid">
        <label>Status</label>
        <select value={status} onChange={(e) => setStatus(e.target.value)}>
          {STATUSES.map((s) => <option key={s}>{s}</option>)}
        </select>
        <label>Decision / comment</label>
        <input value={decision} onChange={(e) => setDecision(e.target.value)} />
        <label>Validated by</label>
        <input value={by} onChange={(e) => setBy(e.target.value)} placeholder="Your name" />
        <span />
        <div className="row"><button onClick={save}>Save decision</button>
          <span className="small muted">Saved in config/validation_decisions.csv — validating records a decision, it does not change the data.</span></div>
      </div>
    </Panel>
  );
}

export default function Quality() {
  const q = useApi<any>("/quality");
  const [filters, setFilters] = useState({ category: "", status: "to_validate", severity: "", owner: "" });
  const qs = new URLSearchParams(filters).toString();
  const log = useApi<any[]>(`/quality/validation-log?${qs}`);
  const [sel, setSel] = useState<any>(null);
  const set = (k: string) => (e: any) => setFilters({ ...filters, [k]: e.target.value });
  return (
    <>
      <PageHead overline="Validation" title="Data quality" actions={q.data && <Status value={q.data.status} label={`Status: ${q.data.status}`} />}>Checks on the consolidated data, and the validation log: everything a human must confirm before the numbers are trusted.</PageHead>
      <ErrorBox error={q.error} />
      <Panel title={`Validation log — ${log.data?.length ?? 0} items`} actions={
        <div className="row">
          <select value={filters.status} onChange={set("status")}><option value="">any status</option>{STATUSES.map((s) => <option key={s}>{s}</option>)}</select>
          <select value={filters.severity} onChange={set("severity")}><option value="">any severity</option>{["blocking", "warning", "info"].map((s) => <option key={s}>{s}</option>)}</select>
          <select value={filters.category} onChange={set("category")}><option value="">any category</option>
            {["missing_data", "assumption", "conflict", "unrecognised_label", "data_anomaly", "automatic_correction"].map((s) => <option key={s}>{s}</option>)}</select>
          <select value={filters.owner} onChange={set("owner")}><option value="">any owner</option><option>client</option><option>consultant</option></select>
        </div>}>
        <Table rows={log.data ?? []} onRowClick={setSel} rowKey={(r) => r.item_id} cols={[
          { key: "item_id", label: "Item" }, { key: "category", label: "Category" },
          { key: "severity", render: (r) => <Status value={r.severity} /> }, { key: "owner" },
          { key: "status", render: (r) => <Status value={r.status} /> }, { key: "table" }, { key: "key" },
          { key: "description", label: "Description" }, { key: "decision", label: "Decision" },
        ]} />
      </Panel>
      {sel && <DecisionEditor key={sel.item_id} item={sel} onSaved={() => { setSel(null); log.reload(); }} />}
      <div className="grid two">
        <Panel title="Score by table">
          <Table rows={q.data?.by_table ?? []} cols={[
            { key: "table" }, { key: "rows", align: "right" }, { key: "blocking", align: "right" },
            { key: "warning", align: "right" }, { key: "score", label: "score %", align: "right" },
          ]} />
        </Panel>
        <Panel title="Findings by check">
          <Table rows={q.data?.by_check ?? []} cols={[
            { key: "check_id", label: "Check" }, { key: "check_title", label: "Title" },
            { key: "severity", render: (r) => <Status value={r.severity} /> }, { key: "count", align: "right" },
          ]} />
        </Panel>
      </div>
    </>
  );
}
