import { useState } from "react";
import { PageHead } from "../components/ui";

type Step = { n: string; title: string; page: string; shot?: string; tree?: string; what: string; clicks: string[]; tip?: string };

const DATA_TREE = `footprint-data/
  README.md               what each folder holds
  01_client_files/        raw client files (Import page)
  02_templates/           data-collection templates
  03_consolidated/        clean data + validation log
  04_model_review/        ready to optimise or not
  05_baselines/           approved baselines
  06_scenarios/           one folder per optimisation run
  07_reports/             PowerPoint packs, comparisons
  08_center_of_gravity/   Center of Gravity runs
  09_greenfield_focus/    Greenfield focus studies
  10_benchmarks/          benchmark database + backups
  _system/                used by the tool, do not edit`;

/** Step-by-step tutorial: one card per step of an engagement, with a screenshot of the page and where to click. */
const STEPS: Step[] = [
  { n: "0", title: "Get your bearings", page: "overview", shot: "overview",
    what: "The menu on the left follows the engagement, step 1 to 6. The top bar shows the page's tabs, data changes and the bell.",
    clicks: ["Bell (top right): new files, data updates, finished runs", "\"n file(s) changed\" (when shown): the data updates itself after a minute — or click Update data",
      "Dark / Light: theme", "📌 Pin open (bottom of the menu): keep the menu open — otherwise it stays a thin rail and opens on hover"] },
  { n: "0b", title: "Set the data folder (once per project)", page: "project", tree: DATA_TREE,
    what: "Client data never goes to Git. The team points the tool at one shared OneDrive folder that holds raw files, clean data and scenarios. Not needed for a demo: the tool then uses the repository's own data folder.",
    clicks: ["Create the folder in a OneDrive / SharePoint space approved for client data and share it with the team",
      "Sync it on your PC, then right-click it → Always keep on this device",
      "Copy its local path from the File Explorer address bar",
      "In a terminal: setx FOOTPRINT_DATA_DIR \"<the path you copied>\"",
      "Close and reopen the terminal / VS Code, then run start.bat",
      "Check the folder name at the bottom of the left menu (hover it for the full path)"],
    tip: "The tool creates the numbered folders: do not rename them. While a colleague's run is writing, yours is refused with their name." },
  { n: "1", title: "Bring the client's data in", page: "project", shot: "project",
    what: "Send the data-collection template, then drop the client's files. Each file shows which table it feeds.",
    clicks: ["Project & Data → Import", "Generate blank template / download the partial one", "Drop the files in \"Drop the client's files here\"",
      "A file marked \"not mapped\": Suggest mapping (AI) or add it to config/mapping.yaml"],
    tip: "Files land in <data>/01_client_files/. With a shared OneDrive data folder, your colleagues see them too." },
  { n: "1b", title: "Check the data quality", page: "quality", shot: "quality",
    what: "The validation log lists everything a human must confirm: conflicts, assumptions, missing values, unknown labels.",
    clicks: ["Project & Data → Data quality", "Filter by status / severity / owner", "Click a row to decide (accept, reject, comment)",
      "Unknown label or missing value: Suggest (AI) → check → Accept with your name"],
    tip: "An AI estimate is computed by the tool and stays flagged \"to confirm with the client\"." },
  { n: "2", title: "Center of Gravity", page: "cog", shot: "cog",
    what: "Where would we put the plants starting from scratch? Uses demand and the benchmark database.",
    clicks: ["Benchmark database panel: where the file lives, its status", "Download empty template → fill → drop it in the zone",
      "Another format (PwC extract, statistics): Import another format (AI)", "Choose the settings, Run Center of Gravity"] },
  { n: "3", title: "Validate the baseline", page: "baseline", shot: "baseline",
    what: "Today's network: costs, utilisation, map and flows. Approving it freezes the reference for every scenario.",
    clicks: ["Baseline", "Check the costs, the map and the Sankey (bulk = violet, finished goods = blue)", "Approve the baseline with your name"] },
  { n: "4", title: "Set the rules", page: "constraints", shot: "constraints",
    what: "Only validated rules reach the optimisation. Assumptions are the numbers used for costs.",
    clicks: ["Constraints & assumptions → Constraints", "Validation strip: counts; click a rule to edit status / value",
      "Describe a rule in plain words (AI) or Propose a constraint", "Assumptions tab: review the cost assumptions"] },
  { n: "5", title: "Run the optimisation", page: "run", shot: "run",
    what: "Choose the preset, the objective and the options. The expected time and a timer are shown.",
    clicks: ["Optimisation", "Preset (now / opti / bold) and objective (net of one-offs or recurring only)",
      "Site closures, max greenfields, DC layer", "Run — you can leave the page, the run continues"],
    tip: "About 1 min for now, 7 min for opti, 9 min for bold on a laptop." },
  { n: "6", title: "Read the results", page: "results", shot: "results",
    what: "Recurring cash savings, one-off cash, payback, map (closed = red ✕, receives = green, gives = orange), projects, utilisation, flows.",
    clicks: ["Scenarios & results → Scenarios & map", "Pick a scenario card", "⤓ Excel on any table or chart", "⤓ PowerPoint pack (Strategy& template)"] },
  { n: "6b", title: "Compare and keep the runs", page: "library", shot: "library",
    what: "Every run is kept with its settings, run time and data version; stale runs are flagged.",
    clicks: ["Scenarios & results → Scenario library", "Open, rerun, archive, compare several runs in one workbook"] },
  { n: "+", title: "Option — Greenfield focus", page: "greenfield", shot: "greenfield",
    what: "Where exactly in a region: candidates scored on labour, logistics, utilities & ESG, risks & incentives.",
    clicks: ["Options → Greenfield focus", "New study (from a run's greenfields or by hand)", "Values template → fill → Import values (or Import another format, AI)",
      "Move the weights in the workshop; check robustness; Excel export"] },
];

export default function Guide() {
  const [zoom, setZoom] = useState<string | null>(null);
  return (
    <>
      <PageHead overline="Tutorial" title="How to use the tool, step by step">
        One card per step, in the order of the menu. The red numbers on each screenshot match the numbered actions.
        Click a screenshot to enlarge it, or the button to open the page.
      </PageHead>
      <div className="guide">
        {STEPS.map((s) => (
          <section key={s.n} className="panel guide-step">
            <div className="guide-text">
              <div className="guide-num">{s.n}</div>
              <h2>{s.title}</h2>
              <p>{s.what}</p>
              <ol>{s.clicks.map((c) => <li key={c}>{c}</li>)}</ol>
              {s.tip && <p className="guide-tip">💡 {s.tip}</p>}
              <button onClick={() => (location.hash = s.page)}>Open this page →</button>
            </div>
            {s.tree && <pre className="guide-tree">{s.tree}</pre>}
            {s.shot && <button className="guide-shot" onClick={() => setZoom(s.shot ?? null)} aria-label={`Enlarge screenshot: ${s.title}`}>
              <img src={`/guide/${s.shot}.jpg`} alt={`Screenshot: ${s.title}`} loading="lazy" />
            </button>}
          </section>
        ))}
        <section className="panel">
          <h2>Going further</h2>
          <p className="small">In the repository: <code>README.md</code> (start here), <code>docs/guide/new_project_playbook.md</code> (a new
            client project from scratch), <code>docs/guide/how_the_tool_works.md</code>, <code>docs/guide/ai_assistant.md</code>,
            <code> docs/rules/ingestion_rules.md</code>, <code>config/README.md</code>.</p>
        </section>
      </div>
      {zoom && (
        <div className="guide-zoom" onClick={() => setZoom(null)} role="dialog" aria-label="Screenshot">
          <img src={`/guide/${zoom}.jpg`} alt="Screenshot enlarged" />
        </div>
      )}
    </>
  );
}
