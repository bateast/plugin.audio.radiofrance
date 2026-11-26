import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from cache import PageCache


class PageCacheTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.cache = PageCache(os.path.join(self.dir, "c"), ttl_seconds=60)

    def age(self, key, seconds):
        path = self.cache._path(key)
        old = time.time() - seconds
        os.utime(path, (old, old))

    def test_round_trip_keeps_unicode(self):
        self.cache.put("https://x/a?p=2", {"title": "Les \u00e9missions", "n": [1, 2, 3]})
        self.assertEqual(self.cache.get("https://x/a?p=2"), {"title": "Les \u00e9missions", "n": [1, 2, 3]})

    def test_missing_key_is_none(self):
        self.assertIsNone(self.cache.get("nope"))

    def test_expired_entry_is_none(self):
        self.cache.put("k", {"a": 1})
        self.age("k", 61)
        self.assertIsNone(self.cache.get("k"))

    def test_corrupt_entry_is_none_not_an_error(self):
        self.cache.put("k", {"a": 1})
        with open(self.cache._path("k"), "wb") as f:
            f.write(b"not zlib at all")
        self.assertIsNone(self.cache.get("k"))

    def test_each_key_has_its_own_small_file(self):
        self.cache.put("a", {"x": "y" * 10000})
        self.cache.put("b", {"x": 1})
        names = os.listdir(self.cache.directory)
        self.assertEqual(len(names), 2)
        self.assertFalse(any(n.endswith(".tmp") for n in names))      # written atomically
        self.assertLess(os.path.getsize(self.cache._path("a")), 1000)  # compressed

    def test_writing_prunes_expired_entries_only(self):
        self.cache.put("old", {"a": 1})
        self.cache.put("fresh", {"a": 2})
        self.age("old", 120)
        self.cache.put("new", {"a": 3})
        self.assertIsNone(self.cache.get("old"))
        self.assertEqual(self.cache.get("fresh"), {"a": 2})
        self.assertEqual(len(os.listdir(self.cache.directory)), 2)

    def test_unwritable_location_is_not_an_error(self):
        blocker = os.path.join(self.dir, "file")
        open(blocker, "w").close()
        PageCache(os.path.join(blocker, "sub"), 60).put("k", {"a": 1})  # a file is in the way
        self.assertIsNone(PageCache(os.path.join(blocker, "sub"), 60).get("k"))

    def test_unserialisable_value_is_not_an_error(self):
        self.cache.put("k", {"a": object()})
        self.assertIsNone(self.cache.get("k"))


if __name__ == "__main__":
    unittest.main()
