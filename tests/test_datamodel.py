"""Offline tests of the RadioFrance data-model handling (no Kodi, no network).

    python -m unittest discover -s tests

Set RF_DATA_JSON=/path/to/__data.json to also run a smoke test on a real home page dump.
"""
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import utils
from utils import Item, create_item, create_item_from_page, expand_json, find_audio_url


def expression(title="Episode", **extra):
    return {"__typename": "Expression", "id": title, "title": title,
            "href": f"/franceinter/podcasts/show/{title}", "duration": 120,
            "publishedDate": 1794813730,
            "manifestation": {"__typename": "ManifestationAudio", "duration": 120}, **extra}


class Devalue(unittest.TestCase):
    def test_shared_refs_sentinels_and_nulls(self):
        parsed = [{"title": 1, "missing": -1, "nothing": 2, "a": 3, "b": 3}, "Hello", None, {"x": 4}, 42]
        out = utils.devalue_parse(parsed)
        self.assertEqual(out["title"], "Hello")
        self.assertIsNone(out["missing"])   # old code read parsed[-1] here
        self.assertIsNone(out["nothing"])
        self.assertEqual(out["a"], {"x": 42})
        self.assertIs(out["a"], out["b"])   # decoded once

    def test_page_node_is_found_among_null_and_skipped_nodes(self):
        payload = {"type": "data", "nodes": [
            {"type": "data", "data": [{"station": 1}, {"name": 2}, "franceinter"]},
            None,   # crashed the old expand_json
            {"type": "data", "data": [{"content": 1}, {"__typename": 2, "id": 3, "title": 4, "highlights": 5},
                                      "PageTemplate", "p1", "Home", []]},
            {"type": "skip"}]}
        page = expand_json(json.dumps(payload))
        self.assertEqual(page["content"]["title"], "Home")
        self.assertEqual(page["context"], {"station": "franceinter"})

    def test_no_page_raises(self):
        with self.assertRaises(ValueError):
            expand_json({"nodes": [None]})


class NewModel(unittest.TestCase):
    def test_highlight_subtypes_and_children(self):
        for tn in ("Highlight_SLIDER_EPISODE", "Highlight_BLOC_MEDIA_1_6", "Highlight"):
            item = create_item(0, {"__typename": tn, "title": " T ", "items": [expression("a"), expression("b"), expression("c")]})
            self.assertIsInstance(item, Item, tn)
            self.assertEqual(item.model, utils.Model.HIGHLIGHT)
            self.assertEqual((item.title, len(item.subs)), ("T", 3))

    def test_page_template_uses_highlights(self):
        page = {"content": {"__typename": "PageTemplate", "title": "Home", "path": "home",
                            "highlights": [{"__typename": "Highlight_X", "title": "h", "items": [expression("a"), expression("b")]},
                                           {"__typename": "Highlight_X", "title": "h2", "items": [expression("c"), expression("d")]}]}}
        item = create_item_from_page(page)
        self.assertEqual([s["title"] for s in item.subs], ["h", "h2"])

    def test_children_keys_are_not_duplicated(self):
        main, others = expression("m"), [expression("o1"), expression("o2")]
        h = {"__typename": "Highlight_BLOC_MEDIA_1_3", "items": [main] + others,
             "mainItem": {"contents": main}, "secondaryItems": [{"contents": o} for o in others]}
        self.assertEqual(len(create_item(0, h).subs), 3)

    def test_images_from_id_or_src(self):
        self.assertEqual(utils.image_src({"id": "abc"}), "https://www.radiofrance.fr/pikapi/images/abc")
        self.assertEqual(utils.image_src({"id": "abc", "src": "https://x/y"}), "https://x/y")
        item = create_item(0, expression(square={"id": "sq"}, visual={}))
        self.assertTrue(item.icon.endswith("/sq"))

    def test_titleprops_and_missing_title(self):
        art = create_item(0, {"__typename": "Article", "id": "1", "titleProps": {"title": "Art", "href": "/info/x"}})
        self.assertEqual((art.title, art.path), ("Art", "https://www.radiofrance.fr/info/x"))
        self.assertEqual(create_item(0, {"__typename": "Theme", "id": "1", "title": None}).title, "")  # not "None"

    def test_promo_elements_are_not_items(self):
        newsletter = {"__typename": "HighlightElement", "kind": "newsletter_subscription", "title": "NL"}
        ebu = {"__typename": "HighlightElement", "kind": "ebu", "title": "AI", "titleProps": {"href": "https://x/explorer"}}
        h = create_item(0, {"__typename": "Highlight", "title": "t", "items": [newsletter, ebu, expression("a"), expression("b")]})
        self.assertEqual(len(h.subs), 2)

    def test_highlight_element_link_without_type(self):
        el = create_item(0, {"__typename": "HighlightElement", "links": [{"path": "/x"}], "mainImage": {"model": "EmbedImage", "id": "i"}})
        self.assertIsInstance(el, Item)  # old code: KeyError 'type' / 'src'
        self.assertEqual(el.path, "https://www.radiofrance.fr/x")

    def test_article_video_is_playable_from_main_resource(self):
        v = create_item(0, {"__typename": "ArticleVideo", "id": "v", "title": "Vid", "href": "", "duration": 9,
                            "mainResource": {"__typename": "EmbedVideo", "url": "https://www.radiofrance.fr/s3/a.mp4"}})
        self.assertFalse(v.is_folder())
        self.assertEqual((v.path, v.duration, v.lazy), ("https://www.radiofrance.fr/s3/a.mp4", 9, False))

    def test_unknown_typename_does_not_fail(self):
        self.assertIsInstance(create_item(0, {"__typename": "SomethingNew", "id": "1", "items": [expression("a")]}), Item)

    def test_tag_and_theme_new_shape(self):
        for tn in ("Tag", "Theme"):
            self.assertEqual(create_item(0, {"__typename": tn, "id": "1", "title": "t", "href": "/sujets/t"}).path,
                             "https://www.radiofrance.fr/sujets/t")  # old Tag: KeyError 'path'


class Structure(unittest.TestCase):
    def test_leaf_is_never_swallowed(self):
        # old remove_singletons dropped the only child of a linked container
        linked = create_item(0, {"__typename": "Highlight", "link": {"href": "/promo"}, "items": [expression("only")]})
        self.assertEqual(len(linked.subs), 1)
        unlinked = create_item(0, {"__typename": "Highlight", "items": [expression("only")]})
        self.assertEqual(len(unlinked.subs), 1)

    def test_wrapper_chains_collapse(self):
        inner = {"__typename": "Highlight", "title": "in", "items": [expression("a"), expression("b")]}
        outer = create_item(0, {"__typename": "Highlight", "title": "out", "items": [inner]})
        self.assertEqual([s["title"] for s in outer.subs], ["a", "b"])

    def test_slider_and_is_image(self):
        self.assertIsInstance(create_item(0, {"format": "SLIDER_CHAINE", "items": [expression("a"), expression("b")]}), utils.Slider)
        self.assertFalse(create_item(0, expression()).is_image())


class Playback(unittest.TestCase):
    def test_new_expression_is_lazy(self):
        e = create_item(0, expression("ep"))
        self.assertTrue(e.lazy)
        self.assertEqual((e.duration, e.release is not None), (120, True))
        self.assertEqual(e.path, "https://www.radiofrance.fr/transistor/aod/ep")  # keyed by the expression id

    def test_old_expression_keeps_direct_url(self):
        e = create_item(0, {"model": "Expression", "title": "old", "href": "/p/old", "guest": [{"name": "Ann"}],
                            "manifestations": [{"model": "ManifestationAudio", "url": "https://cdn/a.mp3", "duration": 7, "principal": True}]})
        self.assertEqual((e.path, e.lazy, e.duration, e.artists), ("https://cdn/a.mp3", False, 7, "Ann"))

    def test_show_name_as_artist(self):
        self.assertEqual(create_item(0, expression(concept={"id": "c", "title": "Show"})).artists, "Show")
        self.assertEqual(create_item(0, expression(text="Show2", textHref="/s")).artists, "Show2")
        self.assertEqual(create_item(0, expression(text="a description")).artists, "")

    def test_expression_without_page_is_not_playable(self):
        e = create_item(0, expression(href=""))
        self.assertIsNone(e.path)

    def test_find_audio_url_prefers_content_principal(self):
        page = {"content": {"__typename": "Expression", "manifestations": [
                    {"__typename": "ManifestationAudio", "url": "https://cdn/second.mp3", "principal": False},
                    {"__typename": "ManifestationAudio", "url": "https://cdn/main.mp3", "principal": True}]},
                "related": [{"manifestations": [{"__typename": "ManifestationAudio", "url": "https://cdn/other.mp3"}]}]}
        self.assertEqual(find_audio_url(page), "https://cdn/main.mp3")

    def test_find_audio_url_fallbacks(self):
        self.assertEqual(find_audio_url({"content": {"player": {"url": "https://cdn/x.mp3?t=1"}}}), "https://cdn/x.mp3?t=1")
        self.assertIsNone(find_audio_url({"content": {"manifestation": {"__typename": "ManifestationAudio", "duration": 3}}}))


class Brand(unittest.TestCase):
    STREAM = "https://stream.radiofrance.fr/franceinter/franceinter.m3u8?id=radiofrance"
    TRANSISTOR = {"metadata": {"firstLine": "France Inter"}, "sources": [{"url": STREAM, "isTimeshiftable": True}],
                  "liveApiRule": "live/1/transistor_inter_player"}
    LIVEMETA = {"now": {"firstLine": "La Terre au carr\u00e9", "secondLine": "Un \u00e9pisode", "cover": "abc"}}
    DATA = {"__typename": "Brand", "id": "1", "brand": "franceinter"}

    def setUp(self):
        utils._live_cache.clear()

    def feed(self, mapping):
        def fetch(url, headers=None, timeout=None):
            if url not in mapping:
                raise OSError("404 " + url)
            return mapping[url]
        return mock.patch.object(utils, "fetch_data", side_effect=fetch)

    def test_urls_come_from_the_brand_id(self):
        self.assertEqual(utils.live_url("1"), "https://www.radiofrance.fr/transistor/live/1")
        self.assertEqual(utils.live_url(1101), "https://www.radiofrance.fr/transistor/live/1101")

    def test_stream_and_now_playing(self):
        with self.feed({"https://www.radiofrance.fr/transistor/live/1": self.TRANSISTOR,
                        "https://api.radiofrance.fr/livemeta/live/1/transistor_inter_player": self.LIVEMETA}):
            b = create_item(0, self.DATA)
        self.assertEqual((b.path, b.lazy, b.title, b.artists), (self.STREAM, False, "La Terre au carr\u00e9 (France Inter)", "Un \u00e9pisode"))
        self.assertTrue(b.image.endswith("/pikapi/images/abc"))

    def test_now_playing_failure_still_gives_a_playable_station(self):
        with self.feed({"https://www.radiofrance.fr/transistor/live/1": self.TRANSISTOR}):
            b = create_item(0, self.DATA)
        self.assertEqual((b.path, b.lazy, b.title), (self.STREAM, False, "France Inter"))

    def test_unreachable_lookup_is_resolved_when_played(self):
        data = dict(self.DATA, titleProps={"title": "France Inter"})
        with self.feed({}):
            b = create_item(0, data)
        self.assertEqual((b.title, b.lazy, b.path), ("France Inter", True, utils.live_url("1")))

    def test_without_id_nothing_to_play(self):
        with self.feed({}):
            self.assertIsNone(create_item(0, {"__typename": "Brand", "brand": "x"}).path)

    def test_live_requests_carry_the_site_headers(self):
        with mock.patch.object(utils, "_open", return_value=b"{}") as opened:
            utils.fetch_live("https://www.radiofrance.fr/transistor/live/1")
        self.assertEqual(opened.call_args.args[1], utils.SITE_HEADERS)


class ConceptAndEpisodePages(unittest.TestCase):
    """Shapes taken from real podcast (concept) and episode pages."""

    def concept_page(self):
        item = {"__typename": "Expression", "id": "e", "titleProps": {"title": "Ep", "href": "/franceinter/podcasts/s/ep"},
                "concept": {"id": "c", "title": "Show"}, "duration": 90, "publishedDate": "Lundi 16 novembre 2026",
                "startDate": 1794813730, "manifestation": {"__typename": "ManifestationAudio", "duration": 90}}
        return {"content": {"__typename": "Concept", "id": "c", "title": "Show", "path": "franceinter/podcasts/s",
                            "expressions": {"next": "MjA=", "prev": None, "items": [dict(item, id=str(i)) for i in range(20)]},
                            "pagination": {"lastPage": 200}}, "context": {"station": "franceinter"}}

    def test_cursor_only_expressions_keep_last_page(self):
        top = create_item_from_page(self.concept_page())
        self.assertEqual((len(top.subs), top.pages), (20, (1, 200)))  # was (1, 1): no "next page" entry

    def test_episode_in_concept_list(self):
        top = create_item_from_page(self.concept_page())
        e = create_item(0, top.subs[0], {})
        self.assertEqual((e.title, e.path, e.lazy, e.artists, e.duration),
                         ("Ep", "https://www.radiofrance.fr/transistor/aod/0", True, "Show", 90))
        self.assertEqual(e.release, utils.format_release(1794813730))  # publishedDate is a display string here

    def test_old_model_page_numbers_still_read(self):
        c = create_item(0, {"model": "Concept", "title": "c", "path": "c",
                            "expressions": {"pageNumber": 2, "lastPage": 5, "items": [expression("a"), expression("b")]}})
        self.assertEqual(c.pages, (2, 5))

    def test_episode_page_singular_manifestation(self):
        page = {"content": {"__typename": "Expression", "id": "e",
                            "manifestation": {"__typename": "ManifestationAudio", "id": "m", "url": "https://media/x/main.m4a", "duration": 5},
                            # a related episode's audio embedded in the body must not win
                            "bodyJson": [{"data": {"manifestationUrl": "https://media/x/other.m4a"}}]}}
        self.assertEqual(find_audio_url(page), "https://media/x/main.m4a")
        self.assertFalse(create_item_from_page(page).lazy)


class PlayerEndpoint(unittest.TestCase):
    AOD = {"metadata": {"firstLine": "Journal"}, "sources": [
        {"url": "https://media/x.mp3", "preset": {"name": "stereo", "encoding": "MP3", "bitrate": 128}},
        {"url": "https://media/x.m4a", "preset": {"name": "stereo", "encoding": "AAC", "bitrate": 192}}]}

    def test_best_bitrate_wins(self):
        self.assertEqual(utils.aod_stream_url(self.AOD), "https://media/x.m4a")
        self.assertEqual(utils.aod_stream_url({"sources": [{"url": "https://media/only.mp3"}]}), "https://media/only.mp3")

    def test_no_source_is_an_error(self):
        for answer in ({}, {"sources": []}, {"sources": [{"preset": {}}]}):
            with self.assertRaises(ValueError):
                utils.aod_stream_url(answer)

    def test_episode_without_page_is_not_resolved_through_the_player(self):
        # no href: not published, nothing to play (the live "journal" of the day looks like this)
        self.assertIsNone(create_item(0, expression("x", href="")).path)

    def test_episode_without_id_falls_back_to_its_page(self):
        data = expression("x")
        del data["id"]
        e = create_item(0, data)
        self.assertEqual((e.lazy, e.path), (True, "https://www.radiofrance.fr/franceinter/podcasts/show/x"))


class ThemePage(unittest.TestCase):
    def test_documents_are_the_listing_and_carry_the_paging(self):
        page = {"content": {"__typename": "Theme", "id": "t", "title": "Pouvoir d'achat", "path": "economie/x",
                            "highlights": [], "pagination": {"lastPage": 28},
                            "documents": {"items": [expression(str(i)) for i in range(20)], "next": "MjA=", "prev": None, "total": 543},
                            "children": {"items": []}, "relatedConcepts": [{"__typename": "Concept", "id": "c", "title": "c"}]}}
        top = create_item_from_page(page)
        self.assertEqual((len(top.subs), top.pages), (20, (1, 28)))

    def test_documents_win_over_editorial_highlights(self):
        theme = create_item(0, {"__typename": "Theme", "id": "t", "highlights": [{"__typename": "Highlight", "items": [expression("h1"), expression("h2")]}],
                                "documents": {"items": [expression("d1"), expression("d2"), expression("d3")]}})
        self.assertEqual([s["title"] for s in theme.subs], ["d1", "d2", "d3"])


class SearchTests(unittest.TestCase):
    # what the site's own search page sent for "morizot"
    BROWSER_PAYLOAD = ("W1siX19za3JhbyIsMV0seyJkdXJhdGlvbnMiOjIsImVudGl0aWVzIjozLCJnbG9iYWxBZ2dyZWdhdGlvbnMiOjQsImxpbWl0Q29uY2Vw"
                       "dHMiOjUsInNvcnQiOi0xLCJzdGF0aW9ucyI6NiwidGVybSI6NywieWVhcnMiOjh9LFtdLFtdLGZhbHNlLDYsW10sIm1vcml6b3QiLFtdXQ")
    ARGS = {"durations": [], "entities": [], "globalAggregations": False, "limitConcepts": 6,
            "sort": None, "stations": [], "term": "morizot", "years": []}

    @staticmethod
    def search_expression(id_, title):
        data = {k: v for k, v in expression(id_).items() if k not in ("title", "href")}
        return dict(data, titleProps={"title": title, "href": f"/p/{id_}"})

    def results(self):
        concept = {"__typename": "Concept", "id": "c", "title": "", "text": "Dans l'inexplor\u00e9", "brand": "franceinter",
                   "href": "/franceinter/podcasts/serie"}
        person = {"__typename": "Personality", "id": "p", "titleProps": {"title": "Baptiste Morizot", "href": "/personnes/baptiste-morizot"}}
        return {"concepts": {"items": [concept], "total": 1}, "personalities": {"items": [person], "total": 1},
                "expressionsArticles": {"items": [self.search_expression("e1", "Ep 1"), self.search_expression("e2", "Ep 2")], "total": 42},
                "next": "Mg==", "prev": None, "total": 44}

    def test_payload_is_what_the_browser_sends(self):
        self.assertEqual(utils.remote_payload(self.ARGS), self.BROWSER_PAYLOAD)

    def test_primitives_are_stored_once(self):
        raw = json.loads(utils.base64.urlsafe_b64decode(utils.remote_payload({"a": 6, "b": 6, "c": "x", "d": "x"}) + "=="))
        self.assertEqual(raw[1], {"a": 2, "b": 2, "c": 3, "d": 3})

    def test_request_url_and_headers(self):
        seen = []
        def fetch(url, headers=None, timeout=None):
            seen.append((url, headers))
            return {"type": "result", "result": json.dumps([{"a": 1}, "ok"])}
        with mock.patch.object(utils, "fetch_data", side_effect=fetch):
            page = utils.fetch_search("morizot")
        self.assertEqual(seen[0][0], f"https://www.radiofrance.fr/_app/remote/7lqoro/getSearchItems?payload={self.BROWSER_PAYLOAD}")
        self.assertEqual(seen[0][1]["Referer"], "https://www.radiofrance.fr/recherche?q=morizot")
        self.assertEqual(page["content"], {"a": "ok"})

    def test_remote_failure_is_an_error(self):
        with mock.patch.object(utils, "fetch_data", return_value={"type": "error", "status": 404}):
            with self.assertRaises(ValueError):
                utils.fetch_search("x")

    def test_results_become_concepts_people_then_episodes(self):
        top = create_item_from_page({"content": self.results(), "context": {}})
        self.assertIsInstance(top, utils.Search)
        items = [create_item(i, raw, {}) for i, raw in enumerate(top.subs)]
        self.assertEqual([(i.model.name, i.title) for i in items],
                         [("CONCEPT", "Dans l'inexplor\u00e9"), ("OTHER", "Baptiste Morizot"), ("EXPRESSION", "Ep 1"), ("EXPRESSION", "Ep 2")])
        self.assertTrue(all(i.is_folder() and i.path for i in items[:2]))
        self.assertTrue(all(i.lazy and "/transistor/aod/" in i.path for i in items[2:]))

    def test_old_model_search_still_builds(self):
        old = {"items": {"concepts": {"contents": [{"model": "Concept", "title": "c", "path": "c"}]},
                         "expressions_articles": {"contents": [{"model": "Expression", "title": "e", "href": "/e"}]}}}
        self.assertEqual(len(create_item(0, old).subs), 2)


class Speed(unittest.TestCase):
    BASE = "https://www.radiofrance.fr/pikapi/images/"

    def test_now_playing_has_a_short_timeout_and_the_stream_lookup_does_not(self):
        timeouts = {}
        def fetch(url, headers=None, timeout=None):
            timeouts[url.split("/")[2]] = timeout
            return {"sources": [{"url": "https://s/x.m3u8"}], "liveApiRule": "live/1/r", "now": {"firstLine": "a"}}
        utils._live_cache.clear()
        self.addCleanup(utils._live_cache.clear)  # the live cache is module state: don't leak it into other tests
        with mock.patch.object(utils, "fetch_data", side_effect=fetch):
            create_item(0, {"__typename": "Brand", "id": "1", "brand": "franceinter"})
        self.assertEqual(timeouts, {"www.radiofrance.fr": utils.HTTP_TIMEOUT, "api.radiofrance.fr": utils.LIVEMETA_TIMEOUT})
        self.assertLess(utils.LIVEMETA_TIMEOUT, utils.HTTP_TIMEOUT)

    def test_declared_preset_is_used_smallest_first(self):
        node = {"id": "a", "src": self.BASE + "a", "presets": ["1280x720", "560x315"], "width": 4096, "height": 2299}
        self.assertEqual(utils.image_src(node), self.BASE + "a/560x315")

    def test_thumbnail_size_by_shape_when_no_preset(self):
        self.assertEqual(utils.image_src({"id": "s", "width": 3000, "height": 3000}), self.BASE + "s/200x200")
        self.assertEqual(utils.image_src({"id": "p", "width": 560, "height": 960}), self.BASE + "p/280x480")
        self.assertEqual(utils.image_src({"id": "l", "width": 4096, "height": 2304}), self.BASE + "l/560x315")

    def test_unknown_shape_keeps_the_plain_url(self):
        self.assertEqual(utils.image_src({"id": "b", "width": 4000, "height": 1000}), self.BASE + "b")
        self.assertEqual(utils.image_src({"id": "n"}), self.BASE + "n")
        self.assertEqual(utils.image_src({"src": "https://cdn.example.com/x.jpg", "width": 3000, "height": 3000}), "https://cdn.example.com/x.jpg")

    def test_malformed_presets_are_ignored(self):
        node = {"id": "m", "presets": ["", "big", None, 3], "width": 3000, "height": 3000}
        self.assertEqual(utils.image_src(node), self.BASE + "m/200x200")

    def test_list_items_get_sized_art(self):
        item = create_item(0, expression("e", square={"id": "sq", "width": 3000, "height": 3000},
                                         visual={"id": "v", "width": 4096, "height": 2304}))
        self.assertTrue(item.icon.endswith("/sq/200x200"))
        self.assertTrue(item.image.endswith("/v/560x315"))


class LiveCache(unittest.TestCase):
    def test_failures_are_cached_briefly(self):
        utils._live_cache.clear()
        with mock.patch.object(utils, "fetch_data", side_effect=OSError("404")) as fd:
            for _ in range(3):
                with self.assertRaises(OSError):
                    utils.fetch_live("https://x/live")
        self.assertEqual(fd.call_count, 1)


@unittest.skipUnless(os.environ.get("RF_DATA_JSON"), "set RF_DATA_JSON to a downloaded https://www.radiofrance.fr/__data.json")
class RealHomePage(unittest.TestCase):
    def test_every_block_and_child_builds(self):
        with open(os.environ["RF_DATA_JSON"]) as f:
            page = expand_json(f.read())
        ctx = page["context"]
        with mock.patch.object(utils, "fetch_live", side_effect=OSError("offline")):
            top = create_item_from_page(page)
            self.assertGreater(len(top.subs), 0)
            playable = 0
            for i, raw in enumerate(top.subs):
                block = create_item(i, raw, ctx)
                self.assertIsInstance(block, Item, block if not isinstance(block, Item) else "")
                for j, raw_sub in enumerate(block.subs):
                    sub = create_item(j, raw_sub, ctx)
                    self.assertIsInstance(sub, Item, sub if not isinstance(sub, Item) else "")
                    playable += (not sub.is_folder() and sub.path is not None)
            self.assertGreater(playable, 0)


@unittest.skipUnless(os.environ.get("RF_CONCEPT_JSON") and os.environ.get("RF_EPISODE_JSON"),
                     "set RF_CONCEPT_JSON and RF_EPISODE_JSON to downloaded <podcast>/__data.json and <episode>/__data.json")
class RealPodcastAndEpisode(unittest.TestCase):
    def test_podcast_lists_episodes_and_episode_resolves(self):
        with open(os.environ["RF_CONCEPT_JSON"]) as f:
            top = create_item_from_page(expand_json(f.read()))
        self.assertGreater(len(top.subs), 0)
        self.assertGreater(top.pages[1], 1)
        first = create_item(0, top.subs[0], {})
        self.assertTrue(first.lazy and first.path)
        with open(os.environ["RF_EPISODE_JSON"]) as f:
            url = find_audio_url(expand_json(f.read()))
        self.assertTrue(url and url.startswith("https://"), url)


@unittest.skipUnless(os.environ.get("RF_SEARCH_HAR"), "set RF_SEARCH_HAR to a browser HAR of a search for 'morizot'")
class RealSearch(unittest.TestCase):
    def test_encoder_and_results_against_the_capture(self):
        from urllib.parse import parse_qs, urlparse
        with open(os.environ["RF_SEARCH_HAR"]) as f:
            entries = json.load(f)["log"]["entries"]
        call = next(e for e in entries if "getSearchItems" in e["request"]["url"])
        sent = parse_qs(urlparse(call["request"]["url"]).query)["payload"][0]
        self.assertEqual(utils.remote_payload(SearchTests.ARGS), sent)
        answer = json.loads(call["response"]["content"]["text"])
        top = create_item_from_page({"content": utils.devalue_parse(json.loads(answer["result"])), "context": {}})
        items = [create_item(i, raw, {}) for i, raw in enumerate(top.subs)]
        self.assertGreater(len(items), 2)
        for item in items:
            self.assertIsInstance(item, Item, item if not isinstance(item, Item) else "")
            self.assertTrue(item.title)
            self.assertTrue(item.path)


if __name__ == "__main__":
    unittest.main()
