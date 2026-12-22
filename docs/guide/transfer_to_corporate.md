# Moving the tool to the corporate environment

> Audience: the tool lead and any consultant installing the tool on a managed workstation (Windows).
> The personal repository stays the development reference (fictional data only); the corporate repository is a
> copy that receives updates from time to time.

## 1. Export a clean copy (no Git history)

The Git history of the development repository contains early commits that are not needed in the corporate copy.
Export the current `main` as a plain folder, **without** history:

```bash
./tools/export_clean_copy.sh            # → dist/footprint-tool-<date>.zip (code, config, docs, built dashboard)
```

The archive holds what Git tracks only: no `data/` (fictional data is regenerated on first start), no `.venv`,
no `node_modules`. Check the content before copying it (see §4).

## 2. Create the corporate repository

1. Create an empty repository in the corporate GitHub (no README, no licence).
2. Unzip the archive into a new folder, then in a terminal in that folder:
   ```bash
   git init -b main
   git add .
   git commit -m "Footprint redesign tool — initial import"
   git remote add origin <corporate repository URL>
   git push -u origin main
   ```
3. Protect `main` (pull requests only) and keep the CI workflow (`.github/workflows/ci.yml`) if GitHub Actions is
   allowed; otherwise run the checks locally (§3).

## 3. Install on a Windows workstation

1. Python 3.11 or 3.12 (corporate software centre, or Miniconda). Node.js is **not** needed: the built dashboard is in
   the repository (`frontend/dist`).
2. Double-click `start.bat`, or in a terminal: `start.bat` (`--port 8001` if 8000 is busy).
   It creates a local `.venv` (or the conda env `footprint`), installs the packages, generates the fictional data and
   opens http://127.0.0.1:8000. It never stops other programs and never updates the code by itself (`--update`).
3. If the corporate proxy blocks `pip`, ask for the packages of `requirements.txt` to be allowed, or install them from
   the internal mirror (`pip install -r requirements.txt --index-url <mirror>`).
4. Checks: `pip install -r requirements-dev.txt`, then `ruff check`, `mypy`, `python -m pytest -q` (about 8 minutes).
5. Drop the official logo files (`logo-black.svg|png`, `logo-white.svg|png`) and the slide template
   (`deck_template.pptx`) in `config/brand/` (see its README); commit them with `git add -f config/brand/*`
   (the `.gitignore` inherited from the development repository ignores them).

`start.bat` has not been tested on Windows yet: report any step that fails.

## 4. Before the first push — checklist

- [ ] No client name, real brand, real site, person's name or credentials in the files:
      `git grep -n -i -E "<client>|<brand>|password|secret|token"` (replace the placeholders).
- [ ] `data/` is absent from the commit (it is git-ignored) and `config/manual_corrections.csv`,
      `config/validation_decisions.csv` hold no real data.
- [ ] Real client files stay outside the repository and outside synced folders (SharePoint / OneDrive) not approved
      for it: keep them in the data folder (`data/` locally, or a team folder set with `FOOTPRINT_DATA_DIR`, see
      [`new_project_playbook.md`](new_project_playbook.md) §2).
- [ ] `config/brand/` holds only approved logo files.

## 5. Working with GitHub Copilot

`CLAUDE.md` holds the rules for any AI writing code in the repository; `.github/copilot-instructions.md` points
Copilot to the same rules. Keep the habits of the development repository: one branch per change, tests in `tests/`,
`ruff check && mypy && python -m pytest -q` before every pull request, and the specs in `docs/specs/` updated with the
code.

## 6. Update the corporate repository from the development one

**Rule: change the code in the development repository only.** A file changed directly in the corporate repository
is overwritten by the next update.

The corporate repository knows two addresses: `origin` (corporate GitHub, where you push) and `dev` (development
repository, where you fetch new versions). The two histories stay separate: only the content of the files travels.

**Once per computer**, in the corporate repository folder:

```powershell
git remote add dev https://github.com/<owner>/<dev-repo>.git
```

**At each update** (replace YYYYMMDD with today's date):

```powershell
git switch main
git pull
git fetch dev main
git switch -c sync/dev-YYYYMMDD
git checkout dev/main -- .
git commit -m "Sync from dev"
git push -u origin sync/dev-YYYYMMDD
```

Open the pull request on the corporate GitHub, merge it, then `git switch main`, `git pull` and `start.bat`.
Colleagues only need `git pull`, then `start.bat`.

| If you see | Cause and fix |
|---|---|
| `urldefense.com` in the address | Link rewritten by the mail filter: `git remote set-url dev <address copied from GitHub>` |
| `HEAD detached` | The final dot of `git checkout dev/main -- .` is missing: `git switch sync/dev-YYYYMMDD`, then run it again |
| `nothing to commit` | Already up to date, or `git fetch dev main` failed just before: read its message |
| `Repository not found` | Git uses the corporate account: sign in with the account that owns the development repository |

- Files that exist only in the corporate repository (firm template, logos) are kept.
- Files deleted in development are not deleted by these commands; leftovers in `frontend/dist/assets` are harmless.
- **Never do this in a client's repository**: it would replace the client's mapping, constraints and decisions in
  `config/` with the demo ones.
- `tools/sync_from_dev.ps1` automates these steps and also removes deleted files, but has not been tested on Windows.

Client-specific adaptations happen in a copy of the corporate repository per client: step by step in
[`new_project_playbook.md`](new_project_playbook.md) (client copy, shared data folder, what to adapt, run order).
