<!-- layout 2026-12-22 -->
# Footprint redesign tool — data folder

Client data: **never** commit it to Git. Shared with the team (e.g. OneDrive), one run at a time
(the tool takes a lock, `.footprint.lock`, while it writes).

| Folder | What is inside |
|---|---|
| `01_client_files` | Raw files from the client, as received. Drop them here or on Project & Data → Import. Never edit them. |
| `02_templates` | Data-collection templates (blank / partial / filled) sent to and received from the client. |
| `03_consolidated` | Clean data built by the tool: consolidated.xlsx (with the VALIDATION_LOG sheet) and the quality report. |
| `04_model_review` | Readiness check of the data for the optimisation (model_review.xlsx / .json). |
| `05_baselines` | Approved baselines (snapshot of today's network), one folder per approval. |
| `06_scenarios` | Optimisation runs, one folder per run (<scenario>-<date-time>): results.xlsx, settings, meta. |
| `07_reports` | PowerPoint packs and scenario comparisons. |
| `08_center_of_gravity` | Center of Gravity runs, one folder per run. |
| `09_greenfield_focus` | Greenfield focus studies (candidates, criteria values, scores), one folder per study. |
| `10_benchmarks` | Benchmark database (benchmarks.xlsx) and its backups. |
| `_system` | Used by the tool: activity feed, files waiting for an AI-assisted import, demo truth. Do not edit. |

Written by the tool (backend/paths.py). Folder names are fixed: do not rename them.
