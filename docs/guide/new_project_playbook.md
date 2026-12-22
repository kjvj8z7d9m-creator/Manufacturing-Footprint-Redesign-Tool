# New client project playbook

> Audience: a consultant starting a new client engagement with the tool, from scratch.
> Read with: [`how_the_tool_works.md`](how_the_tool_works.md) (what each step does) and
> [`transfer_to_corporate.md`](transfer_to_corporate.md) (installing on a corporate workstation).

The idea in one sentence: **one copy of the code per client (Git), one data folder per client (outside Git)**.
The code and `config/` describe *how* the client is modelled; the data folder holds *what* the client sent and
everything computed from it.

---

## 1. Create the client's copy of the tool

1. Start from the corporate repository (the reference version, fictional data only).
2. Export a clean copy without history and create a new **private** repository for the client:
   ```bash
   ./tools/export_clean_copy.sh            # → dist/footprint-tool-<date>.zip
   ```
   Unzip it, `git init -b main`, commit, push to the new repository (steps in `transfer_to_corporate.md` §2).
   Use a code name for the repository (e.g. `footprint-project-orion`), never the client's name.
3. Each consultant of the team clones that repository and runs `start.bat` (Windows) or `./start.sh` once — after
   setting the data folder (§2), so the demo data is not generated where the client data will go.

Improvements that are useful for every client go back to the corporate repository (pull request there), not only
into the client copy.

---

## 2. Set the data folder

By default the data folder is `<repo>/data` (ignored by Git). For a real engagement, put it **outside the repo**.
The tool reads, in this order (first match wins; see `backend/paths.py`):

| Where | Example | When to use |
|---|---|---|
| Environment variable `FOOTPRINT_DATA_DIR` | Windows: `setx FOOTPRINT_DATA_DIR "%USERPROFILE%\OneDrive - Firm\Orion\footprint-data"` (open a new terminal afterwards). macOS: `export FOOTPRINT_DATA_DIR="$HOME/OneDrive - Firm/Orion/footprint-data"` in `~/.zshrc` | Path that differs from one laptop to the other |
| `data_dir:` in `config/project.yaml` | `data_dir: "~/OneDrive - Firm/Orion/footprint-data"` (`~` = your home folder) | Same path on every laptop of the team: commit it once in the client repo |
| Default | `<repo>/data` | Training, demo, a solo project on one laptop |

Check which folder is used: `python -m backend.paths` (it also prints at dashboard start-up, and the API returns it
in `/api/overview` as `data_dir`). Restart the dashboard after changing the setting.

### Two consultants on the same project (recommended set-up)

**Set-up, step by step (each consultant, once per project):**
1. The project lead creates the folder in the team's OneDrive / SharePoint space approved for client data, e.g.
   `Client X / footprint-data`, and shares it with the team.
2. Each consultant syncs it on the laptop: in SharePoint "Sync", or in OneDrive "Add shortcut to My files", then
   right-click the folder → **Always keep on this device**.
3. Each consultant copies the folder's local path (File Explorer address bar, e.g.
   `C:\Users\<you>\OneDrive - Firm\Client X\footprint-data`) and sets it once — the path differs from one laptop to
   the other, so use the environment variable, not `project.yaml`:
   `setx FOOTPRINT_DATA_DIR "C:\Users\<you>\OneDrive - Firm\Client X\footprint-data"`, then close and reopen the
   terminal / VS Code.
4. Start the tool (`start.bat`). The left menu shows the folder name at the bottom; on an empty folder the tool
   creates the numbered folders and their README (no demo data is ever written into a client folder that holds files).

- Put the **whole data folder** in a OneDrive / SharePoint folder shared with the team (approved for client data),
  and point both laptops to it (`data_dir:` in `config/project.yaml` if the path is the same, else the env var).
- In OneDrive, right-click the folder → **Always keep on this device**: the tool reads files directly and must not
  wait for "online-only" files to download.
- **One run at a time.** Every dashboard job (data pipeline, optimisation, Center of Gravity, sensitivity, PowerPoint
  pack) writes a lock file `<data folder>/.footprint.lock` (who, which computer, since when). While a colleague's
  job runs, yours is refused with a message naming them. A lock older than 6 hours, or left by a process that no
  longer runs on your own laptop, is ignored. To remove a lock by hand once you know the other run has ended:
  `python -m backend.api.locks --release`. OneDrive syncs within seconds, not instantly: say on the team chat when
  you launch a long run.
- Runs never overwrite each other: each optimisation run gets its own folder `06_scenarios/<scenario>-<date-time>/`,
  each Center of Gravity run `08_center_of_gravity/<date-time>_<mode>_<n>/`, each baseline `05_baselines/BL-<date-time>/`.
- **Never put client data in Git.** What *is* in Git, in `config/`, is the project's modelling: mapping, aliases,
  assumptions, constraints, decisions. Commit and push those changes so your colleague gets them (pull before you
  work). Note that `config/validation_decisions.csv` and `config/manual_corrections.csv` contain values and comments
  about the client's data: they only go to the client's private repository, never to the corporate one.
- Demo data is generated only in an **empty** data folder: the start scripts and the demo generators refuse to write
  over a folder that holds client files.

---

## 3. Folder map

`<data>` = the data folder of §2. The folders are numbered in the order of the engagement and created by the tool
(with a `README.md` explaining them) the first time it starts on that folder; a folder of the former flat layout
(`raw/`, `scenarios/`…) is moved to its numbered name automatically. Paths `data/raw`, `data/scenarios`… written in
`config/` are logical names that the tool maps to these folders (`LAYOUT` in `backend/paths.py`).

```
<data>/
  README.md               what each folder holds
  01_client_files/        raw client files, as received (Import page)
  02_templates/           data-collection and benchmark templates
  03_consolidated/        consolidated.xlsx (with VALIDATION_LOG), qa_report.json
  04_model_review/        readiness for the optimisation
  05_baselines/           approved baselines
  06_scenarios/           optimisation runs (one folder per run)
  07_reports/             PowerPoint packs, comparisons
  08_center_of_gravity/   Center of Gravity runs
  09_greenfield_focus/    Greenfield focus studies
  10_benchmarks/          benchmark database + backups
  _system/                activity feed, pending AI imports, demo truth (do not edit)
  .footprint.lock         present only while a job writes
```

| What | Where | Written by |
|---|---|---|
| Raw client files (drag and drop on **Project & Data → Import**) | `<data>/01_client_files/` (`paths.raw` in `config/mapping.yaml`) | You / the dashboard upload (xlsx or csv, ≤ 50 MB, never overwritten without confirmation) |
| Data collection templates (blank, partial, filled) | `<data>/02_templates/` | Import page / `python -m backend.ingestion.template`; the filled one is named in `paths.template` of `mapping.yaml` |
| Clean consolidated data (one sheet per table + `_lineage`, `_issues`, `_conflicts`, `_sources`) | `<data>/03_consolidated/consolidated.xlsx` | Data pipeline (`backend.ingestion.run`) |
| Validation log and QA report | sheet `VALIDATION_LOG` (and QA sheets) of `consolidated.xlsx`, `<data>/03_consolidated/qa_report.json` | Data pipeline (`backend.quality.run`) |
| Validation decisions | `config/validation_decisions.csv` (Git, client repo) | Data quality page |
| Manual corrections of values | `config/manual_corrections.csv` (Git, client repo) | Data page |
| Model review (READINESS, constraints, baseline cost) | `<data>/04_model_review/model_review.xlsx` + `.json` | Data pipeline (`backend.model.run`) |
| Approved baselines | `<data>/05_baselines/<id>/` | Baseline page |
| Optimisation runs (results.xlsx, results.json, meta.json, model.lp.gz, sensitivity) | `<data>/06_scenarios/<run_id>/` | Run optimisation page / `backend.optimization.run` |
| Center of Gravity runs | `<data>/08_center_of_gravity/<run_id>/` | Center of Gravity page / `backend.location.run` |
| PowerPoint packs, scenario comparison | `<data>/07_reports/` | Scenario library / `backend.reporting.deck`, `backend.reporting.compare` |
| Benchmark database | `<data>/10_benchmarks/benchmarks.xlsx` (`path` in `config/benchmarks.yaml`) | The team (from the template) — fictional one from `demo_data_generator.benchmarks` |
| Benchmark template | `<data>/02_templates/benchmarks_template.xlsx` | Center of Gravity page / `backend.location.benchmarks --template` |
| Greenfield focus studies (study.json, values.json, results.json) | `<data>/09_greenfield_focus/<study_id>/` (`output_dir` in `config/greenfield_focus.yaml`) | Greenfield focus page (option) — demo study from `demo_data_generator.greenfield_focus` |
| Lock file | `<data>/.footprint.lock` | Dashboard jobs (§2) |
| Demo truth (tests only) | `<data>/_system/demo_truth/` — absent on a client project | `demo_data_generator.messy` |

---

## 4. Adapt the tool to the client

Most adaptations are configuration. Work through this list with the client's data request and first files.

| Topic | File(s) | Config only? |
|---|---|---|
| Which client file / sheet / column feeds which table, units, deliveries (`delivery:` tags) | `config/mapping.yaml` | Yes |
| Site labels that cannot be matched automatically (internal codes) | `config/site_aliases.csv` | Yes |
| Vocabulary (category, quality, liquid type spellings), countries | `config/reference/vocabulary.yaml`, `countries.csv` | Yes |
| Completion assumptions (only when no source gives a value; all listed for validation) | `config/assumptions.yaml` | Yes |
| Quality checks: severities, thresholds | `config/quality.yaml` | Yes |
| AI suggestions for ingestion (optional): sample size sent, allowed estimate methods, ratio drivers, benchmark fields — rule A22, validated 2026-12-22 | `config/ai_assistant.yaml` (+ `.env` for the provider) | Yes |
| Cost model rules (fixed-cost absorption, line split, ...) | `config/cost_model.yaml` | Yes, for the parameters; a new cost component needs code |
| Business rules (rules of origin, capacity caps, closure caps, ...) | `config/constraints.yaml` — only `status: validated` rules are applied; new ones start `proposed` | Yes, for the supported types (`backend/model/constraints.py`); a rule of type `custom` is shown as *not supported* and needs code |
| Scenarios (now / opti / bold, overrides of the register) | `config/scenarios.yaml` | Yes |
| Solver settings (MIP gap, node budget, time limit), near-optimal alternatives, DC candidates, greenfield caps | `config/optimisation.yaml` | Yes |
| Objective and run options (net of one-offs vs recurring only, closures allowed, DC layer, greenfield) | Chosen at launch on the **Run optimisation** page (saved in each run's `meta.json`) | Yes |
| Sensitivity cases | `config/sensitivities.yaml` | Yes |
| Chain layers and which can be optimised (distillery / bottling / DC) | `config/network.yaml` | Describing the chain is config; a **new decision layer** (e.g. optimising distilleries, a hub layer) needs code in `backend/optimization/model.py` |
| Center of Gravity settings (archetype, number of sites, candidate regions) | `config/center_of_gravity.yaml` | Yes |
| Benchmark database (labour, energy, real estate, logistics, archetypes per location) | `<data>/10_benchmarks/benchmarks.xlsx`, from the template; checks in `config/benchmarks.yaml` | Yes. The shipped workbook is **generic and fictional** (`demo_data_generator/benchmarks.py`): replace it with sourced values before showing any Center of Gravity or greenfield number |
| Brand (logo) | `config/brand/` | Yes |
| Another sector (e.g. not spirits): new tables or fields, other product attributes | `backend/model/schemas.py` + spec + tests | **Code** (the data contract). Check `docs/specs/00_scoping.md` first: many sectors fit the same chain with other labels |

Rules: never hard-code a client value in `backend/`; if a situation is not covered by `docs/rules/ingestion_rules.md`,
flag it in the validation log and decide with the tool lead.

---

## 5. Update or add client data

1. **New or updated file**: drop it on **Project & Data → Import** (or copy it into `<data>/raw/`). Same name =
   replacement after confirmation. The page shows whether each file is used by `config/mapping.yaml`: a new file is
   read only once it has a mapping entry.
2. **A new delivery** (e.g. the client's answers to the validation log): add its sources to `mapping.yaml` with
   `delivery: round2` (or `round3`, ...) and declare them *before* the older sources of the same type, so they win
   (rule A20). Include / exclude a delivery on the Import page (`config/project.yaml`).
3. **One wrong value**: correct it on the **Data** page (author + reason) → `config/manual_corrections.csv`, applied
   at the next pipeline run as `consultant_correction` and listed in the validation log. Do not edit the
   consolidated Excel by hand: it is regenerated.
4. **The data updates itself** (`auto_refresh: true` in `config/project.yaml`, the default): when a raw file, the
   template or an ingestion config file is newer than the consolidated data, the top bar shows "n file(s) changed"
   and the dashboard re-runs the data pipeline once the files have been quiet for one minute (time for OneDrive to
   finish syncing) — whether the file came through the Import page or was copied into the folder. Files that no
   mapping entry reads show "not mapped" (red, links to Import). With `auto_refresh: false`, use **Update data** in
   the top bar. From a terminal: `python -m backend.ingestion.run && python -m backend.quality.run &&
   python -m backend.model.run`. Validation decisions are kept (`config/validation_decisions.csv`).
   Only the dashboard that is open runs the automatic update; with two consultants on one OneDrive folder the lock
   makes sure only one runs it.
5. Optimisation runs are **never** re-run automatically (minutes, and a decision): earlier runs computed on other data are flagged **stale** in the Scenario library (data fingerprint
   changed); the Baseline page says if the data changed since the last approval. Re-approve, then re-run.

---

## 6. Run an engagement, page by page

Order of the dashboard sidebar. Run times: laptop, fictional demo data (a larger client network takes longer).

| Step | Page | What you do | Run time |
|---|---|---|---|
| 0 | **Overview** | Check readiness (READINESS, blocking items, items to validate) and the data folder | — |
| 1 | **Project & Data → Import** | Download the blank template for the client; drop the client files; check each file feeds a mapping source; choose deliveries; run the data pipeline | ≈ 1 min |
| 2 | **Project & Data → Data quality** | Go through the validation log with the client (owner client) and internally (owner consultant): validate / reject; send open items back to the client | — |
| 3 | **Project & Data → Data** | Browse tables, check lineage of a value, correct a value (author + reason) | — |
| 4 | **Center of Gravity** | Check the benchmark database status; run a full-cost CoG (number of sites free or imposed) and a run optimised on transportation costs only, as a sanity check | — |
| 5 | **Baseline** | Review today's cost, map and flows with the client; approve a named baseline (checklist) | — |
| 6 | **Constraints & assumptions** | Workshop with the client (constraints template); set each rule to validated / rejected; review the assumptions | — |
| 7 | **Optimisation → Run optimisation** | Pick a preset (now / opti / bold), the objective and options (closures, DC layer, greenfield); launch | Now ≈ 1 min, Opti ≈ 7 min, Bold ≈ 9 min; DC layer ≈ +2 min; greenfield ≈ 3 min |
| 8 | **Scenarios & results → Scenarios & map** | Read each run: savings bridge, map, sites, transfers, near-optimal alternatives; run the sensitivity analysis | sensitivity: one solve per case of `config/sensitivities.yaml` |
| 9 | **Scenarios & results → Scenario library** | Compare runs, rerun with a change (linked run), archive, download; generate the PowerPoint pack (`<data>/07_reports/`) | — |

**Center of Gravity — where to put the data.** The page reads one workbook, `<data>/10_benchmarks/benchmarks.xlsx`
(the panel *Benchmark database* shows the exact folder, whether it is the fictional demo or team-provided data, its
last change and its findings). Either download the empty template, fill it and drop it on the panel (it replaces the
workbook after validation, the previous one is kept as `benchmarks_<timestamp>.xlsx`; blocking findings need your
confirmation), or save it at that path yourself — or use **Import another format (AI)** for an extract in another
layout (rule A23, validated 2026-12-22; see `docs/guide/ai_assistant.md`).

### Greenfield focus region (option)

Sidebar → **Options → Greenfield focus**. Use it once the network optimisation (greenfield option) or the Center of
Gravity has chosen a country or region on cost: it compares a few precise locations (3–8 cities or industrial zones)
inside that region on **non-financial** criteria.

1. **New study**: label + region, and candidates either from a run of the Scenario library (the greenfield sites it
   opened) or added by hand (name, ISO2 country, region / zone, lat, lon). Both can be mixed: start from the run's
   greenfield, then add the nearby zones.
2. **Values**: download the **values template** (sheet `values`: one row per candidate, one column per criterion,
   rows 2–3 = unit and label; sheet `criteria`: definitions and source hints), fill it, import it back — or type the
   values in the *Criteria values* table. A row without `candidate_id` (but with name, country, lat, lon) is imported
   as a new candidate. Statistics in another format (employment by region, labour availability, logistics, energy…):
   **Import another format (AI)** maps their columns to criterion ids and matches the rows to the candidates by name,
   region or country (rule A23, validated 2026-12-22). The study files live in `<data>/09_greenfield_focus/<study_id>/` (shown on
   the page). Every value keeps its source (column `source`, or "manual entry (dashboard)").
3. **Weights** (workshop): sliders per group and per criterion, normalised to 100 %; the scorecard and the robustness
   are recomputed live; **Save weights** stores them in the study.
4. Read the **scorecard** (score 0–100, stacked by group), the **robustness** (share of weight draws where each
   candidate ranks first, rank range) and **what weight changes the winner**. **Excel export** gives the scorecard,
   weights, values, scores, robustness, items to collect and the cost view.

Criteria groups, criteria, units, directions, default weights, scoring method (min-max or thresholds) and the
robustness settings are in `config/greenfield_focus.yaml` — adapt them to the client before the workshop (never
rename a criterion id once a study holds values). A missing value is never filled: the score uses the criteria that
have a value, the coverage is shown (flag below `min_coverage`) and the value appears in *Items to collect*. The
**cost view (from benchmarks)** shows the benchmark labour, energy and land costs of each candidate's country next
to the score; it is never part of it.

---

## 7. Checklist before showing numbers to the client

- [ ] READINESS = YES; no run stamped *NOT VALIDATED DATA* (`--allow-not-ready` is for demos only).
- [ ] Validation log: no blocking item; every assumption validated or explicitly accepted by its owner.
- [ ] Baseline approved and matching the current data (Baseline page); baseline cost reconciled with the client's P&L.
- [ ] Constraints: every rule discussed with the client is `validated` or `rejected`; no mandatory `custom` rule left
      unmodelled (shown on every SUMMARY as "Client rules NOT modelled").
- [ ] Runs not stale (Scenario library), solver status optimal within the MIP gap, "Reproducible" = yes
      (`python -m backend.optimization.check --scenario opti` if in doubt).
- [ ] Sensitivity run on the recommended scenario: the recommendation holds on the main assumptions.
- [ ] Benchmark database sourced (not the fictional one) if a Center of Gravity or greenfield result is shown.
- [ ] Greenfield focus (if shown): values sourced (no FICTIONAL demo value), coverage ≥ `min_coverage` for the
      candidates discussed, weights agreed in the workshop and saved.
- [ ] Pack generated from the final runs; numbers on slides match `results.xlsx`.
- [ ] No client data in Git (`git status` clean of data files; data folder outside the repo).
