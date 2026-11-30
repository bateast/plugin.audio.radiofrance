"""utils._open: real urllib against a local server, and the requests fallback."""
import gzip
import http.server
import os
import ssl
import subprocess
import sys
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import utils

seen = []


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        seen.append(dict(self.headers))
        if self.path == "/404":
            return self.send_error(404)
        if self.path == "/403":
            return self.send_error(403)
        body, headers = b'{"title": "Les \xc3\xa9missions"}', {"Content-Type": "application/json"}
        if self.path == "/gzip":
            body, headers["Content-Encoding"] = gzip.compress(body), "gzip"
        self.send_response(200)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class Http(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        seen.clear()

    def test_gzip_body_is_decompressed_and_decoded(self):
        self.assertEqual(utils.fetch_data(self.base + "/gzip"), {"title": "Les \u00e9missions"})
        self.assertEqual(utils.fetch_text(self.base + "/gzip"), '{"title": "Les \u00e9missions"}')

    def test_plain_body_works_too(self):
        self.assertEqual(utils.fetch_data(self.base + "/plain"), {"title": "Les \u00e9missions"})

    def test_request_asks_for_gzip_and_carries_the_given_headers(self):
        utils.fetch_data(self.base + "/gzip", utils.SITE_HEADERS)
        self.assertEqual(seen[0]["Accept-Encoding"], "gzip")
        self.assertEqual(seen[0]["Referer"], utils.SITE_HEADERS["Referer"])
        self.assertEqual(seen[0]["Origin"], utils.SITE_HEADERS["Origin"])
        self.assertNotIn("Python-urllib", seen[0]["User-Agent"])

    def test_http_errors_are_raised_not_retried(self):
        with mock.patch.object(utils, "_open_with_requests") as fallback:
            with self.assertRaises(urllib.error.HTTPError) as caught:
                utils.fetch_text(self.base + "/404")
        self.assertEqual(caught.exception.code, 404)
        fallback.assert_not_called()

    def test_refused_request_is_retried_with_requests(self):
        notes = []
        with mock.patch.object(utils, "_open_with_requests", return_value=b'{"ok": 1}') as fallback, \
                mock.patch.object(utils, "log_hook", notes.append):
            self.assertEqual(utils.fetch_data(self.base + "/403", {"X": "y"}, 7), {"ok": 1})
        fallback.assert_called_once_with(self.base + "/403", {"X": "y"}, 7)
        self.assertIn("403", notes[0])

    def test_unverifiable_certificate_falls_back_to_requests(self):
        error = urllib.error.URLError(ssl.SSLCertVerificationError("unable to get local issuer certificate"))
        with mock.patch.object(urllib.request, "urlopen", side_effect=error), \
                mock.patch.object(utils, "_open_with_requests", return_value=b"{}") as fallback:
            self.assertEqual(utils.fetch_data("https://www.radiofrance.fr/x"), {})
        fallback.assert_called_once()

    def test_other_network_errors_are_raised(self):
        with mock.patch.object(urllib.request, "urlopen", side_effect=urllib.error.URLError("no route to host")), \
                mock.patch.object(utils, "_open_with_requests") as fallback:
            with self.assertRaises(urllib.error.URLError):
                utils.fetch_data("https://www.radiofrance.fr/x")
        fallback.assert_not_called()

    def test_time_split_of_the_last_request_is_recorded(self):
        utils.last_http.clear()
        utils.fetch_data(self.base + "/gzip")
        self.assertEqual(set(utils.last_http), {"headers", "body"})
        self.assertTrue(all(v >= 0 for v in utils.last_http.values()))

    def test_timeout_is_passed_to_urllib(self):
        with mock.patch.object(urllib.request, "urlopen", side_effect=OSError("stop")) as urlopen:
            with self.assertRaises(OSError):
                utils.fetch_data(self.base + "/plain", None, 3)
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 3)


class StartupCost(unittest.TestCase):
    def test_importing_the_add_on_does_not_import_what_most_runs_never_use(self):
        # requests (+ urllib3, idna, certifi...) was ~80% of the start-up time; the network stack and the thread
        # pool are about 45% of what remains and are not needed by a run served from the cache or a playback
        here = os.path.dirname(__file__)
        code = "\n".join([
            "import sys",
            f"sys.path.insert(0, {os.path.join(here, '..')!r})",
            f"sys.path.insert(0, {here!r})",
            "import kodi_stubs; kodi_stubs.install()",
            "import default",
            "heavy = [m for m in ('requests', 'urllib.request', 'ssl', 'concurrent.futures') if m in sys.modules]",
            "assert not heavy, 'imported at start-up: ' + ', '.join(heavy)",
            "print('ok')",
        ])
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertEqual(result.stdout.strip(), "ok", result.stderr)


if __name__ == "__main__":
    unittest.main()
