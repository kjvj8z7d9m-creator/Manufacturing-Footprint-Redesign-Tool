import { useRef, useState } from "react";
import { api } from "../api";
import { useApi } from "../hooks";
import { Badge, ErrorBox, Panel, Status, Table, PageHead } from "../components/ui";

function Editor({ c, statuses, onSaved, onClose }: { c: any; statuses: string[]; onSaved: () => void; onClose: () => void }) {
  const [status, setStatus] = useState(c.status);
  const [value, setValue] = useState(c.value == null ? "" : String(c.value));
  const [share, setShare] = useState(c.min_share ?? c.max_share ?? "");
  const [err, setErr] = useState<string | null>(null);
  const hasValue = ["max_capex", "max_closures", "max_line_utilisation", "enable_greenfield", "enable_copacking",
    "enable_line_conversion"].includes(c.type);
  const shareField = c.min_share != null ? "min_share" : c.max_share != null ? "max_share" : null;
  const parse = (v: string) => (v === "" ? null : v === "true" ? true : v === "false" ? false : Number.isNaN(+v) ? v : +v);
  const save = () => {
    const body: any = { status };
    if (hasValue) body.value = parse(value);
    if (shareField) body[shareField] = Number(share);
    api.put(`/constraints/${c.id}`, body).then(onSaved).catch((e) => setErr(e.message));
  };
  return (
    <section className="panel strip">
      <div className="strip-row">
        <div className="strip-title"><b>{c.id}</b> · {c.description}
          <div className="small muted">{c.type} · scope {JSON.stringify(c.scope ?? {})}{c.last_change ? ` · last change: ${c.last_change}` : ""}</div>
        </div>
        <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status">{statuses.map((s) => <option key={s}>{s}</option>)}</select>
        {hasValue && <input className="narrow" value={value} onChange={(e) => setValue(e.target.value)} aria-label="Value" placeholder="value" />}
        {shareField && <input className="narrow" type="number" step="0.05" min="0" max="1" value={share} onChange={(e) => setShare(e.target.value)} aria-label={shareField} />}
        <button onClick={save}>Save</button>
        <button className="secondary" onClick={onClose}>×</button>
      </div>
      <ErrorBox error={err} />
      {c.checks?.length > 0 && (
        <ul className="strip-checks">{c.checks.map((k: any, i: number) => (
          <li key={i}><Status value={k.severity} /> {k.key ? <code>{k.key}</code> : null} {k.message}</li>))}</ul>
      )}
    </section>
  );
}

function Summary({ rows }: { rows: any[] }) {
  const n = (f: (r: any) => boolean) => rows.filter(f).length;
  const checks = rows.reduce((t, r) => t + (r.checks?.length ?? 0), 0);
  return (
    <section className="panel strip">
      <div className="strip-row">
        <div className="strip-title"><b>Validation</b> <span className="small muted">— click a rule in the register to validate or edit it</span></div>
        <Status value="validated" label={`${n((r) => r.status === "validated")} validated`} />
        <Status value="proposed" label={`${n((r) => r.status === "proposed")} proposed`} />
        <Status value="blocking" label={`${n((r) => r.supported === false)} not supported`} />
        <Status value={checks ? "warning" : "ok"} label={`${checks} check(s)`} />
      </div>
    </section>
  );
}

/** A draft for the form: from the AI assistant ("Edit in the form") or empty. */
type Draft = { type?: string; description?: string; scope?: any; distill_in?: any; bottle_in?: any;
  min_share?: number; max_share?: number; value?: any };

const js = (v: any) => (v == null ? "" : JSON.stringify(v));

function Proposer({ meta, onSaved, initial }: { meta: any; onSaved: () => void; initial?: Draft | null }) {
  const [type, setType] = useState(initial?.type ?? "forbid_product_site");
  const [description, setDescription] = useState(initial?.description ?? "");
  const [scope, setScope] = useState(initial ? js(initial.scope) : '{"product_id": "PRD_0001", "site_id": "BTL_001"}');
  const [distillIn, setDistillIn] = useState(js(initial?.distill_in));
  const [bottleIn, setBottleIn] = useState(js(initial?.bottle_in));
  const [share, setShare] = useState(String(initial?.min_share ?? initial?.max_share ?? ""));
  const [value, setValue] = useState(initial?.value == null ? "" : String(initial.value));
  const [err, setErr] = useState<string | null>(null);
  const submit = () => {
    const parse = (txt: string, what: string) => {
      if (!txt.trim()) return undefined;
      try { return JSON.parse(txt); } catch { throw new Error(`${what} must be JSON, e.g. {"country": "FR"}`); }
    };
    let body: any;
    try {
      body = { type, description, scope: parse(scope, "Scope") };
      if (type === "origin_rule") { body.distill_in = parse(distillIn, "Distill in"); body.bottle_in = parse(bottleIn, "Bottle in"); }
    } catch (e: any) { setErr(e.message); return; }
    if (share !== "") body[type.startsWith("max_") ? "max_share" : "min_share"] = Number(share);
    if (value !== "") body.value = value === "true" ? true : value === "false" ? false : Number(value);
    api.post("/constraints", body).then(() => { setErr(null); onSaved(); }).catch((e) => setErr(e.message));
  };
  return (
    <Panel title="Propose a constraint">
      <p className="small muted">Starts as <b>proposed</b> (not applied). Scope keys — products: {meta.product_keys.join(", ")}; sites: {meta.site_keys.join(", ")}.</p>
      <ErrorBox error={err} />
      <div className="form-grid">
        <label>Type</label>
        <select value={type} onChange={(e) => setType(e.target.value)}>{meta.types.map((t: string) => <option key={t}>{t}</option>)}</select>
        <label>Description</label><input value={description} onChange={(e) => setDescription(e.target.value)} />
        <label>Scope (JSON)</label><input value={scope} onChange={(e) => setScope(e.target.value)} />
        {type === "origin_rule" && <>
          <label>Distill in (JSON)</label><input value={distillIn} onChange={(e) => setDistillIn(e.target.value)} placeholder='{"zone": "Scotland"}' />
          <label>Bottle in (JSON)</label><input value={bottleIn} onChange={(e) => setBottleIn(e.target.value)} placeholder='{"country": "MX"}' />
        </>}
        <label>Share (0–1)</label><input value={share} onChange={(e) => setShare(e.target.value)} placeholder="min / max production, min site volume" />
        <label>Value</label><input value={value} onChange={(e) => setValue(e.target.value)} placeholder="limits, utilisation, options" />
        <span /><div><button onClick={submit}>Propose</button></div>
      </div>
    </Panel>
  );
}

/** Optional AI assistant: a rule in plain words → a structured proposal, checked by the server. Saves nothing by itself. */
function Assistant({ onSaved, onEdit }: { onSaved: () => void; onEdit: (d: Draft) => void }) {
  const { data: status } = useApi<any>("/assistant/status");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [out, setOut] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  if (!status) return null;
  if (!status.enabled) {
    return (
      <section className="panel strip">
        <div className="small muted">{status.message?.startsWith("AI assistant off") ? status.message
          : `AI assistant not configured: ${status.message}`}</div>
      </section>
    );
  }
  const translate = () => {
    setBusy(true); setErr(null); setOut(null); setSaved(null);
    api.post("/assistant/propose-constraint", { text }).then(setOut).catch((e) => setErr(e.message)).finally(() => setBusy(false));
  };
  const add = () => {
    api.post("/constraints", { ...out.proposal, rationale: `AI assistant (${status.model}) from: "${text.slice(0, 200)}"`, author: "AI assistant" })
      .then((c: any) => { setSaved(`${c.id} added as proposed — validate it in the register to apply it.`); setOut(null); onSaved(); })
      .catch((e) => setErr(e.message));
  };
  const p = out?.proposal;
  const pv = out?.preview;
  return (
    <Panel title="Describe a rule (AI assistant)">
      <p className="small muted">Write the rule in plain words; the assistant proposes a structured constraint you can check, edit and add as <b>proposed</b>. Sent to {status.provider} ({status.model}): the rule and the lists of site / product ids and names — no cost or volume.</p>
      <textarea rows={2} style={{ width: "100%", maxWidth: 760 }} value={text} onChange={(e) => setText(e.target.value)}
        placeholder="e.g. The French sites must keep at least half of their current volume" />
      <div className="row"><button onClick={translate} disabled={busy || !text.trim()}>{busy ? "Translating…" : "Translate"}</button></div>
      <ErrorBox error={err} />
      {saved && <p className="small">{saved}</p>}
      {p && (
        <section className="panel strip">
          <div className="strip-row">
            <div className="strip-title"><b>{out.interpretation || p.description}</b>
              <div className="small muted">{p.type}{p.scope ? ` · scope ${JSON.stringify(p.scope)}` : ""}
                {p.distill_in ? ` · distill in ${JSON.stringify(p.distill_in)}` : ""}{p.bottle_in ? ` · bottle in ${JSON.stringify(p.bottle_in)}` : ""}
                {p.min_share != null ? ` · min share ${p.min_share}` : ""}{p.max_share != null ? ` · max share ${p.max_share}` : ""}
                {p.value != null ? ` · value ${String(p.value)}` : ""}</div>
            </div>
            {out.supported ? <Status value="ok" label="supported" /> : <Status value="blocking" label="not supported" />}
            {out.confidence != null && <Status value={out.confidence >= 0.7 ? "ok" : "warning"} label={`confidence ${Math.round(out.confidence * 100)} %`} />}
            <button onClick={add}>Add as proposed</button>
            <button className="secondary" onClick={() => onEdit(p)}>Edit in the form</button>
          </div>
          {!out.supported && out.reason && <p className="small muted">{out.reason} — it would be kept as a custom rule, never applied.</p>}
          {pv && !pv.error && <p className="small muted">Preview on the current data: {pv.products_in_scope ?? "–"} product(s), {pv.sites_in_scope ?? "–"} site(s), {pv.pairs_forbidden ?? 0} pair(s) forbidden{pv.note ? ` · ${pv.note}` : ""}</p>}
          {!out.data_checked && <p className="small muted">Ids not checked: the consolidated data is not available yet.</p>}
          {(out.questions?.length > 0 || pv?.checks?.length > 0) && (
            <ul className="strip-checks">
              {out.questions.map((q: string, i: number) => <li key={`q${i}`}><Status value="warning" label="question" /> {q}</li>)}
              {(pv?.checks ?? []).map((k: any, i: number) => <li key={`c${i}`}><Status value={k.severity} /> {k.key ? <code>{k.key}</code> : null} {k.message}</li>)}
            </ul>
          )}
        </section>
      )}
    </Panel>
  );
}

/** Client workshop: download the plain-words template, import the filled one as custom (not supported) rules. */
function WorkshopTemplate({ onImported }: { onImported: () => void }) {
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const upload = async (f: File | undefined) => {
    if (!f) return;
    setErr(null); setMsg(null);
    const fd = new FormData();
    fd.append("file", f);
    const r = await fetch("/api/constraints/import", { method: "POST", body: fd });
    const body = await r.json().catch(() => ({}));
    if (!r.ok) { setErr(body?.detail ?? `${r.status}`); return; }
    setMsg(`${body.added.length} rule(s) imported as custom / proposed: ${body.added.map((a: any) => a.id).join(", ")}. ${body.note}`);
    onImported();
  };
  return (
    <Panel title="Client workshop template">
      <p className="small muted">Rules written in plain words by the client are imported as <b>not supported</b> (never applied) until you write the supported equivalent.</p>
      <ErrorBox error={err} />
      {msg && <p className="small">{msg}</p>}
      <div className="row">
        <a className="button secondary" href="/api/constraints/template">Download the template</a>
        <label className="small">Import a filled template:{" "}
          <input type="file" accept=".xlsx" onChange={(e) => upload(e.target.files?.[0])} /></label>
      </div>
    </Panel>
  );
}

export default function Constraints() {
  const { data, error, reload } = useApi<any>("/constraints");
  const [sel, setSel] = useState<string | null>(null);
  const current = data?.constraints.find((c: any) => c.id === sel);
  const [draft, setDraft] = useState<{ n: number; d: Draft } | null>(null);
  const formRef = useRef<HTMLDivElement>(null);
  const edit = (d: Draft) => {
    setDraft((x) => ({ n: (x?.n ?? 0) + 1, d }));
    setTimeout(() => formRef.current?.scrollIntoView({ behavior: "smooth", block: "start" }), 50);
  };
  return (
    <>
      <PageHead overline="Business rules" title="Constraint register">Only validated rules are applied, at the next optimisation run.</PageHead>
      <ErrorBox error={error} />
      {current
        ? <Editor key={current.id + current.status + String(current.value)} c={current} statuses={data.statuses} onSaved={reload} onClose={() => setSel(null)} />
        : data && <Summary rows={data.constraints} />}
      <Panel title="Register">
        <Table rows={data?.constraints ?? []} onRowClick={(r) => setSel(r.id)} rowKey={(r) => r.id} cols={[
          { key: "id" },
          { key: "type", render: (r) => r.supported === false
            ? <><Badge kind="critical">not supported</Badge>{r.mandatory ? <div className="small">mandatory</div> : null}</>
            : r.type },
          { key: "description", label: "Description" },
          { key: "status", render: (r) => <Status value={r.status} /> },
          { key: "value", render: (r) => r.value ?? r.min_share ?? r.max_share ?? "" },
          { key: "products_in_scope", label: "Products", align: "right" }, { key: "sites_in_scope", label: "Sites", align: "right" },
          { key: "pairs_forbidden", label: "Pairs forbidden", align: "right" },
          { key: "checks", label: "Checks", render: (r) => r.checks?.length ? `${r.checks.length}` : "" },
          { key: "note", label: "Note" },
        ]} />
      </Panel>
      <Assistant onSaved={reload} onEdit={edit} />
      <div ref={formRef}>{data && <Proposer key={draft?.n ?? 0} meta={data} onSaved={reload} initial={draft?.d} />}</div>
      <WorkshopTemplate onImported={reload} />
    </>
  );
}
