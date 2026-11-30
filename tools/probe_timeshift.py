#!/usr/bin/env python3
"""How far back does a Radio France live stream rewind? (Run it on any machine with Internet access.)

    python3 tools/probe_timeshift.py [--stream URL] [--minutes 60,120,360,...]

For each depth it asks for the stream with `&timeshift=-<seconds>` the way the web player does, then checks
that the playlist really sits at "now minus that depth" (a server may silently serve the oldest audio it has
instead of failing) and that its first audio segment can be fetched. The deepest depth that passes is what
"Replay depth" in the add-on's settings can safely be set to (leave a margin): it is how far back a programme
that is not published as a podcast (yet, or ever: music programming) can still be played from its start.
"""
import argparse
import datetime
import os
import re
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import urljoin

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import utils  # noqa: E402  (timeshift_url, the headers the web player sends)

DEFAULT_STREAM = "https://stream.radiofrance.fr/franceinter/franceinter.m3u8?id=radiofrance"
DEFAULT_MINUTES = (60, 120, 180, 360, 720, 1440, 2880, 10080)
TOLERANCE = 120  # seconds: how far the served audio may be from the depth asked for


def parse_master(text, base_url):
    """[(bandwidth, absolute url)] of the variants of a master playlist, lowest bandwidth first."""
    variants, bandwidth = [], None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#EXT-X-STREAM-INF:"):
            match = re.search(r"\bBANDWIDTH=(\d+)", line)
            bandwidth = int(match.group(1)) if match else 0
        elif line and not line.startswith("#") and bandwidth is not None:
            variants.append((bandwidth, urljoin(base_url, line)))
            bandwidth = None
    return sorted(variants)


def _utc(text):
    return datetime.datetime.fromisoformat(text.strip().replace("Z", "+00:00")).timestamp()


def parse_variant(text, base_url):
    """{"first_segment": url, "first_time": epoch, "last_time": epoch, "segments": n} of a media playlist."""
    times, segments, pending = [], [], None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#EXT-X-PROGRAM-DATE-TIME:"):
            pending = _utc(line.split(":", 1)[1])
        elif line and not line.startswith("#"):
            segments.append(urljoin(base_url, line))
            times.append(pending)
            pending = None
    known = [t for t in times if t is not None]
    if not segments or not known:
        return None
    return {"first_segment": segments[0], "first_time": known[0], "last_time": known[-1], "segments": len(segments)}


def probe(stream, depth_seconds, now, fetch):
    """Result for one depth. `fetch(url, byte_range=False)` returns (status, body bytes)."""
    url = utils.timeshift_url(stream, -depth_seconds)
    status, body = fetch(url)
    if status != 200:
        return {"depth": depth_seconds, "ok": False, "why": f"master playlist: HTTP {status}"}
    variants = parse_master(body.decode("utf-8", "replace"), url)
    if not variants:
        return {"depth": depth_seconds, "ok": False, "why": "no variant in the master playlist"}
    status, body = fetch(variants[0][1])
    if status != 200:
        return {"depth": depth_seconds, "ok": False, "why": f"media playlist: HTTP {status}"}
    media = parse_variant(body.decode("utf-8", "replace"), variants[0][1])
    if media is None:
        return {"depth": depth_seconds, "ok": False, "why": "media playlist without dated segments"}
    gap = media["last_time"] - (now - depth_seconds)
    if abs(gap) > TOLERANCE:
        served = int(now - media["last_time"])
        return {"depth": depth_seconds, "ok": False, "why": f"served audio is {served // 60} min back, not {depth_seconds // 60} (clamped)"}
    status, data = fetch(media["first_segment"], byte_range=True)
    if status not in (200, 206) or not data:
        return {"depth": depth_seconds, "ok": False, "why": f"audio segment: HTTP {status}"}
    return {"depth": depth_seconds, "ok": True, "why": f"playlist {round(gap):+d} s from the target, segment {len(data)} bytes read"}


def deepest(results):
    """Largest depth such that it and every smaller one passed (0 if even the smallest failed)."""
    best = 0
    for result in sorted(results, key=lambda r: r["depth"]):
        if not result["ok"]:
            break
        best = result["depth"]
    return best


def http_fetch(url, byte_range=False, timeout=15):
    headers = dict(utils.SITE_HEADERS, **{"User-Agent": utils.USER_AGENT})
    if byte_range:
        headers["Range"] = "bytes=0-1023"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as e:
        return e.code, b""
    except OSError as e:
        return 0, str(e).encode()


def main(argv=None, fetch=http_fetch, now=None, out=print):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--stream", default=DEFAULT_STREAM, help="master playlist of the live stream (default: France Inter)")
    parser.add_argument("--minutes", default=",".join(map(str, DEFAULT_MINUTES)), help="depths to try, in minutes, comma separated")
    args = parser.parse_args(argv)
    now = time.time() if now is None else now
    results = []
    out(f"stream: {args.stream}")
    for minutes in sorted({int(m) for m in args.minutes.split(",") if m.strip()}):
        result = probe(args.stream, minutes * 60, now, fetch)
        results.append(result)
        out(f"  {minutes:>6} min ({minutes / 60:5.1f} h)  {'OK  ' if result['ok'] else 'FAIL'}  {result['why']}")
    best = deepest(results) // 60
    if best:
        out(f"\nDeepest depth that works: {best} minutes. In the add-on settings, set the replay depth to about {int(best * 0.9)}.")
    else:
        out("\nNo depth worked: the stream may not be rewindable from here, or the address is wrong.")
    return best


if __name__ == "__main__":
    main()
