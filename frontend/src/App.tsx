import { useEffect, useState } from "react";
import { useApi } from "./hooks";
import ErrorBoundary from "./components/ErrorBoundary";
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

const PAGES = [
  ["overview", "Overview", Overview],
  ["project", "Project & Data", Project],
  ["quality", "Data quality", Quality],
  ["data", "Data", Data],
  ["cog", "Center of Gravity", CenterOfGravity],
  ["baseline", "Baseline", Baseline],
  ["constraints", "Constraints", Constraints],
  ["assumptions", "Assumptions", Assumptions],
  ["run", "Run optimisation", RunSetup],
  ["results", "Scenarios & map", Results],
  ["library", "Scenario library", Library],
] as const;

type PageId = (typeof PAGES)[number][0];

function ThemeToggle({ theme, setTheme }: { theme: string; setTheme: (t: string) => void }) {
  useEffect(() => {
    if (theme) document.documentElement.setAttribute("data-theme", theme);
    else document.documentElement.removeAttribute("data-theme");
    try { localStorage.setItem("theme", theme); } catch { /* private mode */ }
  }, [theme]);
  const dark = theme === "dark" || (!theme && matchMedia("(prefers-color-scheme: dark)").matches);
  return (
    <button className="secondary" style={{ color: "var(--header-text)", borderColor: "rgba(255,255,255,.25)", padding: "6px 12px" }}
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
  const ready = ov.data?.ready;
  return (
    <>
      <header className="topbar">
        <div className="topbar-inner">
          <div className="mark" aria-hidden>MA</div>
          <div>
            <div className="brand-name">Footprint redesign <em>· control tower</em></div>
            <div className="brand-sub">Maison Arventis Spirits — fictional data</div>
          </div>
          <div className="meta">Data quality {ov.data?.quality_generated_at ?? "–"}</div>
          {ov.data && (
            <span className="pill" style={{ color: ready ? "#8fd3a6" : "#f0a3ad" }}>
              {ready ? "✓ Ready to optimise" : "✕ Not ready"}
            </span>
          )}
          <ThemeToggle theme={theme} setTheme={setTheme} />
        </div>
      </header>
      <nav className="tabs-bar">
        <div className="tabs-inner">
          {PAGES.map(([id, label]) => (
            <button key={id} className={id === page ? "active" : ""} onClick={() => (location.hash = id)}>{label}</button>
          ))}
        </div>
      </nav>
      <main key={theme /* charts and map read the colour tokens when drawn: redraw on theme change */}>
        <ErrorBoundary key={page}>
          <Current />
        </ErrorBoundary>
      </main>
    </>
  );
}
