import { useState } from "react";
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

function Proposer({ meta, onSaved }: { meta: any; onSaved: () => void }) {
  const [type, setType] = useState("forbid_product_site");
  const [description, setDescription] = useState("");
  const [scope, setScope] = useState('{"product_id": "PRD_0001", "site_id": "BTL_001"}');
  const [share, setShare] = useState("");
  const [value, setValue] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const submit = () => {
    let sc: any;
    try { sc = scope.trim() ? JSON.parse(scope) : undefined; } catch { setErr("Scope must be JSON, e.g. {\"country\": \"FR\"}"); return; }
    const body: any = { type, description, scope: sc };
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
        <label>Share (0–1)</label><input value={share} onChange={(e) => setShare(e.target.value)} placeholder="min / max production, min site volume" />
        <label>Value</label><input value={value} onChange={(e) => setValue(e.target.value)} placeholder="limits, utilisation, options" />
        <span /><div><button onClick={submit}>Propose</button></div>
      </div>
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
      {data && <Proposer meta={data} onSaved={reload} />}
      <WorkshopTemplate onImported={reload} />
    </>
  );
}
