import { ReactNode, createContext, useContext, useMemo, useState } from "react";
import { cell, downloadXlsx } from "../api";

const PanelTitle = createContext<string>("export");
const plain = (n: ReactNode) => (typeof n === "string" || typeof n === "number" ? String(n) : "export");

/** "⤓ Excel" — downloads the given rows (the data behind a table or chart). */
export function ExportButton({ name, rows, sheets }: { name: string; rows?: any[]; sheets?: { name: string; rows: any[] }[] }) {
  const [busy, setBusy] = useState(false);
  const data = sheets ?? [{ name, rows: rows ?? [] }];
  if (!data.some((s) => s.rows.length)) return null;
  return (
    <button className="export-btn" disabled={busy} title="Download this data as Excel"
      onClick={() => { setBusy(true); downloadXlsx(name, data).catch((e) => alert(e.message)).finally(() => setBusy(false)); }}>
      ⤓ Excel
    </button>
  );
}

export function Badge({ kind, children }: { kind: string; children: ReactNode }) {
  return <span className={`badge badge-${kind}`}>{children}</span>;
}

/** Status shown with a word and a coloured dot, never colour alone. */
export function Status({ value, label }: { value: string | null | undefined; label?: string }) {
  const v = (value ?? "").toLowerCase();
  const map: Record<string, string> = {
    blocking: "critical", critical: "critical", closed: "critical", failed: "critical", rejected: "critical", no: "critical",
    "not validated": "critical",
    warning: "warning", to_validate: "warning", proposed: "warning", running: "warning", queued: "warning",
    ok: "good", yes: "good", validated: "good", open: "good", done: "good", optimal: "good", pass: "good",
    info: "neutral", for_information: "neutral", disabled: "neutral",
  };
  const kind = map[v] ?? "neutral";
  return (
    <Badge kind={kind}>
      <span className="dot" aria-hidden />
      {label ?? (value ?? "–").replace(/_/g, " ")}
    </Badge>
  );
}

export function PageHead({ overline, title, children, actions }: {
  overline: string; title: ReactNode; children?: ReactNode; actions?: ReactNode;
}) {
  return (
    <div className="page-head">
      <div className="lead">
        <div className="overline">{overline}</div>
        <h1>{title}</h1>
        {children && <p>{children}</p>}
      </div>
      {actions}
    </div>
  );
}

export function Insight({ children }: { children: ReactNode }) {
  return <div className="insight"><p>{children}</p></div>;
}

export function Kpi({ label, value, sub }: { label: string; value: ReactNode; sub?: ReactNode }) {
  return (
    <div className="kpi">
      <div className="kpi-label">{label}</div>
      <div className="kpi-value">{value}</div>
      {sub != null && <div className="kpi-sub">{sub}</div>}
    </div>
  );
}

/** Card with a title. `exportRows` adds an Excel download of the data behind a chart (tables have their own). */
export function Panel({ title, children, actions, exportRows }: {
  title: ReactNode; children: ReactNode; actions?: ReactNode; exportRows?: any[] | { name: string; rows: any[] }[];
}) {
  const name = plain(title);
  const sheets = exportRows && (exportRows.length && (exportRows[0] as any).rows !== undefined
    ? exportRows as { name: string; rows: any[] }[] : [{ name, rows: exportRows as any[] }]);
  return (
    <section className="panel">
      <header className="panel-head">
        <h2>{title}</h2>
        <span className="panel-actions">{actions}{sheets && <ExportButton name={name} sheets={sheets} />}</span>
      </header>
      <PanelTitle.Provider value={name}>{children}</PanelTitle.Provider>
    </section>
  );
}

export function ErrorBox({ error }: { error: string | null }) {
  return error ? <div className="error">⚠ {error}</div> : null;
}

export type Col = {
  key: string;
  label?: string;
  render?: (row: any) => ReactNode;
  align?: "right" | "left";
  sortValue?: (row: any) => any;
};

/** Sortable table; client-side sort, optional row click. */
export function Table({ rows, cols, onRowClick, max = 500, rowKey }: {
  rows: any[];
  cols: Col[];
  onRowClick?: (r: any) => void;
  max?: number;
  rowKey?: (r: any, i: number) => string;
}) {
  const [sort, setSort] = useState<{ key: string; dir: 1 | -1 } | null>(null);
  const title = useContext(PanelTitle);
  const sorted = useMemo(() => {
    if (!sort) return rows;
    const col = cols.find((c) => c.key === sort.key);
    const val = (r: any) => (col?.sortValue ? col.sortValue(r) : r[sort.key]);
    return [...rows].sort((a, b) => {
      const x = val(a), y = val(b);
      if (x == null) return 1;
      if (y == null) return -1;
      return (x > y ? 1 : x < y ? -1 : 0) * sort.dir;
    });
  }, [rows, cols, sort]);
  const exportRows = () => sorted.map((r) => Object.fromEntries(cols.filter((c) => c.key !== "sel").map((c) => {
    const v = c.sortValue ? c.sortValue(r) : r[c.key];
    return [c.label || c.key, v != null && typeof v === "object" ? JSON.stringify(v) : v];
  })));
  return (
    <div className="table-block">
    {rows.length > 0 && <div className="table-tools"><ExportButton name={title} rows={exportRows()} /></div>}
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            {cols.map((c) => (
              <th key={c.key} className={c.align === "right" ? "num" : ""}
                onClick={() => setSort((s) => ({ key: c.key, dir: s?.key === c.key && s.dir === 1 ? -1 : 1 }))}>
                {c.label ?? c.key}
                {sort?.key === c.key ? (sort.dir === 1 ? " ▲" : " ▼") : ""}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {sorted.slice(0, max).map((r, i) => (
            <tr key={rowKey ? rowKey(r, i) : i} onClick={onRowClick ? () => onRowClick(r) : undefined}
              className={onRowClick ? "clickable" : ""}>
              {cols.map((c) => (
                <td key={c.key} className={c.align === "right" ? "num" : ""}>
                  {c.render ? c.render(r) : cell(r[c.key])}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {rows.length > max && <div className="muted small">{rows.length - max} more rows not shown</div>}
    </div>
    </div>
  );
}
