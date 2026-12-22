import { DragEvent, useRef, useState } from "react";
import { api, fmt } from "../api";
import { useApi } from "../hooks";
import { Badge, ErrorBox, PageHead, Panel, Status, Table } from "../components/ui";
import { AiOff, MappingSuggestion, useAiStatus } from "../components/AiSuggest";

async function upload(files: File[], overwrite: boolean) {
  const body = new FormData();
  files.forEach((f) => body.append("files", f, f.name));
  body.append("overwrite", overwrite ? "true" : "false");
  const r = await fetch("/api/project/files", { method: "POST", body });
  const js = await r.json().catch(() => ({}));
  return { status: r.status, body: js };
}

function Uploader({ limitMb, onDone }: { limitMb: number; onDone: () => void }) {
  const [over, setOver] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  const send = async (list: File[]) => {
    setErr(null); setMsg(null);
    const bad = list.filter((f) => !/\.(xlsx|csv)$/i.test(f.name) || f.size > limitMb * 1024 * 1024);
    if (bad.length) { setErr(`Refused: ${bad.map((f) => f.name).join(", ")} — .xlsx or .csv only, ${limitMb} MB max.`); return; }
    if (!list.length) return;
    setBusy(true);
    try {
      let r = await upload(list, false);
      if (r.status === 409 && confirm(`${r.body.detail}\n\nOverwrite the existing file(s)?`)) r = await upload(list, true);
      if (r.status === 201) { setMsg(`Saved: ${r.body.saved.join(", ")}. ${r.body.note}`); onDone(); }
      else if (r.status !== 409) setErr(r.body.detail ?? `Upload failed (${r.status})`);
      else setErr("Nothing uploaded: the existing files were kept.");
    } finally { setBusy(false); }
  };
  const drop = (e: DragEvent) => { e.preventDefault(); setOver(false); send([...e.dataTransfer.files]); };
  return (
    <>
      <div className={`dropzone${over ? " over" : ""}`} onDragOver={(e) => { e.preventDefault(); setOver(true); }}
        onDragLeave={() => setOver(false)} onDrop={drop} onClick={() => input.current?.click()} role="button" tabIndex={0}
        onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") input.current?.click(); }}>
        <b>{busy ? "Uploading…" : "Drop the client's files here"}</b>
        <span className="small muted">or click to choose · .xlsx / .csv · {limitMb} MB max per file · saved in data/01_client_files/</span>
        <input ref={input} type="file" multiple accept=".xlsx,.csv" hidden
          onChange={(e) => { send([...(e.target.files ?? [])]); e.target.value = ""; }} />
      </div>
      <ErrorBox error={err} />
      {msg && <p><Status value="done" label={msg} /></p>}
    </>
  );
}

function Deliveries() {
  const { data, error, reload } = useApi<any>("/project/deliveries");
  const [err, setErr] = useState<string | null>(null);
  const [job, setJob] = useState<string | null>(null);
  const toggle = (name: string, include: boolean) => {
    const ex = new Set<string>(data.excluded_deliveries);
    if (include) ex.delete(name); else ex.add(name);
    setErr(null);
    api.put("/project/deliveries", { excluded_deliveries: [...ex] }).then(reload).catch((e) => setErr(e.message));
  };
  const run = () => api.post("/jobs", { kind: "pipeline" })
    .then((j) => setJob(`Data pipeline started (job ${j.id}) — follow it on the Overview page.`))
    .catch((e) => setErr(e.message));
  return (
    <Panel title="Deliveries" actions={<button className="secondary" onClick={run}>Run data pipeline</button>}>
      <p className="small muted">
        Sources of <code>config/mapping.yaml</code> can carry a delivery tag (e.g. the client's round-2 answers). Leave a
        delivery out to see the data as it was before it. Saved in <code>config/project.yaml</code>; takes effect at the next
        data pipeline run. Untagged sources are always read.
      </p>
      <ErrorBox error={error ?? err} />
      {job && <p><Status value="running" label={job} /></p>}
      {data && !data.deliveries.length && <p className="muted">No delivery tag in the mapping.</p>}
      {data?.deliveries?.map((d: any) => (
        <div key={d.name} className="row" style={{ padding: "6px 0" }}>
          <label className="row"><input type="checkbox" checked={!d.excluded} onChange={(e) => toggle(d.name, e.target.checked)} />
            <b>{d.name}</b></label>
          {d.excluded ? <Status value="warning" label="excluded" /> : <Status value="ok" label="included" />}
          <span className="small muted">{d.sources.length} source{d.sources.length > 1 ? "s" : ""}: {d.sources.join(", ")}</span>
        </div>
      ))}
      {!!data?.unknown_excluded?.length && (
        <p className="small"><Status value="warning" label="not in the mapping" /> {data.unknown_excluded.join(", ")}</p>
      )}
    </Panel>
  );
}

export default function Project() {
  const tpl = useApi<any[]>("/project/templates");
  const files = useApi<any>("/project/files");
  const [err, setErr] = useState<string | null>(null);
  const blank = () => api.post("/project/templates/blank", {}).then(tpl.reload).catch((e) => setErr(e.message));
  const unused = (files.data?.files ?? []).filter((f: any) => !f.used_by_mapping).length;
  const ai = useAiStatus();
  const [mapFile, setMapFile] = useState<string | null>(null);

  return (
    <>
      <PageHead overline="Project set-up" title="Project & data">
        Send the data-collection template, collect the client's files, choose which deliveries feed the analysis. Every file
        is read through <code>config/mapping.yaml</code>: a new file needs a mapping entry before it is used.
      </PageHead>
      <Panel title="Data-collection templates" actions={<button className="secondary" onClick={blank}>Generate blank template</button>}>
        <p className="small muted">The blank template is generated from the data contract: one sheet per table, key and required
          columns highlighted, an example per column in the <code>_FIELDS</code> sheet.</p>
        <ErrorBox error={tpl.error ?? err} />
        <Table rows={tpl.data ?? []} rowKey={(r) => r.name} cols={[
          { key: "name", label: "File", render: (r) => <a href={`/api/project/templates/${encodeURIComponent(r.name)}`}>{r.name}</a> },
          { key: "kind", label: "Kind" },
          { key: "used_by_mapping", label: "Read by the mapping", render: (r) => r.used_by_mapping ? <Status value="yes" /> : "–" },
          { key: "size_kb", label: "Size", align: "right", render: (r) => `${fmt.num(r.size_kb, 0)} KB` },
          { key: "modified", label: "Modified" },
        ]} />
      </Panel>
      <Panel title={`Client files — ${files.data?.raw_dir ?? "data/raw"}`} actions={unused > 0 && <Status value="warning" label={`${unused} not used by the mapping`} />}>
        <Uploader limitMb={files.data?.max_upload_mb ?? 50} onDone={files.reload} />
        <ErrorBox error={files.error} />
        <Table rows={files.data?.files ?? []} rowKey={(r) => r.name} cols={[
          { key: "name", label: "File" },
          { key: "size_kb", label: "Size", align: "right", render: (r) => `${fmt.num(r.size_kb, 0)} KB` },
          { key: "modified", label: "Modified" },
          { key: "sources", label: "Feeds (mapping source → table)", render: (r) => r.used_by_mapping
            ? <div className="row">{r.sources.map((s: any) => (
              <Badge key={s.id} kind="neutral">{s.id} → {s.table}{s.delivery ? ` · ${s.delivery}` : ""}</Badge>))}</div>
            : <div className="row"><Status value="warning" label="not used by the mapping" />
              {ai?.enabled && <button className="secondary" onClick={() => setMapFile(r.name)}>Suggest mapping</button>}</div> },
          { key: "excluded", label: "Delivery", render: (r) => r.excluded ? <Status value="warning" label="excluded" /> : "" },
        ]} />
        {mapFile && <MappingSuggestion key={mapFile} file={mapFile} onClose={() => setMapFile(null)} onAccepted={files.reload} />}
        {unused > 0 && <AiOff status={ai} />}
        {!!files.data?.missing?.length && (
          <>
            <h3>Declared in the mapping but not found</h3>
            <Table rows={files.data.missing} cols={[
              { key: "file", label: "File" }, { key: "sources", label: "Sources", render: (r) => r.sources.join(", ") },
            ]} />
          </>
        )}
      </Panel>
      <Deliveries />
    </>
  );
}
