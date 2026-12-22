#!/usr/bin/env python3
"""
Build an XMLTV guide for TELUS NHL Centre Ice (1101-1115 SD / 1201-1215 HD)
from TV Passport's public listings pages.

  python3 build_epg.py --city vancouver --days 8 --hd-only --out epg.xml.gz --plain epg.xml

Writes both a gzipped and a plain copy. Personal use. TV Passport is a TV Media
Inc. property; be polite with --delay.

Notes on the source markup:
  * Attribute names are camelCase (data-showName, data-listingID) and there are
    no spaces between attributes, so keys are lowercased before lookup.
  * The tz query value must keep its literal slash; a percent-encoded zone
    yields an empty grid with a 200 status.
  * The site renders grids in its own zone (geolocated), so the zone is read
    back out of the page rather than assumed.
  * Grids run 06:00 to 06:00, so duplicate listings are suppressed by id.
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
ATTR = re.compile(r'data-([A-Za-z0-9_]+)="([^"]*)"')
TZSEL = re.compile(r'<option value="([A-Za-z0-9/_+\-]+)"\s+selected')
KEEP_NAMES = {"nhl pregame", "nhl postgame"}

JAR = CookieJar()
OPENER = build_opener(HTTPCookieProcessor(JAR))
BYTES = 0
ERRORS = []
ROWS = 0
SAMPLE_DONE = False


def get(url, referer=None, tries=4):
    hdrs = dict(HEADERS)
    if referer:
        hdrs["Referer"] = referer
    for attempt in range(tries):
        try:
            with OPENER.open(Request(url, headers=hdrs), timeout=45) as r:
                return r.read().decode("utf-8", "replace")
        except (HTTPError, URLError, TimeoutError) as e:
            msg = f"HTTP {e.code} {e.reason}" if isinstance(e, HTTPError) else f"{type(e).__name__} {e}"
            if attempt == tries - 1:
                print(f"\n  ! {url}: {msg}", file=sys.stderr)
                ERRORS.append(f"{url} -> {msg}")
                return None
            time.sleep(3 * (attempt + 1))
    return None


def warmup():
    get(f"{SITE}/tv-listings", referer=f"{SITE}/")


def fetch(sid, day):
    global BYTES, SAMPLE_DONE
    url = f"{BASE}/{sid}/{day}?tz={SITE_TZ}"
    html = get(url, referer=f"{SITE}/tv-listings")
    if html:
        BYTES += len(html)
        if not SAMPLE_DONE:
            SAMPLE_DONE = True
            with open("sample.html", "w", encoding="utf-8") as f:
                f.write(html[:300000])
    return html


def page_tz(html):
    m = TZSEL.search(html)
    if m:
        try:
            ZoneInfo(m.group(1))
            return m.group(1)
        except Exception:
            pass
    return SITE_TZ


def parse(html):
    global ROWS
    tz = ZoneInfo(page_tz(html))
    out = []
    for tag in ITEM.findall(html):
        ROWS += 1
        a = {k.lower(): v for k, v in ATTR.findall(tag)}
        st, dur = a.get("data-st"), a.get("data-duration")
        if not st or not dur:
            continue
        try:
            start = datetime.strptime(st, "%Y-%m-%d %H:%M:%S").replace(tzinfo=tz)
            stop = start + timedelta(minutes=int(dur))
        except ValueError:
            continue
        show = a.get("data-showname", "").strip()
        ep = a.get("data-episodetitle", "").strip()
        is_game = a.get("data-league") == "NHL" or show.lower() in KEEP_NAMES
        title = f"{show}: {ep}" if ep else show
        if not title:
            continue
        desc = a.get("data-description", "").strip()
        loc = a.get("data-location", "").strip()
        if loc:
            desc = f"{desc} ({loc})" if desc else loc
        out.append({
            "id": a.get("data-listingid", ""),
            "start": start.astimezone(timezone.utc), "stop": stop.astimezone(timezone.utc),
            "title": title, "desc": desc, "live": a.get("data-live") == "1",
            "new": a.get("data-new_show") == "1", "game": is_game,
        })
    return out


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--city", default="vancouver", choices=CITIES)
    p.add_argument("--days", type=int, default=8)
    p.add_argument("--delay", type=float, default=1.5)
    p.add_argument("--out", default="epg.xml.gz")
    p.add_argument("--plain", default="epg.xml")
    p.add_argument("--fill", action="store_true")
    p.add_argument("--hd-only", action="store_true")
    args = p.parse_args()

    tzname, label = CITIES[args.city]
    if args.hd_only:
        CHANNELS[:] = [c for c in CHANNELS if c[0].startswith("nhl.ci.hd")]

    today = datetime.now(ZoneInfo(SITE_TZ)).date()
    days = [(today + timedelta(d)).isoformat() for d in range(args.days)]

    warmup()

    programmes = {cid: [] for cid, *_ in CHANNELS}
    seen = set()
    total = len(CHANNELS) * len(days)
    done = 0
    for cid, name, no, sid, logo in CHANNELS:
        for day in days:
            done += 1
            print(f"[{done}/{total}] {name} {day}", file=sys.stderr, end="\r")
            html = fetch(sid, day)
            if not html:
                continue
            for p_ in parse(html):
                if p_["id"] and (cid, p_["id"]) in seen:
                    continue
                if p_["id"]:
                    seen.add((cid, p_["id"]))
                if not p_["game"] and not args.fill:
                    continue
                p_["channel"] = cid
                programmes[cid].append(p_)
            time.sleep(args.delay)
    print(file=sys.stderr)

    fmt = lambda d: d.strftime("%Y%m%d%H%M%S +0000")
    buf = ['<?xml version="1.0" encoding="UTF-8"?>',
           f'<tv date={quoteattr(datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S +0000"))} '
           f'source-info-url="https://www.tvpassport.com/">']
    for cid, name, no, sid, logo in CHANNELS:
        buf.append(f'  <channel id="{cid}"><display-name>{escape(name)}</display-name>'
                   f'<display-name>{escape(name)} [{no}]</display-name>'
                   f'<icon src="https://cdn.tvpassport.com/image/station/240x135/v2/{logo}_h15_ad.png"/></channel>')
    n = 0
    for cid, name, no, sid, logo in CHANNELS:
        for p_ in sorted(programmes[cid], key=lambda x: x["start"]):
            flags = ("<live/>" if p_["live"] else "") + ("<new/>" if p_["new"] else "")
            buf.append(
                f'  <programme start="{fmt(p_["start"])}" stop="{fmt(p_["stop"])}" channel="{cid}">'
                f'<title>{escape(p_["title"])}</title>'
                + (f'<desc>{escape(p_["desc"])}</desc>' if p_["desc"] else "")
                + flags + '</programme>')
            n += 1
    buf.append("</tv>")
    xml = "\n".join(buf) + "\n"

    with gzip.open(args.out, "wt", encoding="utf-8") as f:
        f.write(xml)
    written = [args.out]
    if args.plain:
        with open(args.plain, "w", encoding="utf-8") as f:
            f.write(xml)
        written.append(args.plain)

    with open("run_stats.txt", "w", encoding="utf-8") as f:
        f.write(f"programmes={n} rows={ROWS} channels={len(CHANNELS)} "
                f"bytes={BYTES} errors={len(ERRORS)}\n")
        for e in ERRORS[:20]:
            f.write(e + "\n")

    print(f"{n} programmes from {ROWS} rows across {len(CHANNELS)} channels ({label}), "
          f"{BYTES} bytes fetched, {len(ERRORS)} errors -> {', '.join(written)}")


if __name__ == "__main__":
    main()
