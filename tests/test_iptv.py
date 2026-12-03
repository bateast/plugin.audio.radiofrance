"""M3U / XMLTV for IPTV Simple, the replay entry point, the service, and the settings / strings that go with them."""
import datetime
import json
import os
import re
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from unittest import mock
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))
import kodi_stubs

kodi_stubs.install()

import default
import iptv
import utils

default.addon_handle = 1
ROOT = os.path.join(os.path.dirname(__file__), "..")
UTC = datetime.timezone.utc


def ts(year, month, day, hour=0, minute=0, second=0):
    return int(datetime.datetime(year, month, day, hour, minute, second, tzinfo=UTC).timestamp())


NOW = ts(2026, 11, 26, 13, 6)  # 14:06 in Paris


def entry(start, title, audio=True, player=None, duration=1800, text="", image="img"):
    return {"startTimeUnix": start, "label": "x", "titleProps": {"title": title, "text": text, "href": "/x"}, "playerId": player or f"player-{start}",
            "hasManifestationAudio": audio, "manifestation": {"duration": duration} if audio else None, "visual": {"id": image, "width": 3000, "height": 3000}}


def grid(*entries):
    return {"content": {"__typename": "PageTemplate", "programs": list(entries)}}


CHANNEL = {"id": "franceinter.radiofrance", "name": "France Inter", "logo": "https://logo/inter", "href": "/franceinter",
           "lookup": "https://www.radiofrance.fr/transistor/live/1", "grid": True}


class ParisTime(unittest.TestCase):
    def test_winter_and_summer_offsets(self):
        self.assertEqual(iptv.paris_utc_offset(ts(2026, 11, 26, 12)), 3600)
        self.assertEqual(iptv.paris_utc_offset(ts(2026, 7, 1, 12)), 7200)
        self.assertEqual(iptv.paris_utc_offset(ts(2026, 1, 15)), 3600)

    def test_switch_dates_are_the_last_sundays_at_01_utc(self):
        self.assertEqual(iptv.paris_utc_offset(ts(2026, 3, 29, 0, 59)), 3600)
        self.assertEqual(iptv.paris_utc_offset(ts(2026, 3, 29, 1, 0)), 7200)
        self.assertEqual(iptv.paris_utc_offset(ts(2026, 10, 25, 0, 59)), 7200)
        self.assertEqual(iptv.paris_utc_offset(ts(2026, 10, 25, 1, 0)), 3600)

    def test_the_paris_date_is_not_the_utc_date_late_in_the_evening(self):
        self.assertEqual(iptv.paris_date(ts(2026, 11, 26, 23, 30)), datetime.date(2026, 11, 27))
        self.assertEqual(iptv.paris_date(ts(2026, 6, 30, 22, 30)), datetime.date(2026, 7, 1))

    def test_xmltv_time_is_utc(self):
        self.assertEqual(iptv.xmltv_time(ts(2026, 11, 26, 9, 5, 50)), "20261126090550 +0000")


class Channels(unittest.TestCase):
    PAGE = {"content": {"highlights": [{"items": [
        {"__typename": "Brand", "id": "1", "brand": "franceinter", "titleProps": {"title": "France Inter", "href": "/franceinter"}, "visual": {"id": "v1", "width": 1400, "height": 1400}},
        {"__typename": "Brand", "id": "56", "brand": "francebleu", "titleProps": {"title": "ICI", "href": "/france-bleu"}},
        {"__typename": "Brand", "id": "1102", "brand": "monpetitfranceinter", "titleProps": {"title": "Mon petit France Inter", "href": "/podcasts/enfants"}},
        {"__typename": "Brand", "id": "1", "brand": "franceinter"},               # the same radio again (no title): not a second channel
        {"__typename": "Expression", "id": "e", "brand": "franceinter"}]}]}}

    def test_one_channel_per_radio_with_the_site_names(self):
        channels = iptv.channels_from_page(self.PAGE)
        self.assertEqual([(c["id"], c["name"]) for c in channels],
                         [("franceinter.radiofrance", "France Inter"), ("francebleu.radiofrance", "ICI"), ("monpetitfranceinter.radiofrance", "Mon petit France Inter")])

    def test_stream_lookup_and_logo(self):
        first = iptv.channels_from_page(self.PAGE)[0]
        self.assertEqual(first["lookup"], "https://www.radiofrance.fr/transistor/live/1")
        self.assertTrue(first["logo"].endswith("/pikapi/images/v1/200x200"))

    def test_only_station_pages_have_a_grid(self):
        self.assertEqual([c["grid"] for c in iptv.channels_from_page(self.PAGE)], [True, True, False])
        self.assertEqual(iptv.channels_from_page(self.PAGE)[1]["href"], "/france-bleu")  # the site path, not the slug


class Guide(unittest.TestCase):
    def test_grid_url(self):
        self.assertEqual(iptv.grid_url("/franceinter", datetime.date(2026, 11, 5)), "https://www.radiofrance.fr/franceinter/grille-programmes/__data.json?date=05-11-2026")
        self.assertEqual(iptv.grid_url("/franceinter"), "https://www.radiofrance.fr/franceinter/grille-programmes/__data.json")

    def test_programmes_are_read_from_the_grid(self):
        (p,) = iptv.programmes_from_grid(grid(entry(1000, "  Le 7/9  ", text="La grande matinale : Le 7/9 du jeudi", player="abc", duration=7180)))
        self.assertEqual((p["start"], p["title"], p["subtitle"], p["player"], p["audio"], p["duration"]), (1000, "Le 7/9", "La grande matinale : Le 7/9 du jeudi", "abc", True, 7180))
        self.assertTrue(p["image"].endswith("/img/200x200"))

    def test_unusable_entries_are_skipped(self):
        page = grid(entry(1000, "ok"), {"startTimeUnix": None, "titleProps": {"title": "no start"}}, entry(2000, "  "), "junk")
        self.assertEqual([p["title"] for p in iptv.programmes_from_grid(page)], ["ok"])
        self.assertEqual(iptv.programmes_from_grid({}), [])

    def test_timeline_has_no_gaps_and_no_duplicates(self):
        a = iptv.programmes_from_grid(grid(entry(1000, "A", duration=900), entry(4600, "B")))
        b = iptv.programmes_from_grid(grid(entry(4600, "B again"), entry(9000, "C", duration=1200)))
        items = iptv.timeline([a, b])
        self.assertEqual([(i["title"], i["start"], i["stop"]) for i in items], [("A", 1000, 4600), ("B", 4600, 9000), ("C", 9000, 10200)])

    def test_a_missing_day_does_not_stretch_a_programme_over_it(self):
        items = iptv.timeline([iptv.programmes_from_grid(grid(entry(0, "A", duration=1800))), iptv.programmes_from_grid(grid(entry(3 * 86400, "B", audio=False)))])  # no audio: no duration known
        self.assertEqual(items[0]["stop"], 1800)          # its own length, not 3 days
        self.assertEqual(items[1]["stop"], 3 * 86400 + iptv.LAST_PROGRAMME)  # no duration known: one hour

    def test_catchup_rules(self):
        make = lambda **k: dict(iptv.programmes_from_grid(grid(entry(**k)))[0])
        past_audio = make(start=NOW - 86400, title="p", audio=True)
        recent_no_audio = make(start=NOW - 1500, title="p", audio=False)
        old_no_audio = make(start=NOW - 7200, title="p", audio=False)
        future = make(start=NOW + 600, title="p", audio=True)
        self.assertIsNotNone(iptv.catchup_id(CHANNEL, past_audio, NOW))
        self.assertIsNotNone(iptv.catchup_id(CHANNEL, recent_no_audio, NOW))   # still within the stream's timeshift
        self.assertIsNone(iptv.catchup_id(CHANNEL, old_no_audio, NOW))          # not published, too old to rewind
        self.assertIsNone(iptv.catchup_id(CHANNEL, future, NOW))

    def test_catchup_id_is_the_replay_plugin_url(self):
        p = iptv.programmes_from_grid(grid(entry(NOW - 3600, "p", player="the-player-id")))[0]
        url = iptv.catchup_id(CHANNEL, p, NOW)
        self.assertTrue(url.startswith("plugin://plugin.audio.radiofrance/?"))
        query = parse_qs(urlparse(url).query)
        self.assertEqual((query["mode"], query["player"], query["start"], query["url"]),
                         (["replay"], ["the-player-id"], [str(NOW - 3600)], [CHANNEL["lookup"]]))


class Escaping(unittest.TestCase):
    def test_same_as_the_standard_library(self):
        from xml.sax import saxutils
        for text in ('plain', 'a & b', '<tag> "quoted" \'single\'', 'x=1&y=2&amp;z', 'line\nbreak\ttab', 'é à ü — « »'):
            self.assertEqual(iptv.escape(text), saxutils.escape(text))
            self.assertEqual(ET.fromstring(f"<a v={iptv.quoteattr(text)}/>").get("v"), ET.fromstring(f"<a v={saxutils.quoteattr(text)}/>").get("v"))


class Files(unittest.TestCase):
    def build(self):
        items = iptv.timeline([iptv.programmes_from_grid(grid(
            entry(NOW - 3600, "Les \"Matins\" & <co>", text="Épisode d'hier", audio=True),
            entry(NOW - 1800, "En cours", audio=False),
            entry(NOW + 1800, "Plus tard", audio=False)))])
        return iptv.xmltv([CHANNEL], {CHANNEL["id"]: items}, NOW)

    def test_xmltv_is_well_formed_even_with_special_characters(self):
        root = ET.fromstring(self.build().encode("utf-8"))
        self.assertEqual(root.tag, "tv")
        self.assertEqual(root.find("channel/display-name").text, "France Inter")
        titles = [p.find("title").text for p in root.findall("programme")]
        self.assertEqual(titles, ['Les "Matins" & <co>', "En cours", "Plus tard"])

    def test_programme_times_and_catchup_ids(self):
        root = ET.fromstring(self.build().encode("utf-8"))
        first, current, later = root.findall("programme")
        self.assertEqual(first.get("start"), iptv.xmltv_time(NOW - 3600))
        self.assertEqual(first.get("stop"), current.get("start"))                    # no gap
        self.assertTrue(first.get("catchup-id").startswith("plugin://plugin.audio.radiofrance/?mode=replay"))
        self.assertTrue(current.get("catchup-id"))                                   # on air: replay from its start
        self.assertIsNone(later.get("catchup-id"))                                   # not started
        self.assertEqual(first.find("sub-title").text, "Épisode d'hier")
        self.assertEqual(first.find("icon").get("src").endswith("/200x200"), True)

    def test_catchup_id_survives_xml_escaping(self):
        root = ET.fromstring(self.build().encode("utf-8"))
        url = root.findall("programme")[0].get("catchup-id")
        self.assertIn("&start=", url)                                                # '&' back after parsing
        self.assertEqual(parse_qs(urlparse(url).query)["mode"], ["replay"])

    def test_m3u(self):
        channels = [dict(CHANNEL), dict(CHANNEL, id="x.radiofrance", name='Radio "X"', logo=None, lookup="https://www.radiofrance.fr/transistor/live/9")]
        lines = iptv.m3u(channels).splitlines()
        self.assertEqual(lines[0], "#EXTM3U")
        self.assertIn('tvg-id="franceinter.radiofrance"', lines[1])
        self.assertIn('radio="true"', lines[1])
        self.assertIn('catchup="vod"', lines[1])
        self.assertTrue(lines[1].endswith(",France Inter"))
        self.assertEqual(parse_qs(urlparse(lines[2]).query), {"mode": ["brand"], "url": [CHANNEL["lookup"]]})
        self.assertIn("tvg-name=\"Radio 'X'\"", lines[3])                            # a quote cannot be inside an attribute
        self.assertNotIn("tvg-logo", lines[3])                                       # no logo: no empty attribute


class Update(unittest.TestCase):
    HOME = {"content": {"highlights": [{"items": [
        {"__typename": "Brand", "id": "1", "brand": "franceinter", "titleProps": {"title": "France Inter", "href": "/franceinter"}},
        {"__typename": "Brand", "id": "1102", "brand": "monpetitfranceinter", "titleProps": {"title": "Mon petit", "href": "/podcasts/enfants"}}]}]}}

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.requested = []

    def fetch(self, fail=()):
        today = iptv.paris_date(NOW)
        def fetch_page(url, day):
            self.requested.append((url, day))
            if url.endswith("/__data.json") and "grille" not in url:
                return self.HOME
            if day in fail:
                raise OSError("503")
            start = ts(2026, 11, 26, 4) if day in (None, today) else ts(day.year, day.month, day.day, 4)
            return grid(entry(start, f"Le 5/7 ({day})", duration=3600), entry(start + 7200, "Le 7/9"))
        return fetch_page

    def test_writes_both_files_for_the_radios_that_have_a_grid(self):
        report = iptv.update(self.dir, self.fetch(), NOW, days_back=2, days_forward=1)
        self.assertEqual((report["channels"], report["errors"]), (2, []))
        self.assertTrue(os.path.exists(report["m3u"]) and os.path.exists(report["xmltv"]))
        self.assertEqual(set(report["replayable"]), {"published", "stream"})
        self.assertGreater(report["replayable"]["published"], 0)
        grids = [u for u, _ in self.requested if "grille" in u]
        self.assertTrue(all("/franceinter/" in u for u in grids))                    # not for /podcasts/enfants
        self.assertEqual(len(grids), 4 + 1)                                          # 2 back + today + 1 ahead, + the site's "today"
        self.assertIn("date=24-11-2026", " ".join(grids))
        self.assertIn("date=27-11-2026", " ".join(grids))
        root = ET.parse(report["xmltv"]).getroot()
        self.assertEqual(len(root.findall("channel")), 2)
        self.assertGreater(len(root.findall("programme")), 6)

    def test_a_failing_day_costs_only_that_day(self):
        failing = iptv.paris_date(NOW) + datetime.timedelta(days=1)
        report = iptv.update(self.dir, self.fetch(fail=(failing,)), NOW, days_back=1, days_forward=1)
        self.assertEqual(len(report["errors"]), 1)
        self.assertIn("2026-11-27", report["errors"][0])
        self.assertGreater(report["programmes"], 0)

    def test_offline_keeps_the_previous_guide(self):
        iptv.update(self.dir, self.fetch(), NOW)
        before = open(os.path.join(self.dir, iptv.XMLTV_NAME)).read()
        today = iptv.paris_date(NOW)
        everything = [None] + [today + datetime.timedelta(days=d) for d in range(-10, 10)]
        report = iptv.update(self.dir, self.fetch(fail=everything), NOW)
        self.assertEqual((report["programmes"], report["kept_previous_guide"]), (0, True))
        self.assertEqual(open(os.path.join(self.dir, iptv.XMLTV_NAME)).read(), before)
        self.assertGreater(len(report["errors"]), 0)

    def test_home_page_failure_writes_nothing(self):
        def broken(url, day):
            raise OSError("down")
        with self.assertRaises(OSError):
            iptv.update(self.dir, broken, NOW)
        self.assertEqual(os.listdir(self.dir), [])

    def test_no_half_written_files_are_left(self):
        iptv.update(self.dir, self.fetch(), NOW)
        self.assertFalse([n for n in os.listdir(self.dir) if n.endswith(".tmp")])


class Replay(unittest.TestCase):
    def setUp(self):
        self.state = kodi_stubs.install()
        utils._live_cache.clear()
        self.addCleanup(utils._live_cache.clear)
        self.stream = "https://stream.radiofrance.fr/franceinter/franceinter.m3u8?id=radiofrance"
        self.args = lambda age, **extra: dict({"mode": ["replay"], "player": ["pid"], "start": [str(int(default.time.time()) - age)],
                                               "url": ["https://www.radiofrance.fr/transistor/live/1"]}, **extra)

    def test_published_audio_is_played(self):
        answer = {"sources": [{"url": "https://m/x.mp3", "preset": {"bitrate": 128}}, {"url": "https://m/x.m4a", "preset": {"bitrate": 192}}]}
        with mock.patch.object(default, "fetch_data", return_value=answer) as fetch:
            default.replay(self.args(86400))
        self.assertEqual(self.state.resolved, [(True, "https://m/x.m4a")])
        self.assertEqual(fetch.call_args.args[0], "https://www.radiofrance.fr/transistor/aod/pid")   # the grid's playerId

    def test_recent_programme_without_audio_is_replayed_from_its_start(self):
        with mock.patch.object(default, "fetch_data", side_effect=OSError("404")), \
                mock.patch.object(default, "fetch_live", return_value={"sources": [{"url": self.stream}]}):
            default.replay(self.args(1500))
        (ok, url), = self.state.resolved
        self.assertTrue(ok)
        self.assertEqual(url[:len(self.stream)], self.stream)
        self.assertAlmostEqual(utils.stream_offset(url), -1500, delta=3)

    def test_old_programme_without_audio_is_not_available(self):
        with mock.patch.object(default, "fetch_data", side_effect=OSError("404")):
            default.replay(self.args(utils.TIMESHIFT_LOOKBACK + 600))
        self.assertEqual(self.state.resolved, [(False, None)])
        self.assertEqual(self.state.notifications[0][1], "<str 30105>")

    def test_a_future_start_is_never_replayed_from_the_live_stream(self):
        with mock.patch.object(default, "fetch_data", side_effect=OSError("404")):
            default.replay(self.args(-600))
        self.assertEqual(self.state.resolved, [(False, None)])

    def test_timeshift_from_a_programme_start(self):
        start = int(default.time.time()) - 900
        default.timeshift({"url": [self.stream], "start": [str(start)]})
        self.assertAlmostEqual(utils.stream_offset(self.state.resolved[0][1]), -900, delta=3)


class UpdateFromKodi(unittest.TestCase):
    def setUp(self):
        self.state = kodi_stubs.install()
        self.dir = tempfile.mkdtemp()
        self.fake = Update()
        self.fake.setUp()
        for target, value in ((default, "PVR_DIR"), ):
            patcher = mock.patch.object(target, value, self.dir)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(default.xbmcvfs, "translatePath", lambda path: self.dir + "/")  # fresh caches for each test
        patcher.start()
        self.addCleanup(patcher.stop)
        kodi_stubs.settings.update(iptv_days_back=2, iptv_days_forward=1)
        self.addCleanup(kodi_stubs.settings.update, iptv_days_back=3, iptv_days_forward=2)

    def serve(self, url):
        """The site, by url: the home page, and grids (the date is in the url)."""
        day = re.search(r"date=(\d\d)-(\d\d)-(\d{4})", url)
        return self.fake.fetch()(url, datetime.date(int(day.group(3)), int(day.group(2)), int(day.group(1))) if day else None)

    def test_files_are_written_and_the_user_is_told(self):
        with mock.patch.object(default, "fetch_text", side_effect=lambda url: url), mock.patch.object(default, "expand_json", side_effect=self.serve), \
                mock.patch.object(default.time, "time", return_value=NOW):
            report = default.update_pvr_files(notify=True)
        self.assertEqual((report["channels"], report["errors"]), (2, []))
        self.assertTrue(os.path.exists(os.path.join(self.dir, "iptv", iptv.XMLTV_NAME)) or os.path.exists(report["xmltv"]))
        self.assertEqual(self.state.notifications[-1][1], "<str 30206>")
        self.assertTrue(any(m.startswith("[iptv] 2 channels") for _, m in self.state.logs))

    def test_the_settings_choose_the_days(self):
        with mock.patch.object(default, "fetch_text", side_effect=lambda url: url), mock.patch.object(default, "expand_json", side_effect=self.serve), \
                mock.patch.object(default.time, "time", return_value=NOW):
            default.update_pvr_files()
        grids = sorted({u for u, d in self.fake.requested if "grille" in u})
        self.assertEqual(len(grids), 4 + 1)  # (2 back + today + 1 ahead) + the site's own "today"

    def test_second_update_is_served_from_the_grid_caches(self):
        with mock.patch.object(default, "fetch_text", side_effect=lambda url: url) as fetch, mock.patch.object(default, "expand_json", side_effect=self.serve), \
                mock.patch.object(default.time, "time", return_value=NOW):
            default.update_pvr_files()
            first = fetch.call_count
            default.update_pvr_files()
        self.assertEqual(fetch.call_count, first)

    def test_a_failed_update_is_a_notification_not_a_traceback(self):
        with mock.patch.object(iptv, "update", side_effect=OSError("down")):
            self.assertIsNone(default.update_pvr_files(notify=True))
        self.assertEqual(self.state.notifications[-1][1], "<str 30207>")


class ReplayDepth(unittest.TestCase):
    def setUp(self):
        self.state = kodi_stubs.install()
        self.addCleanup(kodi_stubs.settings.update, iptv_timeshift_minutes=55)

    def old_unpublished(self, age):
        return iptv.programmes_from_grid(grid(entry(NOW - age, "Le 13/14", audio=False)))[0]

    def test_a_deeper_lookback_makes_older_unpublished_programmes_playable(self):
        two_hours = self.old_unpublished(2 * 3600)
        self.assertIsNone(iptv.catchup_id(CHANNEL, two_hours, NOW))                              # default: 55 minutes
        self.assertIsNotNone(iptv.catchup_id(CHANNEL, two_hours, NOW, lookback=3 * 3600))

    def test_published_programmes_never_depend_on_the_depth(self):
        published = iptv.programmes_from_grid(grid(entry(NOW - 5 * 86400, "Podcast", audio=True)))[0]
        self.assertIsNotNone(iptv.catchup_id(CHANNEL, published, NOW, lookback=60))

    def test_the_guide_file_uses_the_depth(self):
        items = iptv.timeline([iptv.programmes_from_grid(grid(entry(NOW - 2 * 3600, "Old", audio=False), entry(NOW - 3600, "Newer", audio=False)))])
        short = ET.fromstring(iptv.xmltv([CHANNEL], {CHANNEL["id"]: items}, NOW).encode()).findall("programme")
        deep = ET.fromstring(iptv.xmltv([CHANNEL], {CHANNEL["id"]: items}, NOW, lookback=3 * 3600).encode()).findall("programme")
        self.assertEqual([p.get("catchup-id") is not None for p in short], [False, True])   # "Old" ended an hour ago, "Newer" just now
        self.assertEqual([p.get("catchup-id") is not None for p in deep], [True, True])

    def test_the_setting_is_read_in_minutes(self):
        kodi_stubs.settings["iptv_timeshift_minutes"] = 180
        self.assertEqual(default.timeshift_lookback(), 180 * 60)

    def test_a_missing_or_zero_setting_falls_back_to_the_safe_default(self):
        kodi_stubs.settings["iptv_timeshift_minutes"] = 0
        self.assertEqual(default.timeshift_lookback(), utils.TIMESHIFT_LOOKBACK)

    def test_replay_follows_the_setting(self):
        kodi_stubs.settings["iptv_timeshift_minutes"] = 180
        args = {"mode": ["replay"], "player": ["pid"], "start": [str(int(default.time.time()) - 2 * 3600)], "url": ["https://www.radiofrance.fr/transistor/live/1"]}
        stream = "https://stream.radiofrance.fr/franceinter/franceinter.m3u8?id=radiofrance"
        with mock.patch.object(default, "fetch_data", side_effect=OSError("404")), mock.patch.object(default, "fetch_live", return_value={"sources": [{"url": stream}]}):
            default.replay(args)
        self.assertAlmostEqual(utils.stream_offset(self.state.resolved[0][1]), -7200, delta=3)   # 2 h: refused at the default 55 minutes

    def test_catchup_id_carries_the_end_of_the_programme(self):
        p = iptv.timeline([iptv.programmes_from_grid(grid(entry(NOW - 3000, "p", audio=False), entry(NOW - 1200, "q", audio=False)))])[0]
        query = parse_qs(urlparse(iptv.catchup_id(CHANNEL, p, NOW)).query)
        self.assertEqual((query["start"], query["stop"]), ([str(NOW - 3000)], [str(NOW - 1200)]))

    def test_unpublished_programme_is_playable_while_any_of_it_is_in_the_history(self):
        make = lambda start, stop: dict(iptv.programmes_from_grid(grid(entry(start, "p", audio=False)))[0], stop=stop)
        self.assertIsNotNone(iptv.catchup_id(CHANNEL, make(NOW - 67 * 60, NOW - 10 * 60), NOW))     # the screenshot's case
        self.assertIsNone(iptv.catchup_id(CHANNEL, make(NOW - 3 * 3600, NOW - 2 * 3600), NOW))       # all of it is gone
        self.assertIsNotNone(iptv.catchup_id(CHANNEL, make(NOW - 3 * 3600, NOW - 2 * 3600), NOW, lookback=3 * 3600))

    def replay_args(self, started_ago, ended_ago=None):
        now = int(default.time.time())
        args = {"mode": ["replay"], "player": ["pid"], "start": [str(now - started_ago)], "url": ["https://www.radiofrance.fr/transistor/live/1"]}
        if ended_ago is not None:
            args["stop"] = [str(now - ended_ago)]
        return args

    def replay_from_the_stream(self, args):
        stream = "https://stream.radiofrance.fr/franceinter/franceinter.m3u8?id=radiofrance"
        with mock.patch.object(default, "fetch_data", side_effect=OSError("404")), mock.patch.object(default, "fetch_live", return_value={"sources": [{"url": stream}]}):
            default.replay(args)

    def test_a_programme_whose_start_is_gone_is_played_from_the_earliest_point_and_the_user_is_told(self):
        self.replay_from_the_stream(self.replay_args(67 * 60, ended_ago=10 * 60))
        (ok, url), = self.state.resolved
        self.assertTrue(ok)
        self.assertAlmostEqual(utils.stream_offset(url), -55 * 60, delta=3)                          # the depth, not the 67 minutes
        self.assertEqual(self.state.notifications[-1][1], "<str 30212>")

    def test_the_notice_says_how_many_minutes_are_missing(self):
        with mock.patch.object(default, "localize", side_effect=lambda i: "missing {} min"):
            self.replay_from_the_stream(self.replay_args(67 * 60, ended_ago=10 * 60))
        self.assertEqual(self.state.notifications[-1][1], "missing 12 min")

    def test_nothing_is_said_when_the_start_is_available(self):
        self.replay_from_the_stream(self.replay_args(20 * 60, ended_ago=0))
        self.assertTrue(self.state.resolved[0][0])
        self.assertEqual(self.state.notifications, [])

    def test_a_programme_entirely_beyond_the_history_is_refused(self):
        self.replay_from_the_stream(self.replay_args(3 * 3600, ended_ago=2 * 3600))
        self.assertEqual(self.state.resolved, [(False, None)])

    def test_a_guide_written_before_the_end_was_in_the_url_keeps_the_old_rule(self):
        self.replay_from_the_stream(self.replay_args(67 * 60))                                       # no stop parameter
        self.assertEqual(self.state.resolved, [(False, None)])

    def test_a_published_programme_is_never_clamped(self):
        answer = {"sources": [{"url": "https://m/x.m4a", "preset": {"bitrate": 192}}]}
        with mock.patch.object(default, "fetch_data", return_value=answer):
            default.replay(self.replay_args(5 * 86400, ended_ago=5 * 86400 - 3000))
        self.assertEqual(self.state.resolved, [(True, "https://m/x.m4a")])
        self.assertEqual(self.state.notifications, [])

    def test_replay_refuses_what_is_deeper_than_the_setting(self):
        args = {"mode": ["replay"], "player": ["pid"], "start": [str(int(default.time.time()) - 2 * 3600)], "url": ["x"]}
        with mock.patch.object(default, "fetch_data", side_effect=OSError("404")):
            default.replay(args)
        self.assertEqual(self.state.resolved, [(False, None)])


class WhatKodiDoesInTheGuide(unittest.TestCase):
    """A model of Kodi's guide, from its source (Omega): with the select action set to "Smart select", OK on
    a past programme plays a recording if there is one, else plays it from its start when IPTV Simple says it is
    playable, else opens its information; on the current one it switches to the live channel; on a future one it
    offers a reminder. IPTV Simple, for a `catchup="vod"` channel without `catchup-days`, calls a programme
    playable exactly when it has a catchup-id (catchup enabled)."""

    @staticmethod
    def smart_select(start, stop, now, has_catchup_id):
        if start <= now <= stop:
            return "live channel"
        if now < start:
            return "reminder dialog"
        return "play from the start" if has_catchup_id else "information"

    def outcomes(self, lookback=iptv.TIMESHIFT_LOOKBACK):
        items = iptv.timeline([iptv.programmes_from_grid(grid(
            entry(NOW - 86400, "Yesterday, published", audio=True, duration=3000),
            entry(NOW - 3 * 3600, "Three hours ago, music (not published)", audio=False),
            entry(NOW - 2 * 3600, "Two hours ago, published", audio=True, duration=1800),
            entry(NOW - 67 * 60, "Just ended, not yet published", audio=False),      # started 67 min ago, ended 40 min ago
            entry(NOW - 2400, "Forty minutes ago, not yet published", audio=False),
            entry(NOW - 600, "On air", audio=False),
            entry(NOW + 3000, "Later", audio=False)))])
        root = ET.fromstring(iptv.xmltv([CHANNEL], {CHANNEL["id"]: items}, NOW, lookback).encode())
        return {p.find("title").text.split(",")[0]: self.smart_select(items[i]["start"], items[i]["stop"], NOW, bool(p.get("catchup-id")))
                for i, p in enumerate(root.findall("programme"))}

    def test_past_programmes_with_a_replay_play_from_their_start(self):
        outcomes = self.outcomes()
        self.assertEqual(outcomes["Yesterday"], "play from the start")
        self.assertEqual(outcomes["Forty minutes ago"], "play from the start")             # rewound from the live stream

    def test_old_unpublished_programmes_only_show_their_information(self):
        self.assertEqual(self.outcomes()["Three hours ago"], "information")

    def test_a_programme_that_just_ended_is_playable_even_if_its_start_is_gone(self):
        # started 67 minutes ago (past the 55-minute depth), ended 40 minutes ago: most of it is still in the stream
        self.assertEqual(self.outcomes()["Just ended"], "play from the start")

    def test_a_deeper_replay_depth_turns_them_into_playable_ones(self):
        self.assertEqual(self.outcomes(lookback=4 * 3600)["Three hours ago"], "play from the start")

    def test_current_and_future_programmes(self):
        outcomes = self.outcomes()
        self.assertEqual(outcomes["On air"], "live channel")                              # OK = live; the context menu's "Play programme" = from its start
        self.assertEqual(outcomes["Later"], "reminder dialog")


class Service(unittest.TestCase):
    def test_when_an_update_is_due(self):
        import service
        self.assertTrue(service.due(1000, None, 6))
        self.assertFalse(service.due(1000 + 5 * 3600, 1000, 6))
        self.assertTrue(service.due(1000 + 6 * 3600, 1000, 6))
        self.assertTrue(service.due(1000 + 3600, 1000, 0))                          # a 0 setting is read as 1 hour

    def test_importing_the_service_does_not_load_the_add_on(self):
        import subprocess
        here = os.path.dirname(__file__)
        code = "\n".join(["import sys", f"sys.path.insert(0, {ROOT!r})", f"sys.path.insert(0, {here!r})",
                          "import kodi_stubs; kodi_stubs.install()", "import service",
                          "assert 'default' not in sys.modules and 'utils' not in sys.modules, 'loaded at import'", "print('ok')"])
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertEqual(result.stdout.strip(), "ok", result.stderr)


class Declarations(unittest.TestCase):
    """What Kodi reads: settings, strings, add-on description."""

    def po_ids(self, lang):
        text = open(os.path.join(ROOT, "resources", "language", f"resource.language.{lang}", "strings.po"), encoding="utf-8").read()
        return set(re.findall(r'msgctxt "#(\d+)"', text))

    def test_every_label_and_help_of_the_settings_has_a_string_in_both_languages(self):
        root = ET.parse(os.path.join(ROOT, "resources", "settings.xml")).getroot()
        ids = {e.get(a) for e in root.iter() for a in ("label", "help") if (e.get(a) or "").isdigit()}
        self.assertGreaterEqual(len(ids), 6)
        for lang in ("en_gb", "fr_fr"):
            self.assertEqual(ids - self.po_ids(lang), set(), lang)

    def test_the_settings_the_code_reads_exist_with_their_types(self):
        root = ET.parse(os.path.join(ROOT, "resources", "settings.xml")).getroot()
        types = {s.get("id"): s.get("type") for s in root.iter("setting")}
        self.assertEqual({k: types[k] for k in ("iptv_enabled", "iptv_days_back", "iptv_days_forward", "iptv_interval_hours", "iptv_timeshift_minutes")},
                         {"iptv_enabled": "boolean", "iptv_days_back": "integer", "iptv_days_forward": "integer", "iptv_interval_hours": "integer", "iptv_timeshift_minutes": "integer"})
        action = [s for s in root.iter("setting") if s.get("id") == "iptv_update_now"][0]
        self.assertEqual(parse_qs(urlparse(action.find("data").text[len("RunPlugin("):-1]).query), {"mode": ["iptv_update"]})

    def test_dependent_settings_follow_the_toggle(self):
        root = ET.parse(os.path.join(ROOT, "resources", "settings.xml")).getroot()
        for s in root.iter("setting"):
            if s.get("id") in ("iptv_days_back", "iptv_days_forward", "iptv_interval_hours", "iptv_timeshift_minutes", "iptv_update_now"):
                condition = s.find("dependencies/dependency[@type='enable']/condition")
                self.assertEqual((condition.get("setting"), condition.get("operator"), condition.text), ("iptv_enabled", "is", "true"), s.get("id"))

    def test_the_service_is_declared(self):
        root = ET.parse(os.path.join(ROOT, "addon.xml")).getroot()
        service = [e for e in root.findall("extension") if e.get("point") == "xbmc.service"]
        self.assertEqual([e.get("library") for e in service], ["service.py"])
        self.assertTrue(os.path.exists(os.path.join(ROOT, "service.py")))


HAR = os.environ.get("RF_GRID_HAR")


@unittest.skipUnless(HAR, "set RF_GRID_HAR to a browser HAR of the France Inter programme grid")
class RealGrid(unittest.TestCase):
    def pages(self):
        import base64
        entries = json.load(open(HAR))["log"]["entries"]
        found = {}
        for e in entries:
            url = e["request"]["url"]
            m = re.search(r"/franceinter/grille-programmes/__data\.json(?:\?date=(\d\d-\d\d-\d{4}))?(?:&|$|\?x-)", url)
            text = e["response"]["content"].get("text")
            if m and text:
                if e["response"]["content"].get("encoding") == "base64":
                    text = base64.b64decode(text).decode("utf-8")
                found.setdefault(m.group(1), utils.expand_json(text))
        return found

    def test_real_days_become_a_gapless_guide(self):
        pages = self.pages()
        self.assertGreaterEqual(len(pages), 2)
        days = [iptv.programmes_from_grid(p) for p in pages.values()]
        self.assertTrue(all(len(d) >= 20 for d in days), [len(d) for d in days])
        items = iptv.timeline(days)
        self.assertTrue(all(a["stop"] == b["start"] for a, b in zip(items, items[1:]) if b["start"] - a["start"] <= iptv.MAX_PROGRAMME))
        self.assertTrue(all(i["player"] and i["title"] for i in items))
        root = ET.fromstring(iptv.xmltv([CHANNEL], {CHANNEL["id"]: items}, items[len(items) // 2]["start"]).encode("utf-8"))
        self.assertEqual(len(root.findall("programme")), len(items))
        self.assertTrue(any(p.get("catchup-id") for p in root.findall("programme")))


if __name__ == "__main__":
    unittest.main()
