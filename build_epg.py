#!/usr/bin/env python3
"""
Build an XMLTV guide for TELUS NHL Centre Ice (1201-1215 HD) from TV Passport's
public listings pages.

  python3 build_epg.py --city vancouver --out epg.xml.gz --plain epg.xml

Writes both a gzipped and a plain copy. Personal use. TV Passport is a TV Media
Inc. property; be polite with --delay.

Notes on the source markup:
  * Attribute names are camelCase (data-showName, data-listingID) and there are
    no spaces between attributes, so keys are lowercased before lookup.
  * The tz query value must keep its literal slash; a percent-encoded zone
    yields an empty grid with a 200 status.
  * The site renders grids in its own zone (geolocated), so the zone is read
    back out of the page rather than assumed.
  * Station URLs redirect to a canonical slug and drop the date, so the
    canonical base is learned from the first response and reused for later days.
  * Day grids overlap, so duplicate listings are suppressed by listing id.
"""

import argparse, gzip, re, sys, time
from datetime import datetime, timedelta, timezone
from http.cookiejar import CookieJar
from urllib.request import Request, build_opener, HTTPCookieProcessor
from urllib.error import HTTPError, URLError
from xml.sax.saxutils import escape, quoteattr
from zoneinfo import ZoneInfo

SITE = "https://www.tvpassport.com"
BASE = f"{SITE}/tv-listings/stations/x"
SITE_TZ = "America/New_York"

HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
    "Accept": ("text/html,application/xhtml+xml,application/xml;q=0.9,"
               "image/avif,image/webp,*/*;q=0.8"),
    "Accept-Language": "en-CA,en;q=0.9,en-US;q=0.8",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "same-origin",
    "Sec-Fetch-User": "?1",
}

CITIES = {
    "vancouver": ("America/Los_Angeles", "Vancouver"),
    "calgary":   ("America/Denver",      "Calgary"),
    "edmonton":  ("America/Denver",      "Edmonton"),
}

CHANNELS = []
for _n, _sid, _logo in [
    (1,"15376","s55596"), (2,"15384","s66112"), (3,"15386","s72810"), (4,"15388","s72824"),
    (5,"15390","s72825"), (6,"15391","s72826"), (7,"15394","s72827"), (8,"15396","s72828"),
    (9,"15398","s72829"), (10,"15378","s102712"), (11,"15380","s102711"), (12,"15402","s102708"),
    (13,"15382","s102707"), (14,"16836","s102710"),
]:
    CHANNELS.append((f"nhl.ci.hd.{_n}", f"NHL Centre Ice {_n} HD", 1200 + _n, _sid, _logo))
for _n, _sid, _logo in [
    (1,"15375","s26197"), (2,"15383","s26198"), (3,"15385","s26199"), (4,"15387","s26200"),
    (5,"15389","s26201"), (6,"15392","s26202"), (7,"15393","s26203"), (8,"15395","s26204"),
    (9,"15397","s29093"), (10,"15377","s31250"), (11,"15379","s53701"), (12,"15401","s53704"),
    (13,"15381","s53705"), (14,"16798","s53708"),
]:
    CHANNELS.append((f"nhl.ci.sd.{_n}", f"NHL Centre Ice {_n}", 1100 + _n, _sid, _logo))
CHANNELS.append(("nhl.ci.hd.extra", "NHL Centre Ice Extra HD", 1215, "15405", "s102707"))
CHANNELS.append(("nhl.ci.sd.extra", "NHL Centre Ice Extra", 1115, "9162", "s53705"))

ITEM = re.compile(r'<div\b[^>]*\bid="itemheader\d+"[^>]*>')
ATTR = re.compile(r'(data-[A-Za-z0-9_]+)="([^"]*)"')
TZSEL = re.compile(r'<option value="([A-Za-z0-9/_+\-]+)"\s+selected')
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
KEEP_NAMES = {"nhl pregame", "nhl postgame"}

JAR = CookieJar()
OPENER = build_opener(HTTPCookieProcessor(JAR))
CANON = {}


def get(url, referer=None, tries=3, want_url=False):
    hdrs = dict(HEADERS)
    if referer:
        hdrs["Referer"] = referer
    for attempt in range(tries):
        try:
            with OPENER.open(Request(url, headers=hdrs), timeout=45) as r:
                body = r.read().decode("utf-8", "replace")
                return (body, r.geturl()) if want_url else body
        except (HTTPError, URLError, TimeoutError) as e:
            if attempt == tries - 1:
                print(f"\n  ! {url}: {e}", file=sys.stderr)
                return None
            time.sleep(3 * (attempt + 1))
    return None


def warmup():
    get(f"{SITE}/tv-listings", referer=f"{SITE}/")


def slugify(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower().replace("centre", "center")).strip("-")


def fetch(sid, name, day):
    base = CANON.get(sid)
    url = (f"{base}/{day}?tz={SITE_TZ}" if base
           else f"{SITE}/tv-listings/stations/{slugify(name)}/{sid}/{day}?tz={SITE_TZ}")
    got = get(url, referer=f"{SITE}/tv-listings", want_url=True)
    if not got:
        return None
    body, final = got
    if sid not in CANON:
        final = final.split("
