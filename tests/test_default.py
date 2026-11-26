"""Page loading and playback entry points of default.py, driven with fake Kodi modules and a fake network."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))
import kodi_stubs

kodi_stubs.install()

import cache
import default
import utils

default.addon_handle = 1  # set by Kodi's entry point (__main__) in the real add-on

# devalue encoding of a page: PageTemplate "Home" > Highlight "Block" > two Expressions
PAGE = ('{"type":"data","nodes":[{"type":"data","data":[{"content":1},{"__typename":2,"id":3,"title":4,"highlights":5},'
        '"PageTemplate","p","Home",[6],{"__typename":7,"title":8,"items":9},"Highlight","Block",[10,11],'
        '{"__typename":12,"id":13,"title":14,"href":15},{"__typename":12,"id":16,"title":17,"href":18},'
        '"Expression","e1","Ep 1","/p/e1","e2","Ep 2","/p/e2"]}]}')
URL = "https://www.radiofrance.fr/franceinter/podcasts/show"


class PageLoading(unittest.TestCase):
    def setUp(self):
        self.state = kodi_stubs.install()
        self.cache_dir = tempfile.mkdtemp()
        patcher = mock.patch.object(default, "CACHE", cache.PageCache(self.cache_dir, 300))
        patcher.start()
        self.addCleanup(patcher.stop)

    def timing_lines(self):
        return [m for _, m in self.state.logs if m.startswith("[timing]")]

    def test_first_load_fetches_lists_and_logs_where_the_time_went(self):
        with mock.patch.object(default, "fetch_text", return_value=PAGE) as fetch:
            default.get_and_build_lists({"url": [URL], "mode": ["url"]})
        fetch.assert_called_once_with(f"{URL}/__data.json?")
        self.assertEqual([li.label for _, li, _ in self.state.listing], ["Ep 1", "Ep 2"])
        line = self.timing_lines()[0]
        for part in ("startup", "cache read", "fetch", "decode", "cache write", "build", "total"):
            self.assertIn(part, line)

    def test_timing_line_splits_the_http_time(self):
        def fetch(url):
            utils.last_http.update(headers=0.43, body=0.024)
            return PAGE
        utils.last_http.clear()
        with mock.patch.object(default, "fetch_text", side_effect=fetch):
            default.get_and_build_lists({"url": [URL], "mode": ["url"]})
        self.assertIn("(http: headers 430, body 24)", self.timing_lines()[0])

    def test_second_load_comes_from_the_cache(self):
        with mock.patch.object(default, "fetch_text", return_value=PAGE) as fetch:
            default.get_and_build_lists({"url": [URL], "mode": ["url"]})
            self.state.listing.clear()
            default.get_and_build_lists({"url": [URL], "mode": ["url"]})
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(len(self.state.listing), 2)
        self.assertNotIn("fetch", self.timing_lines()[1])

    def test_other_url_or_paging_is_not_served_from_that_entry(self):
        with mock.patch.object(default, "fetch_text", return_value=PAGE) as fetch:
            default.get_and_build_lists({"url": [URL], "mode": ["url"]})
            default.get_and_build_lists({"url": [URL], "mode": ["url"]}, url_args="?&p=2")
        self.assertEqual(fetch.call_count, 2)

    def test_network_failure_is_a_notification_not_a_traceback(self):
        with mock.patch.object(default, "fetch_text", side_effect=OSError("503")):
            default.get_and_build_lists({"url": [URL], "mode": ["url"]})
        self.assertEqual(self.state.ended, [False])
        self.assertEqual(self.state.notifications[0][1], "<str 30106>")
        self.assertEqual(self.state.listing, [])

    def test_failed_load_is_not_cached(self):
        with mock.patch.object(default, "fetch_text", side_effect=OSError("503")):
            default.get_and_build_lists({"url": [URL], "mode": ["url"]})
        with mock.patch.object(default, "fetch_text", return_value=PAGE) as fetch:
            default.get_and_build_lists({"url": [URL], "mode": ["url"]})
        fetch.assert_called_once()


class Playback(unittest.TestCase):
    def setUp(self):
        self.state = kodi_stubs.install()

    def test_episode_is_resolved_through_the_player_endpoint(self):
        answer = {"sources": [{"url": "https://m/x.mp3", "preset": {"bitrate": 128}}, {"url": "https://m/x.m4a", "preset": {"bitrate": 192}}]}
        with mock.patch.object(default, "fetch_data", return_value=answer) as fetch:
            default.episode({"url": ["https://www.radiofrance.fr/transistor/aod/abc"]})
        self.assertEqual(self.state.resolved, [(True, "https://m/x.m4a")])
        self.assertEqual(fetch.call_args.args, ("https://www.radiofrance.fr/transistor/aod/abc", utils.SITE_HEADERS))
        self.assertTrue(any(m.startswith("[timing]") and "startup" in m and "resolve" in m for _, m in self.state.logs))

    def test_unresolvable_episode_is_a_notification(self):
        with mock.patch.object(default, "fetch_data", side_effect=OSError("404")):
            default.episode({"url": ["https://www.radiofrance.fr/transistor/aod/abc"]})
        self.assertEqual(self.state.resolved, [(False, None)])
        self.assertEqual(self.state.notifications[0][1], "<str 30105>")

    def test_unresolved_station_is_resolved_when_played(self):
        live = {"sources": [{"url": "https://stream/inter.m3u8"}]}
        with mock.patch.object(default, "fetch_live", return_value=live):
            default.brand({"url": ["https://www.radiofrance.fr/transistor/live/1"]})
        self.assertEqual(self.state.resolved, [(True, "https://stream/inter.m3u8")])


if __name__ == "__main__":
    unittest.main()
