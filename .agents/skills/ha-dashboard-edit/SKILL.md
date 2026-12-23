---
name: ha-dashboard-edit
description: >-
  Safely edit Home Assistant Lovelace dashboards (.storage/lovelace.lovelace)
  and custom JS resources (.storage/lovelace_resources) on the DS218play setup.
  Use whenever changing cards, layouts, tabs, titles, or www/*.js frontend cards.
---

# Safe Home Assistant Dashboard Edit (`ds218play`)

Always follow this workflow when modifying `.storage/lovelace.lovelace`, `.storage/lovelace_resources`, or custom frontend cards in `H:\config\www\`.

## Steps

1. **Inspect current state (read-only)**
   - Read `H:\config\.storage\lovelace.lovelace` (and `lovelace_resources` if adding/updating a JS card).
   - Preserve any custom card order or manual UI edits the user made.

2. **Check `www/*.js` changes (if applicable)**
   - Run `node --check "H:\config\www\<card>.js"` to verify JS syntax.
   - If the JS file changed, plan to bump the cache-busting query string `?v=N` in `.storage/lovelace_resources`.
   - *(Note: pure `www/*.js` edits with no `.storage/` change only need `Ctrl+Shift+R` in the browser — no HA stop required.)*

3. **Write a `.mjs` edit script and dry-run it**
   - Put the transformation in a `.mjs` file in the conversation scratch directory (avoid inline `node -e` in PowerShell 5.1).
   - Support a `--dry-run` flag writing to a scratch copy instead of `H:\config\.storage\...`.
   - Run the dry-run and confirm exact output (view list, card titles, valid JSON).

4. **Ask the user to stop Home Assistant**
   - Give the exact command:
     ```bash
     sudo /usr/syno/bin/synopkg stop homeassistant
     ```
   - Do **not** touch `.storage/` until the user confirms HA is stopped.

5. **Back up and apply**
   - Create dated backups in `H:\config\backups\` (`lovelace.lovelace.bak-<tag>-YYYYMMDD`, and `lovelace_resources.bak-<tag>-YYYYMMDD` if modified).
   - Run the `.mjs` script against the live `.storage/` file(s).
   - Verify clean JSON output and expected changes.

6. **Tell the user to start HA and hard-refresh**
   - Give the exact command:
     ```bash
     sudo /usr/syno/bin/synopkg start homeassistant
     ```
   - Remind them to press **`Ctrl+Shift+R`** in the browser (especially after bumping `?v=N` or registering a new JS resource) and wait until HA finishes initializing (~90 s on DS218play) before assuming a card error is real.
