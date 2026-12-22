// AI-assisted import of benchmark / greenfield-focus data in any format (rule A23, proposed).
// The assistant proposes a column mapping only; every value of the preview is read and converted by the tool.
// Nothing is written before Accept (name required). A saved recipe re-applies the mapping without the assistant.
import { DragEvent, ReactNode, useRef, useState } from "react";
import { api, cell } from "../api";
import { ErrorBox, Status, Table } from "./ui";
import { AiBadge, AiOff, Author, useAiStatus, useAuthor } from "./AiSuggest";

/** Drag-and-drop zone + click to choose (one file). */
export function DropZone({ accept, busy, label, hint, onFile }: {
  accept: string; busy?: boolean; label: ReactNode; hint?: ReactNode; onFile: (f: File) => void;
}) {
  const [over, setOver] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const drop = (e: DragEvent) => { e.preventDefault(); setOver(false); const f = e.dataTransfer.files?.[0]; if (f) onFile(f); };
  return (
    <div className={`dropzone${over ? " over" : ""}`} onDragOver={(e) => { e.preventDefault(); setOver(true); }}
      onDragLeave={() => setOver(false)} onDrop={drop} onClick={() => input.current?.click()} role="button" tabIndex={0}
      onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") input.current?.click(); }}>
      <b>{busy ? "Working…" : label}</b>
      {hint && <span className="small muted">{hint}</span>}
      <input ref={input} type="file" accept={accept} hidden
        onChange={(e) => { const f = e.target.files?.[0]; if (f) onFile(f); e.target.value = ""; }} />
    </div>
  );
}

const STATUS_LABEL: Record<string, [string, string]> = {
  new_row: ["ok", "new row"], fill: ["ok", "fills an empty cell"], same: ["info", "same value"],
  conflict: ["warning", "conflict"], currency_mismatch: ["blocking", "other currency — not written"],
};

export function ImportAssist({ target, studyId, onDone, onClose }: {
  target: "benchmarks" | "greenfield_focus"; studyId?: string; onDone?: () => void; onClose: () => void;
}) {
  const ai = useAiStatus();
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [up, setUp] = useState<any>(null);
  const [out, setOut] = useState<any>(null);
  const [fromAi, setFromAi] = useState(false);
  const [tick, setTick] = useState<Set<string>>(new Set());
  const [author, setAuthor] = useAuthor();
  const [confidence, setConfidence] = useState("medium");
  const [recipe, setRecipe] = useState("");
  const [done, setDone] = useState<any>(null);
  const base = { target, study_id: studyId ?? null };

  const upload = async (f: File) => {
    setErr(null); setOut(null); setDone(null); setUp(null); setBusy(true);
    const body = new FormData();
    body.append("file", f, f.name);
    body.append("target", target);
    if (studyId) body.append("study_id", studyId);
    try {
      const r = await fetch("/api/import-assist/upload", { method: "POST", body });
      const js = await r.json().catch(() => ({}));
      if (!r.ok) setErr(js.detail ?? `upload failed (${r.status})`);
      else { setUp(js); setRecipe(js.file.replace(/\.(xlsx|csv)$/i, "")); }
    } finally { setBusy(false); }
  };
  const run = (p: Promise<any>, ai: boolean) => {
    setBusy(true); setErr(null); setOut(null); setDone(null);
    p.then((o) => { setOut(o); setFromAi(ai); setTick(new Set()); }).catch((e) => setErr(e.message)).finally(() => setBusy(false));
  };
  const suggest = () => run(api.post("/import-assist/suggest", { ...base, upload_id: up.upload_id }), true);
  const applyRecipe = (id: string) => run(api.post("/import-assist/preview", { ...base, upload_id: up.upload_id, recipe: id }), false);
  const accept = () => {
    setBusy(true); setErr(null);
    api.post("/import-assist/accept", { ...base, upload_id: up.upload_id, mapping: out.mapping, author, confidence,
      overwrite: [...tick], recipe_name: recipe.trim() || null })
      .then((r) => { setDone(r); setOut(null); onDone?.(); }).catch((e) => setErr(e.message)).finally(() => setBusy(false));
  };
  const pv = out?.preview;
  const toWrite = pv ? pv.counts.new_row + pv.counts.fill + tick.size : 0;
  const conflicts = (pv?.cells ?? []).filter((c: any) => c.status === "conflict");

  return (
    <div className="ai-card">
      <div className="strip-row">
        <div className="strip-title"><b>Import another format</b> <span className="small muted">— any .xlsx / .csv
          ({target === "benchmarks" ? "benchmark extract, public statistics by country / region" : "regional statistics, labour, logistics, energy…"}).
          The assistant proposes which column goes where; the tool reads and converts every value.</span></div>
        <button className="secondary" onClick={onClose}>×</button>
      </div>
      <DropZone accept=".xlsx,.csv" busy={busy} onFile={upload} label="Drop the file here"
        hint="or click to choose · kept in data/_system/imports/ until you accept" />
      <ErrorBox error={err} />
      {done && <p className="small"><Status value="done" label={`${done.written} value(s) written`} />{" "}
        {done.rows_added != null && `${done.rows_added} new row(s) · `}
        {done.conflicts_kept?.length ? `${done.conflicts_kept.length} conflict(s) kept as they were · ` : ""}
        {done.backup && <>previous workbook kept as <code>{done.backup}</code> · </>}
        {done.status && <>benchmark check: <Status value={done.status} /> · </>}
        {done.recipe && <>recipe saved: <code>{done.recipe}</code></>}</p>}
      {up && !out && (
        <>
          <p className="small">{up.file}: {up.sheets.map((s: any) => `${s.name} (${s.headers.length} columns, header row ${s.header_row + 1})`).join(" · ")}</p>
          <div className="strip-row">
            {up.recipes.map((r: any) => <button key={r.id} disabled={busy} onClick={() => applyRecipe(r.id)}
              title={`saved by ${r.created_by} on ${r.created_at} — no AI call`}>Apply saved recipe: {r.name}</button>)}
            <button disabled={busy || !ai?.enabled} onClick={suggest}>{busy ? "Asking…" : "Suggest mapping (AI)"}</button>
            <span className="small muted">sent: sheet names, headers, 5 sample rows per sheet (values truncated) and the
              target schema — fictional data only with a personal key</span>
          </div>
          <AiOff status={ai} />
        </>
      )}
      {out && (
        <>
          <div className="strip-row">{fromAi ? <AiBadge /> : <Status value="info" label="saved recipe" />}
            <span className="small muted">{fromAi ? `${out.model} · checked against the target schema and the file's headers` : "re-checked against this file"}</span></div>
          {out.mapping.map((m: any, i: number) => (
            <div key={i} style={{ marginTop: 6 }}>
              <div className="small"><b>{m.sheet} → {m.table}</b> · key {Object.entries(m.keys).map(([k, r]: any) =>
                `${k} = ${r.column ? `column "${r.column}"` : r.const}`).join(", ")}
                {Object.keys(m.meta).length > 0 && <> · {Object.entries(m.meta).map(([k, r]: any) => `${k} = ${r.column ? `column "${r.column}"` : r.const}`).join(", ")}</>}
                {out.details?.[i]?.notes && <span className="muted"> · {out.details[i].notes}</span>}</div>
              <Table rows={m.columns} rowKey={(r) => r.field} cols={[
                { key: "column", label: "Column of the file" }, { key: "field", label: "Target field" },
                { key: "unit", label: "Unit conversion" }]} />
              {!!out.details?.[i]?.unmapped_columns?.length && <p className="small muted">Not mapped: {out.details[i].unmapped_columns
                .map((u: any) => `${u.column} (${u.reason})`).join(" · ")}</p>}
            </div>
          ))}
          {!!out.questions?.length && <ul className="strip-checks">{out.questions.map((q: string, k: number) => (
            <li key={k}><Status value="warning" label="question" /> {q}</li>))}</ul>}
          <p className="small">Preview (values read and converted by the tool): {pv.counts.new_row} new row value(s),
            {" "}{pv.counts.fill} empty cell(s) filled, {pv.counts.same} unchanged, {pv.counts.conflict} conflict(s)
            {pv.counts.currency_mismatch ? `, ${pv.counts.currency_mismatch} in another currency (not written)` : ""}.
            {conflicts.length > 0 && <> <button className="secondary" onClick={() => setTick(new Set(tick.size ? [] : conflicts.map((c: any) => c.id)))}>
              {tick.size ? "Untick all conflicts" : "Tick all conflicts"}</button></>}</p>
          <Table max={300} rows={pv.cells} rowKey={(r) => r.id} cols={[
            { key: "key", label: target === "benchmarks" ? "Table / key" : "Candidate",
              render: (r) => target === "benchmarks" ? <>{r.table} <b>{r.key}</b></> : <b>{r.name}</b> },
            { key: "field", label: "Field" },
            { key: "source_value", label: "In the file", render: (r) => <span className="muted">{r.source_value}</span> },
            { key: "value", label: "Written", align: "right", render: (r) => <b>{cell(r.value)}</b> },
            { key: "current", label: "Today", align: "right", render: (r) => cell(r.current) },
            { key: "currency", label: "Cur." },
            { key: "status", label: "Status", render: (r) => r.status === "conflict"
              ? <label className="small row"><input type="checkbox" checked={tick.has(r.id)} onChange={(e) => {
                const n = new Set(tick); if (e.target.checked) n.add(r.id); else n.delete(r.id); setTick(n);
              }} /> overwrite</label>
              : <Status value={STATUS_LABEL[r.status]?.[0]} label={STATUS_LABEL[r.status]?.[1] ?? r.status} /> },
            { key: "row", label: "Row", render: (r) => <span className="small muted">{r.sheet}!{r.row}</span> },
          ]} />
          {!!pv.unresolved.length && <p className="small"><Status value="warning" label={`${pv.unresolved.length} row(s) not matched`} />
            {" "}{pv.unresolved.slice(0, 15).map((u: any) => `"${u.key}" (row ${u.row})`).join(", ")} — not imported (add the key or an alias, then re-import).</p>}
          {!!pv.findings.length && <ul className="strip-checks">{pv.findings.slice(0, 15).map((f: any, k: number) => (
            <li key={k}><Status value={f.severity} /> {f.sheet}!{f.row} {f.message}</li>))}</ul>}
          <div className="strip-row">
            <Author value={author} onChange={setAuthor} />
            {target === "benchmarks" && <select value={confidence} onChange={(e) => setConfidence(e.target.value)} title="confidence of the new rows">
              {["high", "medium", "low"].map((c) => <option key={c}>{c}</option>)}</select>}
            <input style={{ width: 200 }} value={recipe} onChange={(e) => setRecipe(e.target.value)}
              placeholder="Save as recipe (optional)" aria-label="Recipe name" />
            <button disabled={busy || !author.trim() || toWrite === 0} title={author.trim() ? "" : "Type your name first"}
              onClick={accept}>Accept — write {toWrite} value(s)</button>
            <span className="small muted">{target === "benchmarks" ? "The workbook is backed up first; " : ""}source =
              "{out.file} (AI-assisted import, accepted by you, today)".</span>
          </div>
        </>
      )}
    </div>
  );
}
