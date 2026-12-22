#!/usr/bin/env python3
"""
Build an XMLTV guide for TELUS NHL Centre Ice (1101-1115 SD / 1201-1215 HD)
from TV Passport's public listings pages.

  python3 build_epg.py --city vancouver --days 8 --out epg.xml.gz --plain epg.xml

Writes both a gzipped and a plain copy. Point your panel at whichever one it
accepts; the .xml is the fallback when a player mishandles gzip from a generic
host. Personal use. TV Passport is a TV Media Inc. property; be polite with
--delay.
"""

import argparse, gzip, re, sys, time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from xml.sax.saxutils import escape, quoteattr

BASE = "https://www.tvpassport.com/tv-listings/stations/x"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0 Safari/537.36"

# city -> (tz, label)
CITIES = {
    "vancouver": ("America/Los_Angeles", "Vancouver"),
    "calgary":   ("America/Denver",      "Calgary"),
    "edmonton":  ("America/Denver",      "Edmonton"),
}

# (tvg_id, display, channel_no, station_id, logo)  -- channel numbers identical in all 3 cities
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

# the "Extra" feeds are separate station records that reuse the 13 call sign
CHANNELS.append(("nhl.ci.hd.extra", "NHL Centre Ice Extra HD", 1215, "15405", "s102707"))
CHANNELS.append(("nhl.ci.sd.extra", "NHL Centre Ice Extra", 1115, "9162", "s53705"))

ITEM = re.compile(r'<div id="itemheader\d+"([^>]*)>')
ATTR = re.compile(r'data-([a-z0-9_]+)="([^"]*)"')
KEEP_NAMES = {"NHL Pregame", "NHL Postgame"}


def fetch(sid, day, tz):
    url = f"{BASE}/{sid}/{day}?tz={tz}"
    for attempt in range(3):
        try:
            req = Request(url, headers={"User-Agent": UA})
            with urlopen(req, timeout=30) as r:
                return r.read().decode("utf-8", "replace")
        except (HTTPError, URLError, TimeoutError) as e:
            if attempt == 2:
                print(f"  ! {sid} {day}: {e}", file=sys.stderr)
                return None
            time.sleep(2 * (attempt + 1))
    return None


def parse(html, tzname):
    tz = ZoneInfo(tzname)
    out = []
    for tag in ITEM.findall(html):
        a = dict(ATTR.findall(tag))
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
        is_game = a.get("data-league") == "NHL" or show in KEEP_NAMES
        title = f"{show}: {ep}" if ep else show
        if not title:
            continue
        desc = a.get("data-description", "").strip()
        loc = a.get("data-location", "").strip()
        if loc:
            desc = f"{desc} ({loc})" if desc else loc
        out.append({
            "start": start.astimezone(timezone.utc), "stop": stop.astimezone(timezone.utc),
            "title": title, "desc": desc, "live": a.get("data-live") == "1",
            "new": a.get("data-new_show") == "1", "game": is_game,
        })
    return out


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--city", default="vancouver", choices=CITIES)
    p.add_argument("--days", type=int, default=8)
    p.add_argument("--delay", type=float, default=1.2)
    p.add_argument("--out", default="epg.xml.gz", help="gzipped output path")
    p.add_argument("--plain", default="epg.xml", help="uncompressed output path; empty string to skip")
    p.add_argument("--fill", action="store_true", help="also emit the 'NHL Center Ice' filler blocks")
    args = p.parse_args()

    tzname, label = CITIES[args.city]
    today = datetime.now(ZoneInfo(tzname)).date()
    days = [(today + timedelta(d)).isoformat() for d in range(args.days)]

    programmes = {cid: [] for cid, *_ in CHANNELS}
    total = len(CHANNELS) * len(days)
    done = 0
    for cid, name, no, sid, logo in CHANNELS:
        for day in days:
            done += 1
            print(f"[{done}/{total}] {name} {day}", file=sys.stderr, end="\r")
            html = fetch(sid, day, tzname)
            if not html:
                continue
            for p_ in parse(html, tzname):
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

    print(f"{n} programmes across {len(CHANNELS)} channels ({label}) -> {', '.join(written)}")


if __name__ == "__main__":
    main()
