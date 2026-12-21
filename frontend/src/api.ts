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
