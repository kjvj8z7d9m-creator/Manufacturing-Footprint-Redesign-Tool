import { ReactNode, useMemo, useState } from "react";
import { cell } from "../api";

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

export function Panel({ title, children, actions }: { title: ReactNode; children: ReactNode; actions?: ReactNode }) {
  return (
    <section className="panel">
      <header className="panel-head">
        <h2>{title}</h2>
        {actions}
      </header>
      {children}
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
  return (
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
  );
}
