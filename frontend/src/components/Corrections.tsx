import { useState } from "react";
import { api, cell } from "../api";
import { useApi } from "../hooks";
import { ErrorBox, Panel, Status, Table } from "./ui";

const NOT_EDITABLE = new Set(["source", "comment"]);

/** Correct one value of the selected row (rule A21, proposed): saved with author and reason in
 *  config/manual_corrections.csv, applied at the next data pipeline run with full lineage. */
export function CorrectionForm({ table, rowKey, keyFields, row, onSaved }: {
  table: string; rowKey: string; keyFields: string[]; row: Record<string, any>; onSaved: () => void;
}) {
  const fields = Object.keys(row).filter((f) => !keyFields.includes(f) && !NOT_EDITABLE.has(f));
  const [field, setField] = useState(fields[0] ?? "");
  const [value, setValue] = useState("");
  const [author, setAuthor] = useState("");
  const [reason, setReason] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const save = () => {
    setErr(null); setMsg(null);
    api.post("/data/corrections", { table, key: rowKey, field, value, author, reason })
      .then((r) => { setMsg(r.note); setValue(""); setReason(""); onSaved(); })
      .catch((e) => setErr(e.message));
  };
  return (
    <Panel title={`Correct a value — ${table} ${rowKey}`}>
      <ErrorBox error={err} />
      {msg && <p><Status value="done" label={msg} /></p>}
      <div className="form-grid">
        <label>Field</label>
        <select value={field} onChange={(e) => setField(e.target.value)}>
          {fields.map((f) => <option key={f}>{f}</option>)}
        </select>
        <label>Current value</label>
        <span>{cell(row[field]) || <span className="muted">empty</span>}</span>
        <label>Corrected value</label>
        <input value={value} onChange={(e) => setValue(e.target.value)} placeholder="In the table's unit (bottles, litres, EUR, km)" />
        <label>Corrected by</label>
        <input value={author} onChange={(e) => setAuthor(e.target.value)} placeholder="Your name" />
        <label>Reason / source</label>
        <input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="e.g. confirmed by the plant controller on …" />
        <span />
        <div className="row">
          <button disabled={!field || !value.trim() || !author.trim() || !reason.trim()} onClick={save}>Save correction</button>
          <span className="small muted">Saved in config/manual_corrections.csv; applied at the next data pipeline run, traced in
            the lineage and listed in the validation log.</span>
        </div>
      </div>
    </Panel>
  );
}

const STATUS_KIND: Record<string, string> = { applied: "done", pending: "queued", not_applied: "failed", superseded: "disabled" };

export function CorrectionsList({ refresh }: { refresh: number }) {
  const list = useApi<any[]>(`/data/corrections?r=${refresh}`);
  if (!list.data?.length) return null;
  return (
    <Panel title="Manual corrections">
      <ErrorBox error={list.error} />
      <Table rows={list.data} rowKey={(r) => String(r.line)} cols={[
        { key: "timestamp", label: "When", render: (r) => r.timestamp?.replace("T", " ") },
        { key: "table", label: "Table" }, { key: "key", label: "Key" }, { key: "field", label: "Field" },
        { key: "value", label: "Value" }, { key: "author", label: "By" }, { key: "reason", label: "Reason" },
        { key: "status", label: "Status", render: (r) => <Status value={STATUS_KIND[r.status] ?? r.status} label={r.status.replace("_", " ")} /> },
        { key: "message", label: "" },
      ]} />
    </Panel>
  );
}
