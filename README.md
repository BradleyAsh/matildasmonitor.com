# Matildas Monitor

Source for [Matildas Monitor: Australian Women's Football Player Database](https://www.matildasmonitor.com/), a public, searchable database of Australian women's footballers across the A-League Women, NPL Women's and overseas professional leagues.

Scouting reports are published on [Substack](https://substack.com/@matildasmonitor).

## Stack

- Static site on GitHub Pages, custom domain via CNAME
- Player table is static HTML on the homepage, built by `build-players.py` from the published CSV of the sheet's `public_view` tab
- `players.json` holds the same public rows as data, for the player pages
- `python3 build-players.py` runs the privacy and data checks, rebuilds the table, shows the diff, and commits and pushes on y
- `python3 add-report.py` adds a row to the scouting reports index
