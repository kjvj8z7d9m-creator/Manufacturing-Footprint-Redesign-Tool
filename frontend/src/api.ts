// Thin client for the FastAPI backend (/api). Every call returns parsed JSON or throws with the API's message.
export type Row = Record<string, any>;

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(`/api${path}`, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body?.detail ? String(body.detail) : `${r.status} ${r.statusText}`);
  return body as T;
}

export const api = {
  get: <T = any>(path: string) => call<T>(path),
  put: <T = any>(path: string, data: unknown) => call<T>(path, { method: "PUT", body: JSON.stringify(data) }),
  post: <T = any>(path: string, data: unknown) => call<T>(path, { method: "POST", body: JSON.stringify(data) }),
  patch: <T = any>(path: string, data: unknown) => call<T>(path, { method: "PATCH", body: JSON.stringify(data) }),
};

export const fmt = {
  meur: (v: number | null | undefined, d = 1) =>
    v == null ? "–" : `${(v / 1e6).toLocaleString("en-GB", { minimumFractionDigits: d, maximumFractionDigits: d })} M€`,
  mbtl: (v: number | null | undefined, d = 1) =>
    v == null ? "–" : `${(v / 1e6).toLocaleString("en-GB", { minimumFractionDigits: d, maximumFractionDigits: d })} M btl`,
  pct: (v: number | null | undefined, d = 1) => (v == null ? "–" : `${(v * 100).toFixed(d)} %`),
  num: (v: number | null | undefined, d = 0) =>
    v == null ? "–" : v.toLocaleString("en-GB", { minimumFractionDigits: d, maximumFractionDigits: d }),
  eur: (v: number | null | undefined, d = 3) => (v == null ? "–" : `${v.toFixed(d)} €`),
};

export function cell(v: any): string {
  if (v == null) return "";
  if (typeof v === "number") return Math.abs(v) >= 1000 ? fmt.num(v) : String(+v.toFixed(4));
  if (typeof v === "boolean") return v ? "yes" : "no";
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}

/** 412 s → "6 min 52 s". */
export function fmtDuration(sec: number | null | undefined): string {
  if (sec == null || Number.isNaN(+sec)) return "–";
  const s = Math.round(+sec);
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, "0")} s`;
}

/** Sends rows to the server, which returns them as a formatted .xlsx download. */
export async function downloadXlsx(filename: string, sheets: { name: string; rows: any[] }[]) {
  const r = await fetch("/api/export/xlsx", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ filename, sheets }) });
  if (!r.ok) throw new Error(`export failed (${r.status})`);
  const url = URL.createObjectURL(await r.blob());
  const a = Object.assign(document.createElement("a"), { href: url, download: `${filename.replace(/[^\w.-]+/g, "_")}.xlsx` });
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}
