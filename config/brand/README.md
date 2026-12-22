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

## PowerPoint template

| File | Used by |
|---|---|
| `deck_template.pptx` | the PowerPoint pack (`backend/reporting/deck.py`, button "⤓ PowerPoint pack") |

Copy the firm's slide template here under that exact name. The pack then uses its cover ("Title Slide - Photo
Dark - Client"), the "Title Only - White / Black" layouts, the section footer and page number of the template.
Without the file the pack is a plain 16:9 deck with the same palette (Georgia / Arial, burgundy A32020).
The template is **not committed** in the personal repository (`.gitignore`); in the corporate repository you may
commit it.

## Excel look

Every workbook written by the tool (results.xlsx, comparison, "⤓ Excel" exports) follows the firm's Excel model
template: Arial 10, Georgia titles, burgundy header row, pale-pink sub-titles, hairlines, no gridlines,
accounting number formats — see `backend/reporting/xlsx_style.py`. No template file is needed.
