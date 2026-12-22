# data/ — local only, not synchronised with Git

Everything in this folder is produced on your machine and is **ignored by Git** (see `.gitignore`):
synchronising the code never touches your data or your results, and real client files can never be pushed.

| Folder | Content | Produced by |
|---|---|---|
| `raw/`, `templates/` | The client's files (fictional here) | `python -m demo_data_generator.messy` + `client_answers` — or the client |
| `truth/` | The clean fictional truth, for the tests only | `python -m demo_data_generator.messy` |
| `consolidated/` | Consolidated Excel, validation log, QA report | `python -m backend.ingestion.run` + `backend.quality.run` |
| `model/` | Model review (READINESS, constraints, baseline cost) | `python -m backend.model.run` |
| `scenarios/` | Optimisation results, one folder per scenario | `python -m backend.optimization.run --all` |
| `reports/` | PowerPoint packs | `python -m backend.reporting.deck` |
| `benchmarks/` | Generic benchmark database (fictional here) | `python -m demo_data_generator.benchmarks` — or the team |
| `center_of_gravity/` | Center of Gravity results, one folder per run | `python -m backend.location.run` |

On a new machine, `./start.sh` regenerates the demo data and the pipeline when they are missing — only in an
empty data folder: client files are never overwritten.

This folder is the default data folder. Another one (e.g. a OneDrive folder shared by the team) can be set with
the environment variable `FOOTPRINT_DATA_DIR` or `data_dir:` in `config/project.yaml`; it then holds the same
sub-folders (+ `.footprint.lock` while a dashboard job runs). See `docs/guide/new_project_playbook.md`.
