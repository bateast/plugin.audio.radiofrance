"""tools/probe_timeshift.py: measuring how far back the live stream rewinds."""
import datetime
import os
import subprocess
import sys
import unittest
from urllib.parse import urlparse

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import probe_timeshift as probe

STREAM = probe.DEFAULT_STREAM
NOW = 1795678550  # 07:35:50 UTC, as in the capture

MASTER = """#EXTM3U
#EXT-X-VERSION:3
#EXT-X-STREAM-INF:PROGRAM-ID=0,BANDWIDTH=280000,AVERAGE-BANDWIDTH=268000,CODECS="mp4a.40.2"
franceinter_hifi.m3u8?id=radiofrance&timeshift={ts}
#EXT-X-STREAM-INF:PROGRAM-ID=0,BANDWIDTH=107000,AVERAGE-BANDWIDTH=105500,CODECS="mp4a.40.2"
franceinter_lofi.m3u8?id=radiofrance&timeshift={ts}
"""


def variant(target, ts):
    """A media playlist of 7 segments of 4 s ending at `target` (epoch), segment urls root-absolute like the site's."""
    lines = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-MEDIA-SEQUENCE:665863", "#EXT-X-TARGETDURATION:4", "#EXT-X-START:TIME-OFFSET=0"]
    for k in range(7):
        t = target - 24 + 4 * k
        lines += ["#EXT-X-PROGRAM-DATE-TIME:" + datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                  "#EXTINF:4.000,", f"/accs3/franceinter/prod1transcoder2/franceinter_aac_hifi_4_{665863 + k}_{t}.ts?id=radiofrance&timeshift={ts}"]
    return "\n".join(lines) + "\n"


class FakeServer:
    """Serves `history` seconds of rewind; deeper requests are `mode`: "404", or "clamp" (served from the oldest audio)."""
    def __init__(self, history, mode="404", segment_status=200):
        self.history, self.mode, self.segment_status, self.requests = history, mode, segment_status, []

    def __call__(self, url, byte_range=False):
        self.requests.append(url)
        parts = urlparse(url)
        ts = int(parts.query.split("timeshift=-")[1]) if "timeshift=-" in parts.query else 0
        if parts.path.endswith(".ts"):
            return self.segment_status, b"\x47" * 1024
        if ts > self.history and self.mode == "404":
            return 404, b""
        served = min(ts, self.history)
        if parts.path.endswith("franceinter.m3u8"):
            return 200, MASTER.format(ts=-ts).encode()
        return 200, variant(NOW - served, -ts).encode()


class Parsing(unittest.TestCase):
    def test_master_lists_variants_lowest_bandwidth_first_as_absolute_urls(self):
        variants = probe.parse_master(MASTER.format(ts=-3510), "https://stream.radiofrance.fr/franceinter/franceinter.m3u8?id=radiofrance&timeshift=-3510")
        self.assertEqual([b for b, _ in variants], [107000, 280000])
        self.assertEqual(variants[0][1], "https://stream.radiofrance.fr/franceinter/franceinter_lofi.m3u8?id=radiofrance&timeshift=-3510")

    def test_variant_gives_times_and_the_first_segment(self):
        media = probe.parse_variant(variant(NOW - 3510, -3510), "https://stream.radiofrance.fr/franceinter/franceinter_lofi.m3u8")
        self.assertEqual(media["segments"], 7)
        self.assertEqual(media["last_time"], NOW - 3510)
        self.assertEqual(media["first_time"], NOW - 3510 - 24)
        self.assertTrue(media["first_segment"].startswith("https://stream.radiofrance.fr/accs3/franceinter/prod1transcoder2/franceinter_aac_hifi_4_665863_"))  # root-absolute resolved

    def test_garbage_is_not_a_playlist(self):
        self.assertIsNone(probe.parse_variant("#EXTM3U\n", "https://x/"))
        self.assertEqual(probe.parse_master("not a playlist", "https://x/"), [])


class Probing(unittest.TestCase):
    def test_reachable_depth_passes(self):
        result = probe.probe(STREAM, 3600, NOW, FakeServer(history=7200))
        self.assertTrue(result["ok"], result)

    def test_it_asks_the_way_the_web_player_does(self):
        server = FakeServer(history=7200)
        probe.probe(STREAM, 3600, NOW, server)
        self.assertEqual(server.requests[0], f"{STREAM}&timeshift=-3600")
        self.assertTrue(server.requests[-1].endswith(".ts?id=radiofrance&timeshift=-3600"))

    def test_a_refused_depth_fails_with_the_http_status(self):
        result = probe.probe(STREAM, 3 * 3600, NOW, FakeServer(history=3600))
        self.assertFalse(result["ok"])
        self.assertIn("404", result["why"])

    def test_a_server_that_clamps_instead_of_failing_is_caught(self):
        result = probe.probe(STREAM, 6 * 3600, NOW, FakeServer(history=3600, mode="clamp"))
        self.assertFalse(result["ok"])
        self.assertIn("clamped", result["why"])
        self.assertIn("60 min back", result["why"])

    def test_an_unreadable_segment_fails(self):
        result = probe.probe(STREAM, 3600, NOW, FakeServer(history=7200, segment_status=403))
        self.assertFalse(result["ok"])
        self.assertIn("segment: HTTP 403", result["why"])

    def test_deepest_stops_at_the_first_failure(self):
        results = [{"depth": 3600, "ok": True}, {"depth": 7200, "ok": True}, {"depth": 21600, "ok": False}, {"depth": 43200, "ok": True}]
        self.assertEqual(probe.deepest(results), 7200)
        self.assertEqual(probe.deepest([{"depth": 3600, "ok": False}]), 0)
        self.assertEqual(probe.deepest([]), 0)


class CommandLine(unittest.TestCase):
    def run_main(self, server, *argv):
        lines = []
        best = probe.main(list(argv), fetch=server, now=NOW, out=lines.append)
        return best, "\n".join(lines)

    def test_report_and_recommendation(self):
        best, text = self.run_main(FakeServer(history=3 * 3600, mode="clamp"), "--minutes", "60,120,180,360,1440")
        self.assertEqual(best, 180)
        self.assertIn("OK", text)
        self.assertIn("clamped", text)
        self.assertIn("Deepest depth that works: 180 minutes", text)
        self.assertIn("about 162", text)                 # a 10 % margin

    def test_nothing_works(self):
        best, text = self.run_main(FakeServer(history=0), "--minutes", "60")
        self.assertEqual(best, 0)
        self.assertIn("No depth worked", text)

    def test_the_stream_can_be_chosen(self):
        server = FakeServer(history=7200)
        self.run_main(server, "--stream", "https://stream.radiofrance.fr/fip/fip.m3u8?id=radiofrance", "--minutes", "60")
        self.assertTrue(server.requests[0].startswith("https://stream.radiofrance.fr/fip/fip.m3u8?id=radiofrance&timeshift=-3600"))

    def test_the_script_runs_as_a_program(self):
        result = subprocess.run([sys.executable, os.path.join(os.path.dirname(__file__), "..", "tools", "probe_timeshift.py"), "--help"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--minutes", result.stdout)


if __name__ == "__main__":
    unittest.main()
