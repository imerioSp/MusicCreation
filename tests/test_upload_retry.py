import os
import tempfile
import unittest
from unittest.mock import MagicMock

from tests.support._test_env import install_test_env

install_test_env()

from googleapiclient.errors import HttpError
import main as m


def _http_error(status):
    resp = MagicMock()
    resp.status = status
    resp.reason = "test"
    return HttpError(resp, b'{"error": {"message": "test"}}')


class TestUploadRetry(unittest.TestCase):
    def setUp(self):
        fd, self.mp4 = tempfile.mkstemp(suffix=".mp4")
        os.write(fd, b"\x00" * 16)
        os.close(fd)

    def tearDown(self):
        os.remove(self.mp4)

    def test_quota_error_is_not_retried_with_second_upload(self):
        yt = MagicMock()
        yt.videos().insert.return_value.next_chunk.side_effect = _http_error(403)
        yt.videos().insert.reset_mock()
        with self.assertRaises(HttpError):
            m._upload_single_video(yt, self.mp4, "T", "D", [], enable_monetization=False)
        self.assertEqual(yt.videos().insert.call_count, 1)

    def test_400_falls_back_without_subscriptions_feed(self):
        yt = MagicMock()
        yt.videos().insert.return_value.next_chunk.side_effect = [_http_error(400), (None, {"id": "vid_fb"})]
        yt.videos().insert.reset_mock()
        vid = m._upload_single_video(yt, self.mp4, "T", "D", [], enable_monetization=False)
        self.assertEqual(vid, "vid_fb")
        self.assertEqual(yt.videos().insert.call_count, 2)
        body = yt.videos().insert.call_args.kwargs["body"]
        self.assertNotIn("publishToSubscriptionsFeed", body["status"])

    def test_angle_brackets_removed_from_title_and_description(self):
        yt = MagicMock()
        yt.videos().insert.return_value.next_chunk.return_value = (None, {"id": "vid_ok"})
        m._upload_single_video(yt, self.mp4, "Titolo <3 >>", "Testo <b>x</b>", [], enable_monetization=False)
        body = yt.videos().insert.call_args.kwargs["body"]
        self.assertNotRegex(body["snippet"]["title"], "[<>]")
        self.assertNotRegex(body["snippet"]["description"], "[<>]")


if __name__ == "__main__":
    unittest.main()
