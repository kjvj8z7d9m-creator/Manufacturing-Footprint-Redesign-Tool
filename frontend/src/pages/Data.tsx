import { useState } from "react";
import { cell, fmt } from "../api";
import { useApi } from "../hooks";
import { ErrorBox, Panel, Table, PageHead } from "../components/ui";
import { CorrectionForm, CorrectionsList } from "../components/Corrections";

export default function Data() {
  const tables = useApi<any[]>("/data/tables");
  const [name, setName] = useState("sites");
  const [q, setQ] = useState("");
  const [offset, setOffset] = useState(0);
  const [sel, setSel] = useState<{ key: string; row?: any } | null>(null);
  const [saved, setSaved] = useState(0);
  const table = useApi<any>(`/data/tables/${name}?offset=${offset}&limit=200&q=${encodeURIComponent(q)}`);
  const lineage = useApi<any[]>(sel ? `/data/lineage?table=${name}&key=${encodeURIComponent(sel.key)}` : null);
  const keyOf = (r: any) => (table.data?.key ?? []).map((k: string) => r[k]).join("|");

  return (
    <>
      <PageHead overline="Consolidated data" title="Data">The consolidated Excel, table by table. Click a row to see where each value comes from — file, sheet and row — and to correct a value (with your name and a reason).</PageHead>
      <ErrorBox error={tables.error} />
      <Panel title="Tables">
        <Table rows={tables.data ?? []} onRowClick={(r) => { setName(r.name); setOffset(0); setQ(""); setSel(null); }}
          cols={[
            { key: "name", label: "Table", render: (r) => <b>{r.name === name ? "▸ " : ""}{r.name}</b> },
            { key: "description", label: "Content" },
            { key: "rows", label: "Rows", align: "right" },
            { key: "incomplete", label: "Incomplete", align: "right" },
            { key: "score", label: "Quality score", align: "right", render: (r) => r.score == null ? "–" : `${r.score} %` },
            { key: "pct_values_client", label: "% client", align: "right" },
            { key: "pct_values_template", label: "% template", align: "right" },
            { key: "pct_values_assumption", label: "% assumption", align: "right" },
          ]} />
      </Panel>
      <Panel title={`${name} — ${fmt.num(table.data?.total)} rows`} actions={
        <div className="row">
          <input placeholder="Search…" value={q} onChange={(e) => { setQ(e.target.value); setOffset(0); }} />
          <button className="secondary" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 200))}>◀</button>
          <span className="small muted">{offset + 1}–{Math.min(offset + 200, table.data?.total ?? 0)}</span>
          <button className="secondary" disabled={offset + 200 >= (table.data?.total ?? 0)} onClick={() => setOffset(offset + 200)}>▶</button>
        </div>}>
        <ErrorBox error={table.error} />
        {table.data && (
          <Table rows={table.data.rows} onRowClick={(r) => setSel({ key: keyOf(r), row: r })}
            cols={table.data.columns.map((c: string) => ({ key: c, align: typeof table.data.rows[0]?.[c] === "number" ? "right" : "left" }))} />
        )}
      </Panel>
      {sel && (
        <Panel title={`Lineage — ${name} ${sel.key}`}>
          <Table rows={lineage.data ?? []} cols={[
            { key: "field", label: "Field" }, { key: "value", label: "Value", render: (r) => cell(r.value) },
            { key: "source_type", label: "Source type" }, { key: "source_id", label: "Source" },
            { key: "ref", label: "File ! sheet ! row" },
          ]} />
        </Panel>
      )}
      {sel?.row && table.data && (
        <CorrectionForm key={`${name}|${sel.key}`} table={name} rowKey={sel.key} keyFields={table.data.key} row={sel.row}
          onSaved={() => setSaved((n) => n + 1)} />
      )}
      <CorrectionsList refresh={saved} />
    </>
  );
}
