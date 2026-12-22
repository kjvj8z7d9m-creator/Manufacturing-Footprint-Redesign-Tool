# config/ — everything that changes from one client to another

The code never hard-codes these choices: adapt the tool to a client here (see
[`docs/guide/new_project_playbook.md`](../docs/guide/new_project_playbook.md) §4).

| File | What it decides | Who edits it |
|---|---|---|
| `project.yaml` | Data folder (`data_dir`), active deliveries, `auto_refresh` | Import page / by hand |
| `mapping.yaml` | Which client file and column feeds which table and field, units, priorities | By hand or "Suggest mapping" (AI, accepted) |
| `site_aliases.csv` | Correspondence of free-text site labels to site ids (A11) | By hand or "Suggest matches" (AI, accepted) |
| `reference/vocabulary.yaml` | Spellings of categories, qualities, liquid types; country aliases | By hand or "Suggest matches" (AI, accepted) |
| `reference/countries.csv` | Country master (ISO2, names, coordinates) | Rarely |
| `reference/template_examples.yaml` | Example values shown in the data-collection template | Rarely |
| `reference/land_110m.geojson` | Land outlines for the PowerPoint map (public domain) | Never |
| `assumptions.yaml` | Values used when the client gives none (each one listed in VALIDATION_LOG) | Tool lead |
| `quality.yaml` | Quality checks and thresholds | Tool lead |
| `validation_decisions.csv` | Decisions typed in the validation log (A19) | Data quality page |
| `manual_corrections.csv` | Consultant corrections and AI-assisted estimates (A21, A22) | Data page / Data quality page |
| `constraints.yaml` | Constraint register — only `validated` rules reach the solver | Constraints page |
| `cost_model.yaml` | Cost model parameters (transfer cost, qualification, WACC…) | Tool lead |
| `network.yaml` | Chain layers that can be optimised (bottling, DC, greenfield) | Tool lead |
| `optimisation.yaml`, `scenarios.yaml`, `sensitivities.yaml` | Solver settings, presets (now / opti / bold), sensitivity cases | Tool lead |
| `benchmarks.yaml` | Checks of the benchmark database | Tool lead |
| `center_of_gravity.yaml` | Center of Gravity settings | Tool lead |
| `greenfield_focus.yaml` | Non-financial criteria, groups and default weights | Tool lead / workshop |
| `ai_assistant.yaml` | Allow-lists for the AI assistant (estimate methods…) | Tool lead |
| `import_recipes/` | Saved column mappings of AI-assisted imports (rule A23), re-applied without the assistant | Consultant (via the dashboard) |
| `brand/` | Firm logo and slide template — not committed in the personal repo | Tool lead |

`validation_decisions.csv`, `manual_corrections.csv` and `constraints.yaml` hold client choices: commit them only in
the private client repository.
