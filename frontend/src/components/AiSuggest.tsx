// AI suggestions for ingestion (rule A22, proposed): every output is labelled "AI suggestion — to validate",
// shown apart from deterministic values, and written only when the consultant clicks Accept (name required).
import { useState } from "react";
import { api, fmt } from "../api";
import { useApi } from "../hooks";
import { Badge, ErrorBox, Status, Table } from "./ui";

export function AiBadge() {
  return <Badge kind="ai">AI suggestion — to validate</Badge>;
}

export function useAiStatus() {
  return useApi<any>("/assistant/status").data;
}

/** One muted line when the assistant is off or not configured; nothing when it is on. */
export function AiOff({ status }: { status: any }) {
  if (!status || status.enabled) return null;
  return <p className="small muted">{status.message?.startsWith("AI assistant off") ? status.message
    : `AI assistant not configured: ${status.message}`}</p>;
}

const AUTHOR_KEY = "footprint.author";

export function Author({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  return <input className="narrow" style={{ width: 150 }} value={value} placeholder="Your name" aria-label="Your name"
    onChange={(e) => { onChange(e.target.value); localStorage.setItem(AUTHOR_KEY, e.target.value); }} />;
}

export function useAuthor(): [string, (v: string) => void] {
  return useState<string>(() => localStorage.getItem(AUTHOR_KEY) ?? "");
}

const conf = (c: number | null | undefined) =>
  c == null ? null : <Status value={c >= 0.7 ? "ok" : "warning"} label={`confidence ${Math.round(c * 100)} %`} />;

// --------------------------------------------------------------------------- labels
/** Suggests a target for each selected unrecognised label; each match is accepted one by one. */
export function LabelSuggestions({ itemIds, onAccepted }: { itemIds: string[]; onAccepted?: () => void }) {
  const [busy, setBusy] = useState(false);
  const [out, setOut] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [author, setAuthor] = useAuthor();
  const [done, setDone] = useState<Record<string, string>>({});
  const suggest = () => {
    setBusy(true); setErr(null); setOut(null); setDone({});
    api.post("/assistant/suggest-labels", { item_ids: itemIds }).then(setOut).catch((e) => setErr(e.message))
      .finally(() => setBusy(false));
  };
  const accept = (s: any) =>
    api.post("/assistant/accept-label", { item_id: s.item_id, target: s.target, author, reason: s.reason })
      .then((r) => { setDone((d) => ({ ...d, [s.item_id]: r.note })); onAccepted?.(); })
      .catch((e) => setErr(e.message));
  return (
    <div className="ai-card">
      <div className="strip-row">
        <div className="strip-title"><b>Suggest matches</b> <span className="small muted">— {itemIds.length} label(s);
          sent: the labels and the candidate site ids / vocabulary values / country codes (no cost or volume)</span></div>
        <button onClick={suggest} disabled={busy || !itemIds.length}>{busy ? "Asking…" : "Suggest matches"}</button>
      </div>
      <ErrorBox error={err} />
      {out && (
        <>
          <div className="strip-row"><AiBadge /><span className="small muted">{out.model} · {out.note}</span>
            <Author value={author} onChange={setAuthor} /></div>
          <Table rows={out.suggestions} rowKey={(r) => r.item_id} cols={[
            { key: "label", label: "Label", render: (r) => <code>{r.label}</code> },
            { key: "kind", label: "Kind", render: (r) => `${r.kind}${r.detail ? ` (${r.detail})` : ""}` },
            { key: "target", label: "Suggested target", render: (r) => r.target
              ? <><b>{r.target}</b> <span className="small muted">{r.target_label}</span></>
              : <span className="muted">{r.rejected || "no match"}</span> },
            { key: "confidence", label: "Confidence", render: (r) => conf(r.confidence) },
            { key: "reason", label: "Reason", render: (r) => <span className="small">{r.reason}</span> },
            { key: "accept", label: "", render: (r) => done[r.item_id]
              ? <span className="small">{done[r.item_id]}</span>
              : r.target ? <button disabled={!author.trim()} title={author.trim() ? "" : "Type your name first"}
                onClick={() => accept(r)}>Accept</button> : null },
          ]} />
          {!!out.unsupported?.length && <ul className="strip-checks">{out.unsupported.map((u: any) => (
            <li key={u.item_id}><Status value="info" label="not supported" /> {u.label ? <code>{u.label}</code> : u.item_id} {u.reason}</li>))}</ul>}
        </>
      )}
    </div>
  );
}

// --------------------------------------------------------------------------- estimates
/** Gap-bridging hypothesis for a missing value: method + peers by the assistant, value computed by the tool. */
export function EstimateSuggestion({ item, onAccepted }: { item: any; onAccepted?: () => void }) {
  const [busy, setBusy] = useState(false);
  const [out, setOut] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [author, setAuthor] = useAuthor();
  const [saved, setSaved] = useState<string | null>(null);
  const suggest = () => {
    setBusy(true); setErr(null); setOut(null); setSaved(null);
    api.post("/assistant/suggest-estimate", { item_id: item.item_id }).then(setOut).catch((e) => setErr(e.message))
      .finally(() => setBusy(false));
  };
  const accept = () =>
    api.post("/assistant/accept-estimate", { item_id: item.item_id, method: out.method, peers: out.peers.map((p: any) => p.key),
      driver: out.driver, rationale: out.rationale, question: out.question_to_client, author })
      .then((r) => { setSaved(r.note); setOut(null); onAccepted?.(); }).catch((e) => setErr(e.message));
  return (
    <div className="ai-card">
      <div className="strip-row">
        <div className="strip-title"><b>Suggest an estimate</b> <span className="small muted">— sent: the row and comparable
          rows with their {item.field} values (fictional data only with a personal key)</span></div>
        <button onClick={suggest} disabled={busy}>{busy ? "Asking…" : "Suggest an estimate"}</button>
      </div>
      <ErrorBox error={err} />
      {saved && <p className="small">{saved}</p>}
      {out && (
        <>
          <div className="strip-row"><AiBadge />{conf(out.confidence)}
            <span className="small muted">method chosen by {out.model}: <b>{out.method}</b> — {out.method_description}</span></div>
          <p className="small"><span className="muted">Hypothesis:</span> {out.rationale}</p>
          <div className="strip-row">
            <div className="strip-title">
              <span className="small muted">Value computed by the tool (deterministic)</span>
              <div><b>{item.table}.{item.field} = {fmt.num(out.value, out.value < 100 ? 4 : 0)}</b></div>
              <div className="small muted">{out.formula}</div>
            </div>
          </div>
          {!!out.peers?.length && <Table rows={out.peers} rowKey={(r) => r.key} cols={[
            { key: "key", label: "Peer" }, { key: "value", label: item.field, align: "right" },
            ...(out.driver ? [{ key: "driver", label: out.driver, align: "right" as const }] : []),
          ]} />}
          {out.question_to_client && <p className="small"><Status value="warning" label="ask the client" /> {out.question_to_client}</p>}
          {out.assistant_value_ignored && <p className="small muted">The assistant also gave a number: ignored.</p>}
          <div className="strip-row">
            <Author value={author} onChange={setAuthor} />
            <button disabled={!author.trim()} onClick={accept}>Accept as estimate</button>
            <span className="small muted">Recorded in config/manual_corrections.csv as "AI-assisted estimate", listed in the
              validation log as an estimate to confirm with the client.</span>
          </div>
        </>
      )}
    </div>
  );
}

// --------------------------------------------------------------------------- mapping
/** Mapping entries for a raw file not described in config/mapping.yaml. */
export function MappingSuggestion({ file, onAccepted, onClose }: { file: string; onAccepted?: () => void; onClose: () => void }) {
  const [busy, setBusy] = useState(false);
  const [out, setOut] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [author, setAuthor] = useAuthor();
  const [saved, setSaved] = useState<string | null>(null);
  const [ok, setOk] = useState<Set<string>>(new Set());
  const suggest = () => {
    setBusy(true); setErr(null); setOut(null); setSaved(null); setOk(new Set());
    api.post("/assistant/suggest-mapping", { file }).then(setOut).catch((e) => setErr(e.message)).finally(() => setBusy(false));
  };
  const accept = () =>
    api.post("/assistant/accept-mapping", { file, sources: out.sources.map((s: any) => s.entry), author, confirmed: [...ok] })
      .then((r) => { setSaved(`${r.added.join(", ")}: ${r.note}`); setOut(null); onAccepted?.(); })
      .catch((e) => setErr(e.message));
  return (
    <div className="ai-card">
      <div className="strip-row">
        <div className="strip-title"><b>Suggest mapping — {file}</b> <span className="small muted">— sent: sheet names, headers
          and 5 sample rows per sheet, values truncated (fictional data only with a personal key)</span></div>
        <button onClick={suggest} disabled={busy}>{busy ? "Asking…" : "Suggest mapping"}</button>
        <button className="secondary" onClick={onClose}>×</button>
      </div>
      <ErrorBox error={err} />
      {saved && <p className="small">{saved} <Status value="warning" label="run the data pipeline" /></p>}
      {out && (
        <>
          <div className="strip-row"><AiBadge /><span className="small muted">{out.model} · checked against the data contract
            and the file's headers</span></div>
          {out.sources.map((s: any) => (
            <div key={s.entry.id} style={{ marginTop: 8 }}>
              <div className="strip-row"><b>{s.entry.sheet ?? "csv"} → {s.entry.table}</b> <code>{s.entry.id}</code>{conf(s.confidence)}
                {s.notes && <span className="small muted">{s.notes}</span>}</div>
              <Table rows={Object.entries(s.entry.columns).map(([f, r]: any) => ({ field: f, rule: JSON.stringify(r) }))}
                rowKey={(r) => r.field} cols={[{ key: "field", label: "Target field" }, { key: "rule", label: "Rule" }]} />
              {!!s.unmapped_columns?.length && <p className="small muted">Not mapped: {s.unmapped_columns.map((u: any) =>
                `${u.column} (${u.reason})`).join(" · ")}</p>}
            </div>
          ))}
          {!out.sources.length && <p className="small muted">No sheet of this file maps to a table of the data contract.</p>}
          {!!out.skipped_sheets?.length && <p className="small muted">Skipped sheets: {out.skipped_sheets.map((x: any) =>
            `${x.sheet} (${x.reason})`).join(" · ")}</p>}
          {!!out.questions?.length && <ul className="strip-checks">{out.questions.map((q: string, i: number) => (
            <li key={i}><Status value="warning" label="question" /> {q}</li>))}</ul>}
          {!!out.hypotheses?.length && (
            <div className="ai-hyps">
              <b>Hypotheses — numbers that are not in the file: confirm each one</b>
              {out.hypotheses.map((h: any) => (
                <label key={h.key} className="small">
                  <input type="checkbox" checked={ok.has(h.key)} onChange={(e) => {
                    const n = new Set(ok); if (e.target.checked) n.add(h.key); else n.delete(h.key); setOk(n); }} />
                  {" "}<code>{h.table}.{h.field}</code> = <b>{String(h.value)}</b> ({h.kind}) — {h.why}
                </label>
              ))}
            </div>
          )}
          {out.yaml && <details><summary className="small">YAML that Accept appends to config/mapping.yaml</summary><pre>{out.yaml}</pre></details>}
          {!!out.sources.length && <div className="strip-row">
            <Author value={author} onChange={setAuthor} />
            <button disabled={!author.trim() || (out.hypotheses ?? []).some((h: any) => !ok.has(h.key))} onClick={accept}>Accept — append to mapping.yaml</button>
            <span className="small muted">Then run the data pipeline to read the file.</span>
          </div>}
        </>
      )}
    </div>
  );
}
