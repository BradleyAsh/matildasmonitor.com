#!/usr/bin/env python3
"""Build the homepage player table from the public_view tab.

Run from the repo root:  python3 build-players.py

Reads the published CSV of the public_view tab (and nothing else), runs the
privacy and data checks, then writes:
  index.html     table rows, filter options and player counts, between markers
  players.json   the same public rows as data, for the player pages to reuse
  sitemap.xml    homepage lastmod, when the page content changed

It then shows what changed and commits and pushes if you say yes.
If any check fails, nothing is written.

Options:
  --csv PATH   read a local CSV export of public_view instead of the URL
  --check      run the checks and print the summary, write nothing
  --no-git     write the files but skip the commit and push question
"""
import argparse
import csv
import datetime
import html
import io
import json
import os
import re
import subprocess
import sys
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
PAGE = os.path.join(ROOT, "index.html")
DATA = os.path.join(ROOT, "players.json")
SITEMAP = os.path.join(ROOT, "sitemap.xml")

# Published CSV link for the public_view tab ONLY.
# Sheet: File > Share > Publish to web > public_view > Comma-separated values.
# Never publish "Entire document": that would expose Master and u16_minimal.
CSV_URL = "https://docs.google.com/spreadsheets/d/e/2PACX-1vRrgJ9dSgk9wTq_BEmuUYXclcZc7S4rcp1ZQEz2_iJrYMjiBV2WiAiQAw-TSJUrANv11yVjvvxejnLd/pub?gid=1910843060&single=true&output=csv"

# The exact public_view header. Any other header (for example Master) is refused.
COLUMNS = [
    "Name", "Position", "Club", "Country", "YOB", "Player Status",
    "Last Seen Season", "Last Seen Date", "Source URL", "Report",
    "Senior Caps", "player_id", "Stats Season", "Stats Competition",
    "Apps", "Goals", "Assists", "Clean Sheets",
]
# Optional check columns. If public_view carries them they are verified on
# every row and never written to the site.
FLAG_COLUMNS = ["PublicReady", "LikelyU16"]

# Stats are shown for completed seasons only. Add a season here once it has
# finished (A-League Women after the grand final, NPL after the finals).
COMPLETED_SEASONS = {"24/25", "25", "25/26", "26"}

STATUSES = {"Active", "Unknown", "Archived"}
MIN_AGE = 16          # build year minus YOB must be at least this
MAX_ROW_CHANGE = 40   # a bigger jump in row count than this stops the build

POSITION_GROUPS = {
    "GK": "GK",
    "DEF": "DEF", "CB": "DEF", "RB": "DEF", "LB": "DEF",
    "MID": "MID", "CM": "MID", "DM": "MID", "AM": "MID",
    "FWD": "FWD", "CF": "FWD", "ST": "FWD", "LW": "FWD", "RW": "FWD",
}
GROUP_NAMES = [("GK", "Goalkeepers"), ("DEF", "Defenders"),
               ("MID", "Midfielders"), ("FWD", "Forwards")]


def fail(message):
    sys.exit(f"\nSTOPPED, nothing written.\n{message}\n")


def ask(label, default="n"):
    value = input(f"{label} [{default}]: ").strip()
    return value or default


# ---------- read ----------

def download(url):
    """Fetch the published CSV. Certificate checking is never switched off."""
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            return response.read().decode("utf-8-sig")
    except OSError as error:
        if "CERTIFICATE_VERIFY_FAILED" not in str(error):
            fail(f"Could not download the published CSV: {error}\n"
                 "Check the internet connection and that the tab is still published.")
    # This Python has no certificate store of its own (common on a Mac).
    # curl uses the system store, so the download is still verified.
    result = subprocess.run(["curl", "-fsSL", "--max-time", "30", url],
                            capture_output=True)
    if result.returncode != 0:
        fail("Could not download the published CSV with curl: "
             + result.stderr.decode("utf-8", "replace").strip()
             + "\nCheck the internet connection and that the tab is still published.")
    return result.stdout.decode("utf-8-sig")


def read_csv(path):
    if path:
        text = open(path, encoding="utf-8-sig").read()
        origin = path
    else:
        url = os.environ.get("MM_CSV_URL", CSV_URL)
        if not url:
            fail("No CSV link set. Paste the published public_view link into "
                 "CSV_URL at the top of build-players.py, or pass --csv PATH.")
        ok = (url.startswith("https://docs.google.com/spreadsheets/d/e/")
              and "output=csv" in url and "single=true" in url and "gid=" in url)
        if not ok:
            fail("CSV_URL is not a single-tab published CSV link. It must be the "
                 "Publish to web link for the public_view tab, CSV format.")
        text = download(url)
        origin = "published CSV"
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        fail("The CSV is empty.")
    header = [h.strip() for h in rows[0]]
    while header and not header[-1]:
        header.pop()
    flags = [c for c in header[len(COLUMNS):]]
    if header[:len(COLUMNS)] != COLUMNS or any(f not in FLAG_COLUMNS for f in flags):
        fail("The header is not the public_view header, so this is not the "
             f"public_view tab.\nExpected: {COLUMNS}\nGot:      {header}")
    records = []
    for raw in rows[1:]:
        cells = [c.strip() for c in raw] + [""] * len(header)
        if not any(cells[:len(header)]):
            continue
        records.append(dict(zip(header, cells)))
    return records, flags, origin


# ---------- checks ----------

def whole(value):
    return int(value) if re.fullmatch(r"\d+", value or "") else None


def check(records, flags, year):
    """Return a list of failures. An empty list means every row may be published."""
    bad = []
    seen_ids, seen_names = {}, {}
    for n, r in enumerate(records, start=2):
        who = f"row {n} ({r['Name'] or 'no name'})"
        for col in ("Name", "Position", "Club", "Country", "YOB", "Player Status",
                    "Source URL", "Senior Caps", "player_id"):
            if not r[col]:
                bad.append(f"{who}: {col} is blank")
        yob = whole(r["YOB"])
        if yob is None or not 1970 <= yob <= year:
            bad.append(f"{who}: YOB '{r['YOB']}' is not a valid year")
        elif year - yob < MIN_AGE:
            bad.append(f"{who}: YOB {yob} is under the age floor of {MIN_AGE}")
        if not re.fullmatch(r"mm-[a-z0-9]+(-[a-z0-9]+)*", r["player_id"]):
            bad.append(f"{who}: player_id '{r['player_id']}' is not a valid id")
        if r["player_id"] in seen_ids:
            bad.append(f"{who}: player_id repeats row {seen_ids[r['player_id']]}")
        seen_ids[r["player_id"]] = n
        if r["Name"] in seen_names:
            bad.append(f"{who}: name repeats row {seen_names[r['Name']]}")
        seen_names[r["Name"]] = n
        if r["Player Status"] not in STATUSES:
            bad.append(f"{who}: status '{r['Player Status']}' is not recognised")
        for col in ("Source URL", "Report"):
            if r[col] and not re.match(r"https?://[^\s<>\"']+$", r[col]):
                bad.append(f"{who}: {col} is not a web link")
        if whole(r["Senior Caps"]) is None:
            bad.append(f"{who}: Senior Caps '{r['Senior Caps']}' is not a number")
        first = r["Position"].split(",")[0].strip().upper()
        if first not in POSITION_GROUPS:
            bad.append(f"{who}: position '{r['Position']}' has no position group")
        if r["Stats Season"]:
            if r["Stats Season"] not in COMPLETED_SEASONS:
                bad.append(f"{who}: stats season '{r['Stats Season']}' is not in "
                           "COMPLETED_SEASONS (current seasons are never shown)")
            if not r["Stats Competition"] or whole(r["Apps"]) is None:
                bad.append(f"{who}: stats season set without competition and apps")
        for col in ("Apps", "Goals", "Assists", "Clean Sheets"):
            if r[col] and whole(r[col]) is None:
                bad.append(f"{who}: {col} '{r[col]}' is not a number")
            if r[col] and not r["Stats Season"]:
                bad.append(f"{who}: {col} set with no stats season")
        if "PublicReady" in flags and r["PublicReady"].upper() != "TRUE":
            bad.append(f"{who}: PublicReady is '{r['PublicReady']}', not TRUE")
        if "LikelyU16" in flags and r["LikelyU16"].upper() not in ("FALSE", ""):
            bad.append(f"{who}: LikelyU16 is '{r['LikelyU16']}'")
    return bad


# ---------- shape ----------

def iso_date(value):
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", value or "")
    if not m:
        return ""
    try:
        return datetime.date(int(m[3]), int(m[1]), int(m[2])).isoformat()
    except ValueError:
        return ""


def clean_report(url):
    # Substack links carry share tracking after the "?"; the page does not need it.
    if "substack.com/" in url:
        return url.split("?")[0]
    return url


def shape(r):
    # "Club name (Competition)": the first bracket is the competition.
    # Dual registrations list two clubs; the first competition is used.
    found = re.findall(r"\(([^()]*)\)", r["Club"])
    competition = found[0] if found else ""
    club = re.sub(r"\s*\([^()]*\)", "", r["Club"]).strip()
    position = r["Position"].split(",")[0].strip().upper()
    stats = None
    if r["Stats Season"]:
        stats = {
            "season": r["Stats Season"],
            "competition": r["Stats Competition"],
            "apps": whole(r["Apps"]),
            "goals": whole(r["Goals"]),
            "assists": whole(r["Assists"]),
            "clean_sheets": whole(r["Clean Sheets"]),
        }
    return {
        "id": r["player_id"],
        "name": r["Name"],
        "position": position,
        "position_group": POSITION_GROUPS[position],
        "positions_listed": r["Position"],
        "club": club,
        "competition": competition,
        "country": r["Country"],
        "yob": whole(r["YOB"]),
        "status": r["Player Status"],
        "senior_caps": whole(r["Senior Caps"]),
        "last_seen_season": r["Last Seen Season"],
        "last_seen_date": iso_date(r["Last Seen Date"]),
        "source_url": r["Source URL"],
        "report_url": clean_report(r["Report"]),
        "stats": stats,
    }


# ---------- render ----------

def cell(cls, value, label=""):
    e = html.escape
    empty = value is None or value == ""
    attrs = f' class="{cls}{" e" if empty else ""}"'
    if label:
        attrs += f' data-l="{e(label)}"'
    return f"<td{attrs}>{'' if empty else e(str(value))}</td>"


def render_row(p):
    e = html.escape
    s = p["stats"] or {}
    name = e(p["name"])
    if p["status"] != "Active":
        name += f' <span class="status">{e(p["status"].lower())}</span>'
    title = ""
    if p["positions_listed"].upper() != p["position"]:
        title = f' title="{e(p["positions_listed"])}"'
    links = ""
    if p["report_url"]:
        links += f'<a class="rep" href="{e(p["report_url"])}">Report</a> '
    links += f'<a class="src" href="{e(p["source_url"])}" rel="nofollow noopener">Source</a>'
    season = ""
    if s:
        season = s["season"]
        if s["competition"] != p["competition"]:
            # Stats earned in a different competition from the current club's.
            season += f' {s["competition"]}'
    cells = [
        f'<th scope="row" class="n">{name}</th>',
        f'<td class="p"><span class="pill"{title}>{e(p["position"])}</span></td>',
        cell("c", p["club"]),
        cell("k", p["competition"]),
        cell("co", p["country"]),
        cell("y num", p["yob"], "Born"),
        cell("cap num", p["senior_caps"], "Caps"),
        cell("se", season),
        cell("ap num", s.get("apps"), "Apps"),
        cell("go num", s.get("goals"), "Goals"),
        cell("as num", s.get("assists"), "Assists"),
        cell("cs num", s.get("clean_sheets"), "Clean sheets"),
        f'<td class="l">{links}</td>',
    ]
    return (f'        <tr id="{e(p["id"])}" data-g="{p["position_group"]}" '
            f'data-s="{e(p["status"])}">' + "".join(cells) + "</tr>")


def options(values):
    e = html.escape
    return "".join(f'<option value="{e(str(v))}">{e(str(v))}</option>' for v in values)


def fill(page, name, content):
    pattern = re.compile(
        rf"(<!-- {name}:start -->).*?(<!-- {name}:end -->)", re.S)
    new, n = pattern.subn(lambda m: m[1] + content + m[2], page)
    if n < 1:
        fail(f"Marker '{name}' not found in index.html.")
    return new


def main():
    parser = argparse.ArgumentParser(description="Build the player table.")
    parser.add_argument("--csv")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--no-git", action="store_true")
    args = parser.parse_args()

    today = datetime.date.today()
    records, flags, origin = read_csv(args.csv)
    failures = check(records, flags, today.year)

    print(f"\nRead {len(records)} rows from {origin}.")
    if flags:
        print(f"Flag columns checked on every row: {', '.join(flags)}.")
    else:
        print("NOTE: public_view has no PublicReady or LikelyU16 column, so those "
              "flags were not checked.\n      The age floor, source and required "
              "field rules were. Add the two columns to close the gap.")
    if failures:
        shown = "\n".join("  " + f for f in failures[:40])
        more = f"\n  and {len(failures) - 40} more" if len(failures) > 40 else ""
        fail(f"{len(failures)} check failures:\n{shown}{more}")
    print("Privacy and data checks: 0 rows failed.")

    players = [shape(r) for r in records]
    players.sort(key=lambda p: (-p["senior_caps"], p["name"].lower()))

    old = []
    if os.path.exists(DATA):
        old = json.load(open(DATA, encoding="utf-8"))["players"]
    old_names = {p["id"]: p["name"] for p in old}
    new_names = {p["id"]: p["name"] for p in players}
    added = sorted(new_names[i] for i in new_names.keys() - old_names.keys())
    removed = sorted(old_names[i] for i in old_names.keys() - new_names.keys())
    if old and abs(len(players) - len(old)) > MAX_ROW_CHANGE:
        fail(f"Row count moved from {len(old)} to {len(players)}, more than "
             f"{MAX_ROW_CHANGE}. Check public_view, or raise MAX_ROW_CHANGE "
             "if the change is real.")

    count = len(players)
    page = open(PAGE, encoding="utf-8").read()
    new_page = fill(page, "players", "\n" + "\n".join(render_row(p) for p in players)
                    + "\n        ")
    new_page = fill(new_page, "competitions", options(
        sorted({p["competition"] for p in players if p["competition"]})))
    new_page = fill(new_page, "countries", options(
        sorted({p["country"] for p in players})))
    new_page, n_count = re.subn(
        r"(<!-- count -->)[\d,]*(<!-- /count -->)", rf"\g<1>{count:,}\g<2>", new_page)
    if n_count < 1:
        fail("No player count marker found in index.html.")

    if new_page.count("<tr id=") != count:
        fail("Rows written do not match rows read.")
    if "\u2014" in new_page:
        fail("An em dash reached the page. Fix it in the sheet or the template.")

    new_data = json.dumps({"count": count, "players": players},
                          ensure_ascii=False, indent=1) + "\n"
    changed = new_page != page or not os.path.exists(DATA) \
        or new_data != open(DATA, encoding="utf-8").read()
    # A hand edit to the page or this script (a new filter, a copy change) also
    # needs publishing, even when the player data is the same.
    tracked = ["index.html", "players.json", "sitemap.xml", "build-players.py"]
    pending = subprocess.run(["git", "status", "--porcelain", "--"] + tracked,
                             cwd=ROOT, capture_output=True, text=True).stdout.strip()
    if pending and not changed:
        print("\nPlayer data is unchanged, but the page or script has edits "
              "that are not published yet.")
        changed = True

    print(f"\nPlayers on the page: {count} (public_view rows: {len(records)}).")
    if old:
        print(f"Added: {len(added)}   Removed: {len(removed)}")
        for label, names in (("  + ", added), ("  - ", removed)):
            for name in names:
                print(label + name)
    if args.check:
        print("\nCheck only, nothing written.")
        return
    if not changed:
        print("\nNo change since the last build. Nothing written.")
        return

    sitemap = open(SITEMAP, encoding="utf-8").read()
    new_sitemap, n_map = re.subn(
        r"(<loc>https://www\.matildasmonitor\.com/</loc>\s*<lastmod>)\d{4}-\d{2}-\d{2}",
        rf"\g<1>{today.isoformat()}", sitemap)
    if n_map != 1:
        fail("Homepage entry not found in sitemap.xml.")

    open(PAGE, "w", encoding="utf-8").write(new_page)
    open(DATA, "w", encoding="utf-8").write(new_data)
    open(SITEMAP, "w", encoding="utf-8").write(new_sitemap)

    print("\nChanges:\n")
    subprocess.run(["git", "--no-pager", "diff", "--stat"], cwd=ROOT)
    if args.no_git:
        print("\nFiles written. Open index.html in a browser to review.")
        return
    if ask("\nCommit and push? (y/n)").lower() != "y":
        print("Left uncommitted. Review with: git diff   "
              "Undo with: git checkout -- index.html players.json sitemap.xml")
        return
    msg = f"Player table: {count} players"
    if added or removed:
        msg += f" (+{len(added)}, -{len(removed)})"
    subprocess.run(["git", "add"] + tracked, cwd=ROOT, check=True)
    subprocess.run(["git", "commit", "-q", "-m", msg], cwd=ROOT, check=True)
    subprocess.run(["git", "push"], cwd=ROOT, check=True)
    print("\nPushed. Live in a minute or two at https://www.matildasmonitor.com/")


if __name__ == "__main__":
    main()
