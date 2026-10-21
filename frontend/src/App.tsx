import { useEffect, useState } from "react";
import Overview from "./pages/Overview";
import Data from "./pages/Data";
import Quality from "./pages/Quality";
import Assumptions from "./pages/Assumptions";
import Constraints from "./pages/Constraints";
import Results from "./pages/Results";

const PAGES = [
  ["overview", "Overview", Overview],
  ["data", "Data", Data],
  ["quality", "Quality", Quality],
  ["assumptions", "Assumptions", Assumptions],
  ["constraints", "Constraints", Constraints],
  ["results", "Results & map", Results],
] as const;

type PageId = (typeof PAGES)[number][0];

export default function App() {
  const fromHash = () => (location.hash.slice(1) as PageId) || "overview";
  const [page, setPage] = useState<PageId>(fromHash());
  useEffect(() => {
    const h = () => setPage(fromHash());
    addEventListener("hashchange", h);
    return () => removeEventListener("hashchange", h);
  }, []);
  const Current = (PAGES.find((p) => p[0] === page) ?? PAGES[0])[2];
  return (
    <div className="layout">
      <nav className="side">
        <div className="brand">
          <h1>Footprint redesign</h1>
          <small>Maison Arventis Spirits — fictional data</small>
        </div>
        {PAGES.map(([id, label]) => (
          <button key={id} className={id === page ? "active" : ""} onClick={() => (location.hash = id)}>
            {label}
          </button>
        ))}
      </nav>
      <main>
        <Current />
      </main>
    </div>
  );
}
