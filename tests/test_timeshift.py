"""Rewind / skip in the live radio, as the web player does it (the stream url with &timeshift=-<seconds>)."""
import os
import subprocess
import sys
import unittest
import xml.dom.minidom
from unittest import mock
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))
import kodi_stubs

kodi_stubs.install()

import default
import interface
import utils

default.addon_handle = 1
LIVE = "https://stream.radiofrance.fr/franceinter/franceinter.m3u8?id=radiofrance"


class UrlHelpers(unittest.TestCase):
    def test_urls_are_the_ones_the_site_requests(self):
        # from a capture of the web player: -16, -31, -47, -62, then -3510 and back to live
        for seconds in (16, 31, 47, 62, 3510):
            self.assertEqual(utils.timeshift_url(LIVE, -seconds), f"{LIVE}&timeshift=-{seconds}")
        self.assertEqual(utils.timeshift_url(LIVE, 0), LIVE)

    def test_shifting_again_replaces_the_offset(self):
        self.assertEqual(utils.timeshift_url(utils.timeshift_url(LIVE, -16), -62), f"{LIVE}&timeshift=-62")
        self.assertEqual(utils.timeshift_url(utils.timeshift_url(LIVE, -62), 0), LIVE)

    def test_offset_of_a_url(self):
        self.assertEqual([utils.stream_offset(u) for u in (LIVE, LIVE + "&timeshift=-3510", LIVE + "&timeshift=x", LIVE + "&timeshift=30")],
                         [0, -3510, 0, 0])

    def test_is_live_stream(self):
        self.assertTrue(utils.is_live_stream(LIVE))
        self.assertFalse(utils.is_live_stream("https://media.radiofrance-podcast.net/x.m4a"))
        self.assertFalse(utils.is_live_stream(None))

    def test_offset_estimate_follows_pauses(self):
        state = {"offset": -900, "since": 1000.0}
        self.assertEqual(utils.estimate_offset(state, 1060.0, 58.0), -900)            # played normally
        self.assertEqual(utils.estimate_offset(state, 1360.0, 58.0), -900 - 297)      # paused ~5 minutes
        self.assertEqual(utils.estimate_offset(state, 1060.0, None), -900)            # no player clock: nominal
        self.assertEqual(utils.estimate_offset(state, 1060.0, 9999.0), -900)          # implausible clock: nominal
        self.assertEqual(utils.estimate_offset({"offset": 0, "since": 0}, 500.0, 10.0), -485)  # paused while live


class Skip(unittest.TestCase):
    def setUp(self):
        self.state = kodi_stubs.install()
        self.addCleanup(utils._live_cache.clear)

    def start(self, offset, played=60.0, wall=60.0):
        """A live stream started `wall` seconds ago at `offset`, of which the player counted `played`."""
        default.remember_live(LIVE, offset)
        saved = default.recall_live()
        saved["since"] = default.time.time() - wall
        self.state.properties[default.LIVE_PROPERTY] = default.json.dumps(saved)
        self.state.player.update(file=utils.timeshift_url(LIVE, offset), time=played)

    def last_played(self):
        return self.state.played[-1][0]

    def test_back_from_live_reopens_the_stream_15_seconds_behind(self):
        self.start(0)
        default.skip({"delta": ["-15"]})
        self.assertEqual(self.last_played(), f"{LIVE}&timeshift=-15")
        self.assertEqual(self.state.played[-1][1].path, f"{LIVE}&timeshift=-15")      # the item keeps its title and art
        self.assertEqual(default.recall_live()["offset"], -15)

    def test_successive_skips_accumulate_like_the_web_buttons(self):
        self.start(0)
        for expected in (-15, -30, -45, -60):
            default.skip({"delta": ["-15"]})
            self.assertEqual(utils.stream_offset(self.last_played()), expected)
            self.state.player["file"] = self.last_played()
        default.skip({"delta": ["30"]})
        self.assertEqual(utils.stream_offset(self.last_played()), -30)

    def test_forward_never_goes_past_live(self):
        self.start(-20)
        default.skip({"delta": ["30"]})
        self.assertEqual(self.last_played(), LIVE)                                     # no timeshift parameter at all

    def test_already_live_forward_does_nothing_but_say_so(self):
        self.start(0)
        default.skip({"delta": ["30"]})
        self.assertEqual(self.state.played, [])
        self.assertEqual(self.state.notifications[-1][1], "<str 30110>")

    def test_a_pause_counts_before_the_skip(self):
        # started at -15 min, listened 1 minute, paused 5 minutes, then 15 s back
        self.start(-900, played=60.0, wall=360.0)
        default.skip({"delta": ["-15"]})
        self.assertEqual(utils.stream_offset(self.last_played()), -900 - 295 - 15)

    def test_unknown_player_clock_falls_back_to_the_requested_offset(self):
        self.start(-900)
        self.state.player["time"] = None
        default.skip({"delta": ["-15"]})
        self.assertEqual(utils.stream_offset(self.last_played()), -915)

    def test_stream_started_some_other_way_is_recognised_from_its_url(self):
        self.state.player.update(file=f"{LIVE}&timeshift=-3510", time=10.0)           # no remembered state
        default.skip({"delta": ["30"]})
        self.assertEqual(utils.stream_offset(self.last_played()), -3480)

    def test_anything_else_keeps_kodis_own_skip(self):
        self.state.player.update(file="https://media.radiofrance-podcast.net/x.m4a", time=10.0)
        default.skip({"delta": ["-15"]})
        default.skip({"delta": ["30"]})
        self.assertEqual(self.state.builtins, ["Action(StepBack)", "Action(StepForward)"])
        self.assertEqual(self.state.played, [])

    def test_nothing_playing_keeps_kodis_own_skip(self):
        default.skip({"delta": ["30"]})
        self.assertEqual(self.state.builtins, ["Action(StepForward)"])

    def test_the_skip_is_logged_for_diagnosis(self):
        self.start(0)
        default.skip({"delta": ["-15"]})
        line = next(m for _, m in self.state.logs if m.startswith("[skip]"))
        self.assertIn("-15 s", line)
        self.assertIn("player time", line)


class Rewind(unittest.TestCase):
    def setUp(self):
        self.state = kodi_stubs.install()
        utils._live_cache.clear()
        self.addCleanup(utils._live_cache.clear)

    def test_rewind_plays_the_stream_behind_live_and_remembers_it(self):
        default.timeshift({"url": [LIVE], "offset": ["900"]})
        self.assertEqual(self.state.resolved, [(True, f"{LIVE}&timeshift=-900")])
        self.assertEqual(default.recall_live()["offset"], -900)

    def test_rewind_of_a_station_listed_while_its_lookup_failed(self):
        with mock.patch.object(default, "fetch_live", return_value={"sources": [{"url": LIVE}]}):
            default.timeshift({"url": ["https://www.radiofrance.fr/transistor/live/1"], "offset": ["300"]})
        self.assertEqual(self.state.resolved, [(True, f"{LIVE}&timeshift=-300")])

    def test_rewind_when_the_stream_cannot_be_resolved(self):
        with mock.patch.object(default, "fetch_live", side_effect=OSError("down")):
            default.timeshift({"url": ["https://www.radiofrance.fr/transistor/live/1"], "offset": ["300"]})
        self.assertEqual(self.state.resolved, [(False, None)])

    def test_playing_a_station_starts_from_live_and_remembers_it(self):
        default.brand({"url": [LIVE]})
        self.assertEqual(self.state.resolved, [(True, LIVE)])
        self.assertEqual((default.recall_live()["stream"], default.recall_live()["offset"]), (LIVE, 0))


class StationMenu(unittest.TestCase):
    def setUp(self):
        kodi_stubs.install()
        utils._live_cache.clear()
        self.addCleanup(utils._live_cache.clear)

    def construct(self, data):
        item = utils.create_item(0, data)
        return interface.Playable(item, {}).construct()[1]

    def test_station_has_the_three_rewind_entries(self):
        live = {"sources": [{"url": LIVE}], "liveApiRule": "live/1/r"}
        with mock.patch.object(utils, "fetch_data", side_effect=lambda url, headers=None, timeout=None: live if "transistor" in url else (_ for _ in ()).throw(OSError())):
            li = self.construct({"__typename": "Brand", "id": "1", "brand": "franceinter"})
        labels = [label for label, _ in li.context_menu]
        self.assertEqual(labels, ["<str 30107>", "<str 30108>", "<str 30109>"])
        queries = [parse_qs(urlparse(command[len("RunPlugin("):-1]).query) for _, command in li.context_menu]
        self.assertEqual([q["offset"] for q in queries], [["300"], ["900"], ["3600"]])
        self.assertTrue(all(q["mode"] == ["timeshift"] and q["url"] == [LIVE] for q in queries))

    def test_unresolved_station_rewinds_through_its_lookup_url(self):
        with mock.patch.object(utils, "fetch_data", side_effect=OSError("down")):
            li = self.construct({"__typename": "Brand", "id": "1", "brand": "franceinter"})
        query = parse_qs(urlparse(li.context_menu[0][1][len("RunPlugin("):-1]).query)
        self.assertEqual(query["url"], ["https://www.radiofrance.fr/transistor/live/1"])

    def test_episodes_have_no_rewind_entries(self):
        li = self.construct({"__typename": "Expression", "id": "e", "title": "Ep", "href": "/p/e"})
        self.assertFalse(hasattr(li, "context_menu"))


class Keymap(unittest.TestCase):
    def test_keymap_matches_the_web_player_steps(self):
        path = os.path.join(os.path.dirname(__file__), "..", "resources", "keymaps", "plugin.audio.radiofrance.xml")
        dom = xml.dom.minidom.parse(path)
        commands = {n.tagName: n.firstChild.data for n in dom.getElementsByTagName("*") if n.tagName in ("left", "right")}
        self.assertEqual(parse_qs(urlparse(commands["left"][len("RunPlugin("):-1]).query)["delta"], [str(utils.SKIP_BACK)])
        self.assertEqual(parse_qs(urlparse(commands["right"][len("RunPlugin("):-1]).query)["delta"], [str(utils.SKIP_FORWARD)])
        self.assertTrue(all(c.startswith("RunPlugin(plugin://plugin.audio.radiofrance/?mode=skip") for c in commands.values()))


class WhatIsNeededWhere(unittest.TestCase):
    def test_only_live_radios_need_threads_and_network(self):
        brand = {"__typename": "Brand", "id": "1", "brand": "franceinter"}
        episode = {"__typename": "Expression", "id": "e", "title": "Ep", "href": "/p/e"}
        self.assertTrue(default.needs_network(brand))
        self.assertTrue(default.needs_network({"__typename": "Highlight", "items": [brand]}))
        self.assertFalse(default.needs_network(episode))
        self.assertFalse(default.needs_network({"__typename": "Highlight", "items": [episode, episode, episode]}))
        self.assertFalse(default.needs_network("not a dict"))

    def test_building_an_ordinary_menu_does_not_import_the_thread_pool(self):
        # (no unittest.mock in the child: it imports asyncio, which imports concurrent.futures itself)
        here = os.path.dirname(__file__)
        code = "\n".join([
            "import os, sys", f"sys.path.insert(0, {os.path.join(here, '..')!r})", f"sys.path.insert(0, {here!r})",
            "import kodi_stubs; kodi_stubs.install()", "import default; default.addon_handle = 1",
            "default.fetch_text = lambda url: os.environ['PAGE']",
            "default.get_and_build_lists({'url': ['https://x/p'], 'mode': ['url']})",
            "assert len(kodi_stubs.state.listing) == 2, kodi_stubs.state.listing",
            "assert 'concurrent.futures' not in sys.modules, 'thread pool imported'", "print('ok')"])
        import test_default
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=dict(os.environ, PAGE=test_default.PAGE))
        self.assertEqual(result.stdout.strip().splitlines()[-1:], ["ok"], result.stderr)


class StreamLookupStore(unittest.TestCase):
    class Store(dict):
        def get(self, key): return dict.get(self, key)
        def put(self, key, value): self[key] = value

    def setUp(self):
        utils._live_cache.clear()
        self.addCleanup(utils._live_cache.clear)
        self.addCleanup(setattr, utils, "store", utils.store)
        utils.store = self.Store()

    def test_stream_lookup_is_kept_across_runs_but_now_playing_is_not(self):
        calls = []
        def fetch(url, headers=None, timeout=None):
            calls.append(url)
            return {"sources": [{"url": LIVE}]}
        with mock.patch.object(utils, "fetch_data", side_effect=fetch):
            utils.fetch_live("https://www.radiofrance.fr/transistor/live/1")
            utils._live_cache.clear()                                   # a new run of the add-on
            utils.fetch_live("https://www.radiofrance.fr/transistor/live/1")
            utils.fetch_live(utils.LIVEMETA_URL + "live/1/rule")
            utils._live_cache.clear()
            utils.fetch_live(utils.LIVEMETA_URL + "live/1/rule")
        self.assertEqual(calls, ["https://www.radiofrance.fr/transistor/live/1", utils.LIVEMETA_URL + "live/1/rule", utils.LIVEMETA_URL + "live/1/rule"])


if __name__ == "__main__":
    unittest.main()
