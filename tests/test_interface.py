"""Playable list items, with a minimal fake xbmcgui (no Kodi needed)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


sys.path.insert(0, os.path.dirname(__file__))
import kodi_stubs

kodi_stubs.install()

import utils
from interface import Playable


def build(data):
    item = utils.create_item(0, data)
    url, li, is_folder = Playable(item, {}).construct()
    return url, li


class PlayableTag(unittest.TestCase):
    def test_lazy_episode_never_exposes_its_lookup_url_to_kodi(self):
        # Kodi opens the tag's URL itself and skips the plugin: it opened .../transistor/aod/<id> as an audio file
        url, li = build({"__typename": "Expression", "id": "e1", "title": "Ep", "href": "/p/ep",
                         "manifestation": {"__typename": "ManifestationAudio", "duration": 5}})
        self.assertNotIn("setURL", li.tag.calls)
        self.assertIn("mode=episode", url)
        self.assertEqual(li.props["IsPlayable"], "true")

    def test_lazy_station_never_exposes_its_lookup_url_to_kodi(self):
        from unittest import mock
        utils._live_cache.clear()  # an earlier lookup of the same station would make it resolvable
        self.addCleanup(utils._live_cache.clear)
        with mock.patch.object(utils, "fetch_data", side_effect=OSError("down")):
            url, li = build({"__typename": "Brand", "id": "1", "brand": "franceinter"})
        self.assertNotIn("setURL", li.tag.calls)
        self.assertIn("mode=brand", url)

    def test_items_are_built_offscreen(self):
        # without offscreen=True every call on the item takes Kodi's GUI lock and can wait for the UI thread
        _, playable = build({"__typename": "Expression", "id": "e1", "title": "Ep", "href": "/p/ep"})
        from interface import Folder
        _, folder_item, _ = Folder(utils.create_item(0, {"__typename": "Concept", "id": "c", "title": "C", "href": "/c"}), {}).construct()
        self.assertTrue(playable.offscreen)
        self.assertTrue(folder_item.offscreen)

    def test_direct_media_url_is_still_set(self):
        url, li = build({"model": "Expression", "title": "old", "href": "/p/old",
                         "manifestations": [{"model": "ManifestationAudio", "url": "https://cdn/a.mp3", "principal": True}]})
        self.assertEqual(li.tag.calls["setURL"], ("https://cdn/a.mp3",))
        self.assertIn("mode=stream", url)


if __name__ == "__main__":
    unittest.main()
