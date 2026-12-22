import { useEffect, useState, type ComponentType } from "react";
import { useApi } from "./hooks";
import { api } from "./api";
import ErrorBoundary from "./components/ErrorBoundary";
import NotificationBell from "./components/NotificationBell";
import Overview from "./pages/Overview";
import Data from "./pages/Data";
import Quality from "./pages/Quality";
import Assumptions from "./pages/Assumptions";
import Constraints from "./pages/Constraints";
import Results from "./pages/Results";
import Baseline from "./pages/Baseline";
import Project from "./pages/Project";
import Library from "./pages/Library";
import RunSetup from "./pages/RunSetup";
import CenterOfGravity from "./pages/CenterOfGravity";
import GreenfieldFocus from "./pages/GreenfieldFocus";
import Guide from "./pages/Guide";

/** Navigation in the order of an engagement: sections in the sidebar, their pages as tabs on top. */
type Page = readonly [string, string, ComponentType];
type Section = { id: string; label: string; icon: string; pages: readonly Page[] };
const SECTIONS: readonly Section[] = [
  { id: "overview", label: "Overview", icon: "home", pages: [["overview", "Overview", Overview]] },
  { id: "data", label: "Project & Data", icon: "data", pages: [
    ["project", "Import", Project], ["quality", "Data quality", Quality], ["data", "Data", Data]] },
  { id: "cog", label: "Center of Gravity", icon: "target", pages: [["cog", "Center of Gravity", CenterOfGravity]] },
  { id: "baseline", label: "Baseline", icon: "layers", pages: [["baseline", "Baseline", Baseline]] },
  { id: "rules", label: "Constraints & assumptions", icon: "sliders", pages: [
    ["constraints", "Constraints", Constraints], ["assumptions", "Assumptions", Assumptions]] },
  { id: "optimise", label: "Optimisation", icon: "play", pages: [["run", "Run optimisation", RunSetup]] },
  { id: "results", label: "Scenarios & results", icon: "chart", pages: [
    ["results", "Scenarios & map", Results], ["library", "Scenario library", Library]] },
];
/** Optional modules, listed apart under "Options" (no step number). */
const OPTIONS: readonly Section[] = [
  { id: "greenfield", label: "Greenfield focus", icon: "pin", pages: [["greenfield", "Greenfield focus region", GreenfieldFocus]] },
];

/** Help, at the bottom of the menu. */
const HELP: readonly Section[] = [{ id: "guide", label: "Tutorial", icon: "help", pages: [["guide", "Tutorial", Guide]] }];

const PAGES: readonly Page[] = [...SECTIONS, ...OPTIONS, ...HELP].flatMap((s) => s.pages);

const ICONS: Record<string, string> = {
  home: "M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z",
  data: "M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3zm0 0v6c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6",
  target: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zm0-4a5 5 0 1 0 0-10 5 5 0 0 0 0 10zm0-4a1 1 0 1 0 0-2 1 1 0 0 0 0 2z",
  layers: "m12 3 9 5-9 5-9-5zm-9 9 9 5 9-5M3 16l9 5 9-5",
  sliders: "M4 6h10m4 0h2M4 12h4m4 0h8M4 18h12m4 0h0M16 4v4M10 10v4M18 16v4",
  play: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM10 8.5v7l6-3.5z",
  chart: "M4 20V10m6 10V4m6 16v-8m4 8H3",
  help: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM9.1 9a3 3 0 0 1 5.8 1c0 2-3 3-3 3M12 17h.01",
  pin: "M12 21s-6.5-6.1-6.5-11.2a6.5 6.5 0 0 1 13 0C18.5 14.9 12 21 12 21zm0-8.7a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5z",
};

function Icon({ name }: { name: string }) {
  return (
    <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.7"
      strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d={ICONS[name]} /></svg>
  );
}

type PageId = string;
const sectionOf = (p: string) => [...SECTIONS, ...OPTIONS, ...HELP].find((s) => s.pages.some((x) => x[0] === p)) ?? SECTIONS[0];

/** Official logo files dropped in config/brand/ (never redrawn): black on light theme, white on dark. */
function BrandLogo() {
  const [ok, setOk] = useState({ black: true, white: true });
  return (
    <>
      {ok.black && <img className="brand-logo light-only" src="/api/brand/logo?variant=black" alt="Logo"
        onError={() => setOk((o) => ({ ...o, black: false }))} />}
      {ok.white && <img className="brand-logo dark-only" src="/api/brand/logo?variant=white" alt="Logo"
        onError={() => setOk((o) => ({ ...o, white: false }))} />}
    </>
  );
}

/** Is the consolidated data in step with the raw files and ingestion config? Polls, offers "Update data". */
function DataFreshness() {
  const [st, setSt] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const load = () => api.get<any>("/data/freshness").then(setSt).catch(() => undefined);
    load();
    const t = setInterval(load, 15000);
    return () => clearInterval(t);
  }, []);
  if (!st) return null;
  const update = () => { setBusy(true); api.post("/data/refresh", {}).catch((e) => alert(e.message)).finally(() => setBusy(false)); };
  const names = (st.changed ?? []).map((c: any) => c.name).join(", ");
  return (
    <>
      {!st.up_to_date && (
        <span className="pill" style={{ color: "var(--warning)" }} title={`Changed since the last update (${st.consolidated_at ?? "never"}): ${names}`}>
          ● {st.changed?.length ?? 0} file(s) changed{st.auto_refresh ? (st.settled ? " · updating…" : ` · auto update in ${st.settles_in_s}s`) : ""}
          {!st.auto_refresh || st.settled ? <button className="link-btn" disabled={busy} onClick={update}>Update data</button> : null}
        </span>
      )}
      {st.unmapped?.length > 0 && (
        <a className="pill" style={{ color: "var(--critical)", textDecoration: "none" }} href="#project"
          title={`Not read by any mapping entry: ${st.unmapped.join(", ")}`}>⚠ {st.unmapped.length} file(s) not mapped</a>
      )}
    </>
  );
}

function ThemeToggle({ theme, setTheme }: { theme: string; setTheme: (t: string) => void }) {
  useEffect(() => {
    if (theme) document.documentElement.setAttribute("data-theme", theme);
    else document.documentElement.removeAttribute("data-theme");
    try { localStorage.setItem("theme", theme); } catch { /* private mode */ }
  }, [theme]);
  const dark = theme === "dark" || (!theme && matchMedia("(prefers-color-scheme: dark)").matches);
  return (
    <button className="secondary theme-toggle" style={{ padding: "7px 12px" }}
      onClick={() => setTheme(dark ? "light" : "dark")} title="Light / dark">
      {dark ? "☀ Light" : "☾ Dark"}
    </button>
  );
}

export default function App() {
  const fromHash = () => (location.hash.slice(1) as PageId) || "overview";
  const [page, setPage] = useState<PageId>(fromHash());
  const [theme, setTheme] = useState<string>(() => {
    try { return localStorage.getItem("theme") ?? ""; } catch { return ""; }
  });
  const ov = useApi<any>("/overview");
  useEffect(() => {
    const h = () => { setPage(fromHash()); scrollTo({ top: 0 }); };
    addEventListener("hashchange", h);
    return () => removeEventListener("hashchange", h);
  }, []);
  const Current = (PAGES.find((p) => p[0] === page) ?? PAGES[0])[2];
  const section = sectionOf(page);
  const ready = ov.data?.ready;
  // menu: a thin rail by default; it opens while hovered and can be pinned open (bottom-left button)
  const [pinned, setPinned] = useState<boolean>(() => {
    try { return localStorage.getItem("navPinned") === "1"; } catch { return false; }
  });
  useEffect(() => { try { localStorage.setItem("navPinned", pinned ? "1" : "0"); } catch { /* */ } }, [pinned]);
  const [peek, setPeek] = useState(false);
  const collapsed = !pinned && !peek;
  return (
    <div className={`shell ${pinned ? "" : "rail"} ${collapsed ? "collapsed" : ""}`}>
      <aside className="sidebar" aria-label="Main navigation" onMouseEnter={() => setPeek(true)} onMouseLeave={() => setPeek(false)}>
        <div className="side-brand">
          <BrandLogo />
          <div className="side-brand-text">
            <div className="brand-name">Footprint <em>redesign</em></div>
            <div className="brand-sub">Fictional data</div>
          </div>
        </div>
        <nav className="side-nav">
          {SECTIONS.map((s, i) => (
            <button key={s.id} className={s.id === section.id ? "active" : ""} title={s.label}
              onClick={() => (location.hash = s.pages[0][0])} aria-current={s.id === section.id ? "page" : undefined}>
              <Icon name={s.icon} />
              <span className="side-label">{s.label}</span>
              {i > 0 && <span className="side-step">{i}</span>}
            </button>
          ))}
          <div className="side-sep" role="separator"><span className="side-label">Options</span></div>
          {OPTIONS.map((s) => (
            <button key={s.id} className={s.id === section.id ? "active" : ""} title={s.label}
              onClick={() => (location.hash = s.pages[0][0])} aria-current={s.id === section.id ? "page" : undefined}>
              <Icon name={s.icon} />
              <span className="side-label">{s.label}</span>
            </button>
          ))}
        </nav>
        <nav className="side-nav side-help">
          {HELP.map((s) => (
            <button key={s.id} className={s.id === section.id ? "active" : ""} title={s.label}
              onClick={() => (location.hash = s.pages[0][0])} aria-current={s.id === section.id ? "page" : undefined}>
              <Icon name={s.icon} />
              <span className="side-label">{s.label}</span>
            </button>
          ))}
        </nav>
        <div className="side-foot">
          {ov.data?.data_dir && <span className="side-data" title={ov.data.data_dir}>
            <span className="side-label">📁 {String(ov.data.data_dir).split(/[\\/]/).filter(Boolean).slice(-1)[0]}</span></span>}
          {ov.data && (
            <span className={`ready-dot ${ready ? "ok" : "ko"}`} title={ready ? "Ready to optimise" : "Not ready"}>
              <span className="side-label">{ready ? "Ready to optimise" : "Not ready"}</span>
            </span>
          )}
          <button className={`collapse ${pinned ? "on" : ""}`} onClick={() => { setPinned(!pinned); setPeek(false); }}
            title={pinned ? "Unpin: the menu folds back into a thin rail" : "Pin the menu open"}
            aria-pressed={pinned}>
            {pinned ? "«" : <>📌<span className="side-label"> Pin open</span></>}
          </button>
        </div>
      </aside>
      <div className="content">
        <header className="topbar">
          <div className="topbar-inner">
            <div className="crumb">{section.label}</div>
            {section.pages.length > 1 && (
              <div className="subtabs" role="tablist">
                {section.pages.map(([id, label]) => (
                  <button key={id} role="tab" aria-selected={id === page} className={id === page ? "active" : ""}
                    onClick={() => (location.hash = id)}>{label}</button>
                ))}
              </div>
            )}
            <div className="meta" title={ov.data?.data_dir ? `Data folder: ${ov.data.data_dir} (${ov.data.data_dir_source ?? ""})` : undefined}>
              {ov.data?.data_dir && <span className="meta-data">Data: {String(ov.data.data_dir).split(/[\\/]/).filter(Boolean).slice(-2).join("/")} · </span>}
              quality {ov.data?.quality_generated_at ?? "–"}
            </div>
            {ov.data?.data_lock && !ov.data.data_lock.stale && (
              <span className="pill" style={{ color: "var(--warning)" }}
                title={`Locked by ${ov.data.data_lock.user ?? "?"} on ${ov.data.data_lock.host ?? "?"} since ${ov.data.data_lock.started_at ?? "?"}`}>
                ⏳ {ov.data.data_lock.job ?? "job"} running · {ov.data.data_lock.user ?? ""}
              </span>
            )}
            <DataFreshness />
            <NotificationBell />
            <ThemeToggle theme={theme} setTheme={setTheme} />
          </div>
        </header>
        <main key={theme /* charts and map read the colour tokens when drawn: redraw on theme change */}>
          <ErrorBoundary key={page}>
            <Current />
          </ErrorBoundary>
        </main>
      </div>
    </div>
  );
}
