<#
Brings the latest version of the development repository into the corporate repository, on a new branch,
without mixing the two Git histories. Run it from the root of the CORPORATE repository (PowerShell):

    .\tools\sync_from_dev.ps1                      # first time: asks for the development repo URL
    .\tools\sync_from_dev.ps1 -DevUrl https://github.com/<owner>/<dev-repo>.git

What it does:
  1. adds the development repo as a second remote named "dev" (once) and fetches its main branch;
  2. creates a branch sync/dev-<date> from the corporate main;
  3. copies every file of dev/main over the working tree and deletes the files that dev/main no longer has -
     EXCEPT the corporate-only files listed in $Keep (firm template and logos, .env, local data);
  4. commits. You then push the branch and open a pull request on the corporate GitHub as usual.

Nothing is pushed by the script. Corporate-only changes to other files would be overwritten: develop in the
development repository, not here (or port the change back there first).
#>
param([string]$DevUrl = "")

$ErrorActionPreference = "Stop"
$Keep = @("config/brand/", ".env", "data/")       # corporate-only paths, never touched by the sync

if (-not (Test-Path .git)) { throw "Run this script from the root of the corporate repository." }
if (git status --porcelain) { throw "Commit or stash your local changes first (git status is not clean)." }

$remotes = git remote
if ($remotes -notcontains "dev") {
    if (-not $DevUrl) { $DevUrl = Read-Host "URL of the development repository" }
    git remote add dev $DevUrl
}
git fetch dev main
git switch main
git pull --ff-only
$branch = "sync/dev-" + (Get-Date -Format "yyyyMMdd-HHmm")
git switch -c $branch

function Is-Kept([string]$path) {
    foreach ($k in $Keep) { if ($path -eq $k.TrimEnd("/") -or $path.StartsWith($k)) { return $true } }
    return $false
}

$devFiles = git ls-tree -r --name-only dev/main
$proFiles = git ls-files
$removed = 0
foreach ($f in $proFiles) {
    if (($devFiles -notcontains $f) -and -not (Is-Kept $f)) { git rm -q -- "$f"; $removed++ }
}
git checkout dev/main -- .
foreach ($k in $Keep) {
    # put back the corporate version of the kept paths (if the corporate main tracks them)
    $tracked = git ls-tree -r --name-only main -- $k.TrimEnd("/")
    if ($tracked) { git restore --staged --worktree --source=main -- $k.TrimEnd("/") }
}

git add -A
if (-not (git status --porcelain)) {
    Write-Host "Already up to date with dev/main - nothing to commit."
    git switch main; git branch -D $branch
    exit 0
}
$devSha = (git rev-parse --short dev/main)
git commit -q -m "Sync from the development repository (dev/main $devSha)"
Write-Host ""
Write-Host "Branch $branch created ($removed file(s) removed, kept: $($Keep -join ', '))."
Write-Host "Next: git push -u origin $branch   then open a pull request, check it, merge."
