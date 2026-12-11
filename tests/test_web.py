import http.client
import json
import os
import unittest
from threading import Event, Thread
from unittest.mock import patch

from salesbench.service import Settings
from salesbench.web import Handler, Jobs, ThreadingHTTPServer


class WebTests(unittest.TestCase):
    def test_isolated_history_cancellation_and_download(self):
        started = Event()

        def run(question, variant, dataset, settings):
            started.set()
            if settings.cancel.wait(3):
                return {"status": "canceled", "metrics": {"known_input_tokens": 70}}
            return {"status": "incomplete"}

        with (patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}),
              patch("salesbench.web.run", side_effect=run),
              ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server):
            server.jobs = Jobs(Settings("test-model", "https://example.test"))
            thread = Thread(target=server.serve_forever)
            thread.start()

            def request(method, path, cookie=None, body=None):
                connection = http.client.HTTPConnection(*server.server_address, timeout=5)
                headers = {"X-Salesbench": "1"}
                if cookie:
                    headers["Cookie"] = cookie
                raw = json.dumps(body) if body is not None else None
                try:
                    connection.request(method, path, raw, headers)
                    response = connection.getresponse()
                    return response.status, dict(response.getheaders()), response.read()
                finally:
                    connection.close()

            try:
                status, headers, page = request("GET", "/")
                self.assertEqual(status, 200)
                self.assertIn(b'id="question"', page)
                owner = headers["Set-Cookie"].split(";")[0]
                outsider = request("GET", "/")[1]["Set-Cookie"].split(";")[0]
                status, _, reply = request("POST", "/api/jobs", owner, {
                    "question": "Сколько заказов?", "variant": "mas2", "dataset": "fixture",
                })
                self.assertEqual(status, 202)
                self.assertTrue(started.wait(2))
                key = json.loads(reply)["id"]
                path = "/api/jobs/" + key
                self.assertEqual(request("GET", path, outsider)[0], 404)
                self.assertEqual(request("GET", "/api/jobs", outsider)[2], b"[]")
                self.assertEqual(json.loads(request("GET", path, owner)[2])["state"], "running")
                self.assertEqual(request("POST", path + "/cancel", owner, {})[0], 202)
                server.jobs.pool.shutdown(wait=True)
                self.assertEqual(json.loads(request("GET", path, owner)[2])["state"], "canceled")
                status, headers, download = request("GET", path + "/download", owner)
                self.assertEqual(status, 200)
                self.assertIn("attachment", headers["Content-Disposition"])
                self.assertEqual(json.loads(download)["metrics"]["known_input_tokens"], 70)
            finally:
                server.shutdown()
                thread.join()
                server.jobs.pool.shutdown(wait=True)
