import { useEffect, useRef, useState } from "react";
import { api } from "../api";

type Ev = { id: string; ts: string; kind: string; title: string; detail: string; level: string; link: string; user: string; host: string };
const SEEN_KEY = "notif_seen_at";

const ICON: Record<string, string> = {
  files: "M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9zM14 3v6h6M12 18v-6M9 15h6",
  unmapped: "M12 9v4M12 17h.01M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z",
  job_pipeline: "M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3zm0 0v6c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6",
  job_optimise: "M4 20V10m6 10V4m6 16v-8m4 8H3",
  job_report: "M3 4h18v12H3zM8 20h8M12 16v4",
  job_center_of_gravity: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zm0-5a4 4 0 1 0 0-8 4 4 0 0 0 0 8z",
};
const BADGE: Record<string, string> = { success: "#2e8b57", error: "#c8102e", warning: "#e07b20", info: "#a32020" };

function ago(ts: string) {
  const s = (Date.now() - new Date(ts).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min`;
  if (s < 86400) return `${Math.floor(s / 3600)} h`;
  return `${Math.floor(s / 86400)} d`;
}

/** Bell with unread count; panel styled like a social feed: round icons, unread dot, All / Unread tabs. */
export default function NotificationBell() {
  const [events, setEvents] = useState<Ev[]>([]);
  const [open, setOpen] = useState(() => new URLSearchParams(location.search).get("notifications") === "open");
  const [tab, setTab] = useState<"all" | "unread">("all");
  const [seen, setSeen] = useState<string>(() => { try { return localStorage.getItem(SEEN_KEY) ?? ""; } catch { return ""; } });
  const [readIds, setReadIds] = useState<Set<string>>(new Set());
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const load = () => api.get<Ev[]>("/notifications").then(setEvents).catch(() => undefined);
    load();
    const t = setInterval(load, 10000);
    return () => clearInterval(t);
  }, []);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false); };
    addEventListener("mousedown", close);
    return () => removeEventListener("mousedown", close);
  }, [open]);

  const isUnread = (e: Ev) => e.ts > seen && !readIds.has(e.id);
  const unread = events.filter(isUnread).length;
  const markAll = () => {
    const now = new Date().toISOString().slice(0, 19);
    setSeen(now);
    try { localStorage.setItem(SEEN_KEY, now); } catch { /* private mode */ }
  };
  const shown = tab === "unread" ? events.filter(isUnread) : events;

  return (
    <div className="notif" ref={ref}>
      <button className={`notif-bell ${open ? "open" : ""}`} aria-label={`Notifications, ${unread} unread`} onClick={() => setOpen(!open)}>
        <svg viewBox="0 0 24 24" width="20" height="20" fill="currentColor" aria-hidden>
          <path d="M12 22a2.5 2.5 0 0 0 2.45-2h-4.9A2.5 2.5 0 0 0 12 22zm7-6V11a7 7 0 0 0-5.5-6.84V3.5a1.5 1.5 0 0 0-3 0v.66A7 7 0 0 0 5 11v5l-2 2v1h18v-1z" />
        </svg>
        {unread > 0 && <span className="notif-count">{unread > 9 ? "9+" : unread}</span>}
      </button>
      {open && (
        <div className="notif-panel" role="dialog" aria-label="Notifications">
          <div className="notif-head">
            <h3>Notifications</h3>
            {unread > 0 && <button className="notif-link" onClick={markAll}>Mark all as read</button>}
          </div>
          <div className="notif-tabs">
            <button className={tab === "all" ? "active" : ""} onClick={() => setTab("all")}>All</button>
            <button className={tab === "unread" ? "active" : ""} onClick={() => setTab("unread")}>Unread{unread ? ` (${unread})` : ""}</button>
          </div>
          <div className="notif-list">
            {shown.length === 0 && <p className="notif-empty">{tab === "unread" ? "You're all caught up." : "No activity yet."}</p>}
            {shown.map((e) => (
              <button key={e.id} className={`notif-item ${isUnread(e) ? "unread" : ""}`}
                onClick={() => { setReadIds(new Set([...readIds, e.id])); if (e.link) location.hash = e.link; setOpen(false); }}>
                <span className="notif-avatar">
                  <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" strokeWidth="1.8"
                    strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d={ICON[e.kind] ?? ICON.job_pipeline} /></svg>
                  <i style={{ background: BADGE[e.level] ?? BADGE.info }} />
                </span>
                <span className="notif-body">
                  <span className="notif-title">{e.title}</span>
                  {e.detail && <span className="notif-detail">{e.detail}</span>}
                  <span className="notif-time">{ago(e.ts)} · {e.user}</span>
                </span>
                {isUnread(e) && <span className="notif-dot" aria-label="unread" />}
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
