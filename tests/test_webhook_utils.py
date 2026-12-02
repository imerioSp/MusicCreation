import base64
import json
import unittest
from unittest.mock import Mock

from tests.support._test_env import ensure_vercel_bot_on_path, install_test_env

install_test_env()
ensure_vercel_bot_on_path()

from api.webhook_utils import gh_get_json_content, is_translation_idea, mutate_github_json_with_retry, resolve_artist_name


class TestWebhookUtils(unittest.TestCase):
    def test_resolve_artist_name(self):
        self.assertEqual(resolve_artist_name({"channel": "ItPhonk"}), "ItPhonk")
        self.assertEqual(resolve_artist_name({"artist_name": "spim ai project"}), "spim ai project")
        self.assertEqual(resolve_artist_name({}), "spim ai project")

    def test_is_translation_idea(self):
        self.assertTrue(is_translation_idea({"channel": "spim ai project (Traduzioni)"}))
        self.assertTrue(is_translation_idea({"channel": "Translations"}))
        self.assertFalse(is_translation_idea({"channel": "ItPhonk"}))

    def test_mutate_github_json_with_retry_updates_and_clears_cache(self):
        payload = [{"id": "1", "status": "pending"}]
        content = base64.b64encode(json.dumps(payload).encode("utf-8")).decode("utf-8")
        get_r = Mock()
        get_r.json.return_value = {"sha": "sha1", "content": content}
        get_r.raise_for_status.return_value = None
        put_r = Mock(status_code=200)
        put_r.raise_for_status.return_value = None
        http_get = Mock(return_value=get_r)
        http_put = Mock(return_value=put_r)
        clear = Mock()

        def mut(items):
            items[0]["status"] = "approved"
            return items[0], True

        out = mutate_github_json_with_retry(
            "https://api.test/x.json",
            mut,
            "msg",
            http_get=http_get,
            http_put=http_put,
            gh_headers=lambda: {"A": "B"},
            clear_read_cache=clear,
            retries=2,
        )

        self.assertEqual(out["status"], "approved")
        clear.assert_called_once()
        sent = json.loads(base64.b64decode(http_put.call_args.kwargs["json"]["content"]).decode("utf-8"))
        self.assertEqual(sent[0]["status"], "approved")

    def test_mutate_github_json_with_retry_conflict_then_success(self):
        payload = [{"id": "1", "status": "pending"}]
        content = base64.b64encode(json.dumps(payload).encode("utf-8")).decode("utf-8")
        get_r = Mock()
        get_r.json.return_value = {"sha": "sha1", "content": content}
        get_r.raise_for_status.return_value = None
        conflict = Mock(status_code=409)
        ok = Mock(status_code=200)
        ok.raise_for_status.return_value = None
        http_put = Mock(side_effect=[conflict, ok])
        sleeps = []

        out = mutate_github_json_with_retry(
            "https://api.test/x.json",
            lambda items: (items.__setitem__(0, {**items[0], "status": "approved"}) or items[0], True),
            "msg",
            http_get=Mock(return_value=get_r),
            http_put=http_put,
            gh_headers=lambda: {},
            clear_read_cache=Mock(),
            retries=3,
            sleep_fn=sleeps.append,
        )

        self.assertEqual(out["status"], "approved")
        self.assertEqual(http_put.call_count, 2)
        self.assertEqual(sleeps, [0.6])

    def test_gh_get_json_content(self):
        payload = {"a": 1}
        content = base64.b64encode(json.dumps(payload).encode("utf-8")).decode("utf-8")
        r = Mock()
        r.json.return_value = {"content": content}
        r.raise_for_status.return_value = None
        out = gh_get_json_content("u", http_get=Mock(return_value=r), gh_headers=lambda: {"H": "1"})
        self.assertEqual(out, payload)

    def _blob_response(self, payload):
        blob = Mock()
        blob.json.return_value = {
            "content": base64.b64encode(json.dumps(payload).encode("utf-8")).decode("utf-8")
        }
        blob.raise_for_status.return_value = None
        return blob

    def test_gh_get_json_content_falls_back_to_git_blob_when_content_missing(self):
        payload = {"big": True}
        contents = Mock()
        contents.json.return_value = {
            "sha": "abc123",
            "git_url": "https://api.test/repos/o/r/git/blobs/abc123",
        }
        contents.raise_for_status.return_value = None
        http_get = Mock(side_effect=[contents, self._blob_response(payload)])

        out = gh_get_json_content(
            "https://api.test/repos/o/r/contents/history.json",
            http_get=http_get,
            gh_headers=lambda: {"H": "1"},
        )

        self.assertEqual(out, payload)
        self.assertEqual(http_get.call_count, 2)
        self.assertEqual(
            http_get.call_args_list[1].args[0],
            "https://api.test/repos/o/r/git/blobs/abc123",
        )
        self.assertEqual(http_get.call_args_list[1].kwargs["headers"], {"H": "1"})

    def test_gh_get_json_content_falls_back_with_derived_blob_url(self):
        payload = [{"a": 1}]
        contents = Mock()
        contents.json.return_value = {"sha": "deadbeef"}
        contents.raise_for_status.return_value = None
        http_get = Mock(side_effect=[contents, self._blob_response(payload)])

        out = gh_get_json_content(
            "https://api.test/repos/o/r/contents/pending_emails.json",
            http_get=http_get,
            gh_headers=lambda: {},
        )

        self.assertEqual(out, payload)
        self.assertEqual(
            http_get.call_args_list[1].args[0],
            "https://api.test/repos/o/r/git/blobs/deadbeef",
        )

    def test_gh_get_json_content_empty_content_uses_blob(self):
        payload = {"a": 2}
        contents = Mock()
        contents.json.return_value = {
            "content": "",
            "sha": "sha2",
            "git_url": "https://api.test/repos/o/r/git/blobs/sha2",
        }
        contents.raise_for_status.return_value = None
        http_get = Mock(side_effect=[contents, self._blob_response(payload)])

        out = gh_get_json_content(
            "https://api.test/repos/o/r/contents/x.json",
            http_get=http_get,
            gh_headers=lambda: {},
        )

        self.assertEqual(out, payload)
        self.assertEqual(http_get.call_count, 2)

    def test_gh_get_json_content_raises_without_content_or_blob(self):
        contents = Mock()
        contents.json.return_value = {}
        contents.raise_for_status.return_value = None
        http_get = Mock(return_value=contents)

        with self.assertRaises(ValueError):
            gh_get_json_content(
                "https://api.test/repos/o/r/contents/x.json",
                http_get=http_get,
                gh_headers=lambda: {},
            )
        http_get.assert_called_once()


if __name__ == "__main__":
    unittest.main()
