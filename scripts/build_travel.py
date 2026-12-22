#!/usr/bin/env python3
"""
Builds data/travel.json for the homepage travel map.

Reads the travel Google Sheet (published as CSV), keeps only Jeff's past
trips (solo or together, not Janelle's solo trips), finds each place's
position once, and writes a small public file with:
  - one dot per place: display name + position rounded to ~10 km
  - totals: countries, continents, US states, places
Dates, notes, and other sheet columns are never written.

Usage:
  TRAVEL_CSV_URL=<published csv url> python3 scripts/build_travel.py
  python3 scripts/build_travel.py path/to/local.csv      (for testing)

Uses only the Python standard library.
"""
import csv
import io
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "travel.json"
CACHE = ROOT / "data" / "geocache.json"     # positions found so far, rounded like the published file
SEED = ROOT / "scripts" / "seed_coords.json"  # starter positions for known places

US_STATES = {
    "Alabama", "Alaska", "Arizona", "Arkansas", "California", "Colorado", "Connecticut", "Delaware",
    "Florida", "Georgia", "Hawaii", "Idaho", "Illinois", "Indiana", "Iowa", "Kansas", "Kentucky",
    "Louisiana", "Maine", "Maryland", "Massachusetts", "Michigan", "Minnesota", "Mississippi",
    "Missouri", "Montana", "Nebraska", "Nevada", "New Hampshire", "New Jersey", "New Mexico",
    "New York", "North Carolina", "North Dakota", "Ohio", "Oklahoma", "Oregon", "Pennsylvania",
    "Rhode Island", "South Carolina", "South Dakota", "Tennessee", "Texas", "Utah", "Vermont",
    "Virginia", "Washington", "West Virginia", "Wisconsin", "Wyoming",
}
USA = "United States of America"
USER_AGENT = "jpeters.me travel map (https://jpeters.me)"


def load_csv(src):
    if src and not src.startswith("http"):
        text = Path(src).read_text(encoding="utf-8")
    else:
        url = src or os.environ.get("TRAVEL_CSV_URL", "").strip()
        if not url:
            sys.exit("Set TRAVEL_CSV_URL to the sheet's published CSV link.")
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=60) as r:
            text = r.read().decode("utf-8")
    rows = list(csv.DictReader(io.StringIO(text)))
    return [{(k or "").strip(): (v or "").strip() for k, v in row.items()} for row in rows]


def parse_date(s):
    """Sheet dates are M/D/YYYY."""
    try:
        m, d, y = (int(p) for p in s.split("/"))
        return date(y, m, d)
    except (ValueError, AttributeError):
        return None


def is_jeffs(row):
    # Solo or together trips that include Jeff; Janelle's solo trips are skipped
    return "jeff" in row.get("Traveler", "").lower()


def is_past(row, today):
    # Never show upcoming trips. Data from the Apps Script marks them Upcoming=yes
    # (with no dates); with the published sheet, a future Start date means upcoming.
    if row.get("Upcoming", "").lower() == "yes":
        return False
    start = parse_date(row.get("Start", ""))
    return start is None or start <= today


def nominatim(query):
    url = "https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode(
        {"format": "json", "q": query, "limit": 1})
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.load(r)
        if data:
            return [float(data[0]["lat"]), float(data[0]["lon"])]
    except Exception as e:
        print(f"  lookup failed for {query!r}: {e}", file=sys.stderr)
    return None


def main():
    src = sys.argv[1] if len(sys.argv) > 1 else None
    rows = load_csv(src)
    today = date.today()
    seed = json.loads(SEED.read_text()) if SEED.exists() else {}
    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    cache_changed = False
    last_lookup = 0.0

    countries, continents, states = set(), set(), set()
    places = {}   # display name -> [lat, lon]
    missing = []

    for row in rows:
        city = row.get("Cities/Areas Visited", "")
        if not city or not is_jeffs(row) or not is_past(row, today):
            continue
        country = row.get("Country", "")
        state = row.get("State (USA only)", "")
        if country:
            countries.add(country)
        for c in row.get("Continent", "").split("/"):
            if c.strip():
                continents.add(c.strip())
        if state in US_STATES:
            states.add(state)

        name = f"{city}, {state}" if state else (f"{city}, {country}" if country else city)
        if name in places:
            continue

        # Position: sheet columns, then saved lookups, then starter table, then online lookup
        coords = None
        try:
            lat = float(row.get("Latitude") or row.get("Lat") or "x")
            lon = float(row.get("Longitude") or row.get("Lng") or row.get("Lon") or "x")
            coords = [lat, lon]
        except ValueError:
            pass
        key = f"{city}|{state}|{country}"
        coords = coords or cache.get(key) or seed.get(f"{city}-{state}") or seed.get(city)
        if not coords:
            for query in ([", ".join(p for p in (city, state, country) if p)]
                          + ([f"{city}, {country}"] if state else [])):
                wait = 1.1 - (time.time() - last_lookup)   # OpenStreetMap allows 1 lookup/second
                if wait > 0:
                    time.sleep(wait)
                coords = nominatim(query)
                last_lookup = time.time()
                if coords:
                    break
            if coords:
                coords = [round(coords[0], 1), round(coords[1], 1)]
                cache[key] = coords
                cache_changed = True
        if coords:
            places[name] = coords
        else:
            missing.append(name)

    out = {
        "counts": {
            "countries": len(countries),
            "continents": len(continents),
            "states": len(states),
            "places": len(places),
        },
        # rounded to 1 decimal (about 10 km); sorted so the file only changes when trips do
        "places": [{"n": n, "lat": round(c[0], 1), "lon": round(c[1], 1)}
                   for n, c in sorted(places.items())],
    }
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    if cache_changed:
        CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=0, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{len(places)} places, {len(countries)} countries, {len(continents)} continents, {len(states)} states")
    if missing:
        print("Couldn't place: " + "; ".join(missing), file=sys.stderr)


if __name__ == "__main__":
    main()
