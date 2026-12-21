# Brand assets

Drop the **official** logo files here (never redraw or retype the logo):

| File | Used on |
|---|---|
| `logo-black.svg` or `logo-black.png` | light theme (header) |
| `logo-white.svg` or `logo-white.png` | dark theme (header) |

Take them from the approved brand asset library; keep the aspect ratio and the exclusion space. The dashboard
serves them through `/api/brand/logo?variant=black|white` and shows nothing if a file is missing.
The colour tokens are in `frontend/src/styles.css` (top of the file); confirm them against the approved digital
brand guidelines before showing the tool to a client.
