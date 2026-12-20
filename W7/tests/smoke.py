"""Run the public scenarios against a running web host."""

import json
import os
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen


class PublicStackBehavior(unittest.TestCase):
    def setUp(self):
        self.origin = os.environ.get("CAREER_WEB_URL", "http://127.0.0.1:5173").rstrip("/")

    def request(self, path, body=None):
        request = Request(self.origin + path)
        if body is not None:
            request = Request(
                self.origin + path,
                data=json.dumps(body).encode(),
                headers={"Content-Type": "application/json"},
            )
        with urlopen(request, timeout=100) as response:
            return response.read(), response.headers.get_content_type()

    def test_given_public_origin_when_user_opens_it_then_web_and_api_are_available(self):
        _, content_type = self.request("/")
        self.assertEqual(content_type, "text/html")
        health, _ = self.request("/healthz")
        self.assertEqual(json.loads(health)["status"], "ok")
        catalog, _ = self.request("/api/v1/professions")
        professions = json.loads(catalog)["professions"]
        self.assertEqual(
            {profession["id"] for profession in professions},
            {"quality", "cnc", "welder", "warehouse", "accounting"},
        )
        self.assertTrue(all(profession["trial"]["options"] for profession in professions))

    def test_given_interests_when_submitted_then_suggestions_link_to_the_catalog(self):
        catalog, _ = self.request("/api/v1/professions")
        valid_ids = {item["id"] for item in json.loads(catalog)["professions"]}
        payload, content_type = self.request(
            "/api/v1/recommendations",
            {"question": "Мне нравится проверять детали по чертежу и замечать расхождения."},
        )
        self.assertEqual(content_type, "application/json")
        result = json.loads(payload)
        self.assertTrue(result["answer"].strip())
        self.assertTrue(result["profession_ids"])
        self.assertLessEqual(set(result["profession_ids"]), valid_ids)
        expected_mode = os.environ.get("CAREER_EXPECTED_MODE")
        if expected_mode:
            self.assertEqual(result["mode"], expected_mode)
        else:
            self.assertIn(result["mode"], {"ai", "demo"})

    def test_given_blank_interests_when_submitted_then_api_rejects_the_request(self):
        with self.assertRaises(HTTPError) as error:
            self.request("/api/v1/recommendations", {"question": "   "})
        self.assertEqual(error.exception.code, 422)


if __name__ == "__main__":
    unittest.main()
