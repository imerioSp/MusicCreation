import os
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("GOOGLE_API_KEY", "test-key")
os.environ.setdefault("TELEGRAM_TOKEN", "123456:TESTTOKEN")
os.environ.setdefault("TELEGRAM_CHAT_ID", "999999")

import comments_monitor as cm
import send_comment_reply as scr


class TestCommentsMonitor(unittest.TestCase):
    def test_fetch_youtube_new_comments_filters_own_and_seen(self):
        mock_yt = MagicMock()
        mock_yt.channels().list().execute.return_value = {"items": [{"id": "CH_SELF"}]}
        mock_yt.commentThreads().list().execute.return_value = {
            "items": [
                {
                    "snippet": {
                        "topLevelComment": {
                            "id": "c_own",
                            "snippet": {
                                "authorChannelId": {"value": "CH_SELF"},
                                "authorDisplayName": "ItPhonk",
                                "videoId": "v1",
                                "textOriginal": "Grazie a tutti!",
                            },
                        }
                    }
                },
                {
                    "snippet": {
                        "topLevelComment": {
                            "id": "c_fan",
                            "snippet": {
                                "authorChannelId": {"value": "CH_FAN"},
                                "authorDisplayName": "Marco",
                                "videoId": "v1",
                                "textOriginal": "Fate una versione in ceco?",
                            },
                        }
                    }
                },
            ]
        }
        seen = {"c_already"}
        with patch("comments_monitor.yac.get_youtube_service", return_value=mock_yt):
            out = cm.fetch_youtube_new_comments("itphonk", seen)

        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["id"], "yt_c_fan")
        self.assertIn("c_own", seen)

    @patch("comments_monitor.client.models.generate_content")
    def test_evaluate_comment_with_smm_returns_reply(self, mock_gen):
        mock_gen.return_value.parsed = cm.CommentReplyDecision(
            should_reply=True,
            category="request_idea_lang",
            reason_it="Chiede una nuova versione linguistica",
            reply_text="Bella idea! Ce lo segniamo per i prossimi drop 🔥",
        )
        dec = cm.evaluate_comment_with_smm({
            "platform": "youtube",
            "channel": "spim",
            "artist": "spim ai project",
            "author": "Luca",
            "text": "Lo fate anche in spagnolo?",
        })
        self.assertTrue(dec.should_reply)
        self.assertIn("prossimi drop", dec.reply_text)

    @patch("send_comment_reply.yac.get_youtube_service")
    def test_send_reply_to_youtube_inserts_comment(self, mock_get_yt):
        mock_yt = MagicMock()
        mock_get_yt.return_value = mock_yt
        dest = scr.send_reply_to_platform({
            "platform": "youtube",
            "channel": "itphonk",
            "raw_comment_id": "c_fan",
            "reply_text": "Spacca tantissimo, grazie del supporto!",
        })
        self.assertEqual(dest, "YouTube")
        mock_yt.comments().insert.assert_called_once()



    def test_fetch_youtube_new_comments_skips_prefixed_seen_id(self):
        mock_yt = MagicMock()
        mock_yt.channels().list().execute.return_value = {"items": [{"id": "CH_SELF"}]}
        mock_yt.commentThreads().list().execute.return_value = {
            "items": [{
                "snippet": {
                    "topLevelComment": {
                        "id": "c_seen_before",
                        "snippet": {
                            "authorChannelId": {"value": "CH_FAN"},
                            "authorDisplayName": "Fan",
                            "videoId": "v1",
                            "textOriginal": "Bellissimo brano!",
                        },
                    }
                }
            }]
        }
        seen = {"yt_c_seen_before"}
        with patch("comments_monitor.yac.get_youtube_service", return_value=mock_yt):
            out = cm.fetch_youtube_new_comments("itphonk", seen)
        self.assertEqual(out, [])


    def test_fetch_youtube_skips_comment_already_replied_by_owner_inline(self):
        mock_yt = MagicMock()
        mock_yt.channels().list().execute.return_value = {"items": [{"id": "CH_SELF"}]}
        mock_yt.commentThreads().list().execute.return_value = {
            "items": [
                {
                    "snippet": {
                        "totalReplyCount": 1,
                        "topLevelComment": {
                            "id": "c_replied",
                            "snippet": {
                                "authorChannelId": {"value": "CH_FAN"},
                                "authorDisplayName": "Luca",
                                "videoId": "v1",
                                "textOriginal": "Bellissima traccia!",
                            },
                        },
                    },
                    "replies": {
                        "comments": [
                            {"snippet": {"authorChannelId": {"value": "CH_SELF"}, "textOriginal": "Grazie!"}}
                        ]
                    },
                }
            ]
        }
        seen = set()
        with patch("comments_monitor.yac.get_youtube_service", return_value=mock_yt):
            out = cm.fetch_youtube_new_comments("itphonk", seen)

        self.assertEqual(out, [])
        self.assertIn("yt_c_replied", seen)

    def test_fetch_youtube_skips_comment_replied_by_owner_beyond_inline_replies(self):
        mock_yt = MagicMock()
        mock_yt.channels().list().execute.return_value = {"items": [{"id": "CH_SELF"}]}
        mock_yt.commentThreads().list().execute.return_value = {
            "items": [
                {
                    "snippet": {
                        "totalReplyCount": 6,
                        "topLevelComment": {
                            "id": "c_many_replies",
                            "snippet": {
                                "authorChannelId": {"value": "CH_FAN1"},
                                "authorDisplayName": "Anna",
                                "videoId": "v1",
                                "textOriginal": "Uscirà su Spotify?",
                            },
                        },
                    },
                    "replies": {
                        "comments": [
                            {"snippet": {"authorChannelId": {"value": "CH_FAN2"}, "textOriginal": "Spero di sì!"}}
                        ]
                    },
                }
            ]
        }
        mock_yt.comments().list().execute.return_value = {
            "items": [
                {"snippet": {"authorChannelId": {"value": "CH_FAN2"}, "textOriginal": "Spero di sì!"}},
                {"snippet": {"authorChannelId": {"value": "CH_SELF"}, "textOriginal": "Già live su Spotify!"}},
            ]
        }
        seen = set()
        with patch("comments_monitor.yac.get_youtube_service", return_value=mock_yt):
            out = cm.fetch_youtube_new_comments("spim", seen)

        self.assertEqual(out, [])
        self.assertIn("yt_c_many_replies", seen)

    def test_fetch_youtube_keeps_comment_with_replies_only_from_other_users(self):
        mock_yt = MagicMock()
        mock_yt.channels().list().execute.return_value = {"items": [{"id": "CH_SELF"}]}
        mock_yt.commentThreads().list().execute.return_value = {
            "items": [
                {
                    "snippet": {
                        "totalReplyCount": 1,
                        "topLevelComment": {
                            "id": "c_unanswered",
                            "snippet": {
                                "authorChannelId": {"value": "CH_FAN1"},
                                "authorDisplayName": "Giulia",
                                "videoId": "v1",
                                "textOriginal": "Come si chiama il synth?",
                            },
                        },
                    },
                    "replies": {
                        "comments": [
                            {"snippet": {"authorChannelId": {"value": "CH_FAN2"}, "textOriginal": "Interessa anche a me"}}
                        ]
                    },
                }
            ]
        }
        seen = set()
        with patch("comments_monitor.yac.get_youtube_service", return_value=mock_yt):
            out = cm.fetch_youtube_new_comments("spim", seen)

        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["id"], "yt_c_unanswered")

    def test_fetch_youtube_keeps_comment_when_extra_replies_have_no_owner(self):
        mock_yt = MagicMock()
        mock_yt.channels().list().execute.return_value = {"items": [{"id": "CH_SELF"}]}
        mock_yt.commentThreads().list().execute.return_value = {
            "items": [
                {
                    "snippet": {
                        "totalReplyCount": 4,
                        "topLevelComment": {
                            "id": "c_extra_no_owner",
                            "snippet": {
                                "authorChannelId": {"value": "CH_FAN1"},
                                "authorDisplayName": "Sara",
                                "videoId": "v1",
                                "textOriginal": "Che plugin usi?",
                            },
                        },
                    },
                    "replies": {
                        "comments": [
                            {"snippet": {"authorChannelId": {"value": "CH_FAN2"}, "textOriginal": "Anche io lo vorrei sapere"}}
                        ]
                    },
                }
            ]
        }
        replies_page = MagicMock()
        replies_page.execute.return_value = {
            "items": [
                {"snippet": {"authorChannelId": {"value": "CH_FAN2"}}},
                {"snippet": {"authorChannelId": {"value": "CH_FAN3"}}},
                {"snippet": {"authorChannelId": {"value": "CH_FAN4"}}},
            ]
        }
        mock_yt.comments.return_value.list.side_effect = [replies_page]
        seen = set()
        with patch("comments_monitor.yac.get_youtube_service", return_value=mock_yt):
            out = cm.fetch_youtube_new_comments("spim", seen)

        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["id"], "yt_c_extra_no_owner")
        self.assertEqual(mock_yt.comments.return_value.list.call_count, 1)

    def test_fetch_youtube_finds_owner_reply_on_later_page(self):
        mock_yt = MagicMock()
        mock_yt.channels().list().execute.return_value = {"items": [{"id": "CH_SELF"}]}
        mock_yt.commentThreads().list().execute.return_value = {
            "items": [
                {
                    "snippet": {
                        "totalReplyCount": 120,
                        "topLevelComment": {
                            "id": "c_paged",
                            "snippet": {
                                "authorChannelId": {"value": "CH_FAN1"},
                                "authorDisplayName": "Paolo",
                                "videoId": "v1",
                                "textOriginal": "Grande lavoro!",
                            },
                        },
                    },
                    "replies": {
                        "comments": [
                            {"snippet": {"authorChannelId": {"value": "CH_FAN2"}}}
                        ]
                    },
                }
            ]
        }
        first_page = MagicMock()
        first_page.execute.return_value = {
            "items": [{"snippet": {"authorChannelId": {"value": "CH_FAN3"}}}],
            "nextPageToken": "PAGE_2",
        }
        second_page = MagicMock()
        second_page.execute.return_value = {
            "items": [{"snippet": {"authorChannelId": {"value": "CH_SELF"}}}],
        }
        mock_yt.comments.return_value.list.side_effect = [first_page, second_page]
        seen = set()
        with patch("comments_monitor.yac.get_youtube_service", return_value=mock_yt):
            out = cm.fetch_youtube_new_comments("itphonk", seen)

        self.assertEqual(out, [])
        self.assertIn("yt_c_paged", seen)
        self.assertEqual(mock_yt.comments.return_value.list.call_count, 2)
        self.assertEqual(
            mock_yt.comments.return_value.list.call_args_list[1].kwargs.get("pageToken"),
            "PAGE_2",
        )

if __name__ == "__main__":
    unittest.main()
