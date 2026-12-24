import os
import unittest
from unittest.mock import patch

import notion_client as nc


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}

    def json(self):
        return self._payload


class FakeHTTP:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, headers=None, json=None, timeout=None):
        self.calls.append({"method": method, "url": url, "headers": headers, "json": json})
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _client(http, *, token="tok_test", db="db_test", sleep=None, retries=2):
    return nc.NotionClient(
        token=token,
        database_id=db,
        http=http,
        sleep=sleep or (lambda _s: None),
        retries=retries,
    )


class TestConfiguration(unittest.TestCase):
    def test_not_configured_sync_is_noop(self):
        with patch.dict(os.environ, {nc.TOKEN_ENV: "", nc.DATABASE_ENV: ""}, clear=False):
            self.assertFalse(nc.is_configured())
            self.assertEqual(nc.sync_proposal({"id": "p1", "title": "x"}), {})

    def test_configured_with_token_and_db(self):
        self.assertTrue(nc.is_configured("t", "d"))
        self.assertFalse(nc.is_configured("t", ""))


class TestBuildProperties(unittest.TestCase):
    def test_maps_semantic_record(self):
        props = nc.build_properties(
            {
                "name": "channel_b-2026-12-12-titolo",
                "video_id": "p1",
                "title": "Titolo YouTube",
                "description": "Descrizione",
                "tags": ["a", "b"],
                "published_at": "2026-12-12T10:00:00+00:00",
                "scheduled_at": "2026-12-13",
                "youtube_url": "https://youtube.com/shorts/abc",
                "drive_url": "https://drive.google.com/file/d/x",
                "channel": "Channel B",
                "language": "IT",
                "monetization": "Da verificare",
                "note": "nota",
                "publish_status": "Proposto",
            }
        )
        self.assertEqual(props["Name"]["title"][0]["text"]["content"], "channel_b-2026-12-12-titolo")
        self.assertEqual(props["Video ID"]["rich_text"][0]["text"]["content"], "p1")
        self.assertEqual(props["Tag"]["rich_text"][0]["text"]["content"], "a, b")
        self.assertEqual(props["Canale"]["select"]["name"], "Channel B")
        self.assertEqual(props["Lingua"]["select"]["name"], "IT")
        self.assertEqual(props["Stato Monetizzazione"]["status"]["name"], "Da verificare")
        self.assertEqual(props["Stato Pubblicazione"]["status"]["name"], "Proposto")
        self.assertEqual(props["Link YouTube"]["url"], "https://youtube.com/shorts/abc")

    def test_invalid_url_and_date_omitted(self):
        props = nc.build_properties({"youtube_url": "non-un-url", "published_at": "ieri"})
        self.assertNotIn("Link YouTube", props)
        self.assertNotIn("Data Pubblicazione", props)

    def test_long_rich_text_is_chunked(self):
        props = nc.build_properties({"description": "x" * 2001})
        chunks = props["Descrizione"]["rich_text"]
        self.assertEqual(len(chunks), 2)
        self.assertEqual(len(chunks[0]["text"]["content"]), 2000)
        self.assertEqual(len(chunks[1]["text"]["content"]), 1)


class TestUpsert(unittest.TestCase):
    def test_create_when_missing(self):
        http = FakeHTTP(
            [
                FakeResponse(200, {"results": []}),
                FakeResponse(200, {"id": "page-1"}),
            ]
        )
        res = _client(http).upsert("p1", {"Name": {"title": []}})
        self.assertEqual(res, {"action": "created", "page_id": "page-1"})
        self.assertIn("/databases/db_test/query", http.calls[0]["url"])
        self.assertEqual(http.calls[1]["method"], "POST")
        self.assertEqual(http.calls[1]["json"]["parent"], {"database_id": "db_test"})

    def test_update_when_existing(self):
        http = FakeHTTP(
            [
                FakeResponse(200, {"results": [{"id": "page-9"}]}),
                FakeResponse(200, {}),
            ]
        )
        res = _client(http).upsert("p1", {"Name": {"title": []}})
        self.assertEqual(res, {"action": "updated", "page_id": "page-9"})
        self.assertEqual(http.calls[1]["method"], "PATCH")
        self.assertIn("/pages/page-9", http.calls[1]["url"])

    def test_missing_video_id_raises(self):
        with self.assertRaises(nc.NotionError):
            _client(FakeHTTP([])).upsert("", {})

    def test_retry_on_503_then_success(self):
        sleeps = []
        http = FakeHTTP(
            [
                FakeResponse(503),
                FakeResponse(200, {"results": []}),
                FakeResponse(200, {"id": "page-2"}),
            ]
        )
        res = _client(http, sleep=sleeps.append).upsert("p1", {})
        self.assertEqual(res["page_id"], "page-2")
        self.assertEqual(len(sleeps), 1)

    def test_retry_on_network_error_then_success(self):
        http = FakeHTTP(
            [
                ConnectionError("boom"),
                FakeResponse(200, {"results": []}),
                FakeResponse(200, {"id": "page-3"}),
            ]
        )
        res = _client(http).upsert("p1", {})
        self.assertEqual(res["page_id"], "page-3")

    def test_http_error_does_not_leak_token(self):
        token = "secret-token-xyz"
        http = FakeHTTP([FakeResponse(401)])
        with self.assertRaises(nc.NotionError) as ctx:
            _client(http, token=token).query()
        self.assertNotIn(token, str(ctx.exception))
        self.assertIn("401", str(ctx.exception))

    def test_network_error_after_retries(self):
        http = FakeHTTP([ConnectionError("a"), ConnectionError("b"), ConnectionError("c")])
        with self.assertRaises(nc.NotionError) as ctx:
            _client(http, retries=2).query()
        self.assertIn("rete", str(ctx.exception))


class TestHighLevel(unittest.TestCase):
    def _page(self):
        return {
            "id": "page-1",
            "properties": {
                "Name": {"title": [{"plain_text": "channel_b-2026-12-12-x"}]},
                "Titolo YouTube": {"rich_text": [{"plain_text": "Titolo da Notion"}]},
                "Descrizione": {"rich_text": [{"plain_text": "Desc da Notion"}]},
                "Tag": {"rich_text": [{"plain_text": "a, b"}]},
            },
        }

    def test_sync_proposal_ok_metadata(self):
        http = FakeHTTP([FakeResponse(200, {"results": []}), FakeResponse(200, {"id": "page-1"})])
        meta = nc.sync_proposal(
            {"id": "p1", "title": "Titolo", "artist": "Channel B", "status": "pending"},
            client=_client(http),
        )
        self.assertEqual(meta["notion_sync_status"], "ok")
        self.assertEqual(meta["notion_page_id"], "page-1")
        self.assertEqual(meta["notion_sync_action"], "created")
        self.assertIn("notion_synced_at", meta)

    def test_sync_proposal_failure_is_soft(self):
        http = FakeHTTP([FakeResponse(500), FakeResponse(500), FakeResponse(500)])
        meta = nc.sync_proposal(
            {"id": "p1", "title": "Titolo", "status": "pending"},
            client=_client(http, retries=2),
        )
        self.assertEqual(meta["notion_sync_status"], "failed")
        self.assertIn("notion_sync_error", meta)

    def test_get_editorial_extracts_fields(self):
        http = FakeHTTP([FakeResponse(200, {"results": [self._page()]})])
        editorial = _client(http).get_editorial("p1")
        self.assertEqual(editorial["yt_title"], "Titolo da Notion")
        self.assertEqual(editorial["yt_description"], "Desc da Notion")
        self.assertEqual(editorial["tags"], ["a", "b"])

    def test_apply_editorial_overrides(self):
        http = FakeHTTP([FakeResponse(200, {"results": [self._page()]})])
        proposal = {"id": "p1", "title": "Vecchio", "copies": {"yt_description": "vecchia"}}
        updated = nc.apply_editorial_overrides(proposal, client=_client(http))
        self.assertEqual(updated["title"], "Titolo da Notion")
        self.assertEqual(updated["copies"]["yt_title"], "Titolo da Notion")
        self.assertEqual(updated["copies"]["yt_description"], "Desc da Notion")
        self.assertEqual(updated["tags"], ["a", "b"])

    def test_proposal_record_maps_channel_and_status(self):
        record = nc.proposal_record(
            {
                "id": "p1",
                "title": "Titolo",
                "artist": "Channel B",
                "status": "pending",
                "copies": {"yt_title": "YT", "yt_description": "D"},
            }
        )
        self.assertEqual(record["channel"], "Channel B")
        self.assertEqual(record["publish_status"], "Proposto")
        self.assertEqual(record["video_id"], "p1")
        self.assertEqual(record["title"], "YT")


if __name__ == "__main__":
    unittest.main()
