import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from tests.support._test_env import install_test_env

install_test_env()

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
                                "authorDisplayName": "Channel B",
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
            out = cm.fetch_youtube_new_comments("channel_b", seen)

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
            "channel": "channel_a",
            "artist": "Channel A",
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
            "channel": "channel_b",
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
            out = cm.fetch_youtube_new_comments("channel_b", seen)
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
            out = cm.fetch_youtube_new_comments("channel_b", seen)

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
            out = cm.fetch_youtube_new_comments("channel_a", seen)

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
            out = cm.fetch_youtube_new_comments("channel_a", seen)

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
            out = cm.fetch_youtube_new_comments("channel_a", seen)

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
            out = cm.fetch_youtube_new_comments("channel_b", seen)

        self.assertEqual(out, [])
        self.assertIn("yt_c_paged", seen)
        self.assertEqual(mock_yt.comments.return_value.list.call_count, 2)
        self.assertEqual(
            mock_yt.comments.return_value.list.call_args_list[1].kwargs.get("pageToken"),
            "PAGE_2",
        )

class TestCommentsMonitorQueuePolicy(unittest.TestCase):
    def test_truncate_html_closes_open_tags_without_splitting_them(self):
        text = "<b>" + ("x" * 5000) + "</b>"
        out = cm._truncate_html(text, limit=100)
        self.assertLessEqual(len(out), 120)
        self.assertTrue(out.startswith("<b>"))
        self.assertTrue(out.endswith("</b>"))
        self.assertNotIn("<b><", out)

    def test_truncate_html_does_not_cut_inside_a_tag(self):
        text = "a" * 95 + "<code>ciao</code>"
        out = cm._truncate_html(text, limit=100)
        self.assertNotIn("<code", out)
        self.assertEqual(out.count("<code>"), 0)

    def test_send_telegram_html_skips_without_credentials(self):
        with patch.object(cm, "TELEGRAM_TOKEN", ""), \
             patch.object(cm, "TELEGRAM_CHAT_ID", ""), \
             patch.object(cm.requests, "post") as post:
            self.assertFalse(cm.send_telegram_html("<b>x</b>"))
        post.assert_not_called()

    def test_prune_keeps_open_replies_and_caps_only_terminal(self):
        pending = [{"id": f"old{i}", "status": "sent"} for i in range(120)]
        pending += [{"id": f"err{i}", "status": "error"} for i in range(120)]
        pending += [{"id": f"fail{i}", "status": "failed"} for i in range(10)]
        pending += [
            {"id": "wait", "status": "pending"},
            {"id": "appr", "status": "approved"},
            {"id": "manual", "status": "unknown_sent"},
        ]
        out = cm._prune_pending_replies(pending)
        ids = [x["id"] for x in out]
        for keep in ("wait", "appr", "manual"):
            self.assertIn(keep, ids)
        # error/failed sono terminali e rientrano nello stesso cap: la coda non cresce senza fine.
        terminal = [x for x in out if x["status"] in cm.TERMINAL_REPLY_STATES]
        self.assertEqual(len(terminal), cm.MAX_TERMINAL_REPLIES_KEPT)
        self.assertEqual(sum(1 for x in out if x["status"] == "failed"), 10)
        # Le risposte in attesa restano in coda dopo le concluse, nell'ordine originale.
        self.assertEqual(ids[-3:], ["wait", "appr", "manual"])

    @patch("comments_monitor.send_telegram_html")
    @patch("comments_monitor.build_fan_request_idea", return_value=None)
    @patch("comments_monitor._ut")
    @patch("comments_monitor.evaluate_comment_with_smm")
    @patch("comments_monitor.fetch_buffer_new_comments", return_value=[])
    @patch("comments_monitor.fetch_youtube_new_comments")
    def test_cap_per_run_leaves_extra_comments_unseen(
        self, mock_fetch_yt, _mock_buffer, mock_eval, _mock_usage, _mock_fan, _mock_tg
    ):
        incoming = [
            {
                "id": f"yt_c{i}",
                "raw_comment_id": f"c{i}",
                "platform": "youtube",
                "channel": "channel_a",
                "artist": "Channel A",
                "author": "Utente",
                "text": f"Domanda numero {i}?",
            }
            for i in range(3)
        ]
        mock_fetch_yt.side_effect = lambda ch, _seen: list(incoming) if ch == "channel_b" else []
        mock_eval.return_value = cm.CommentReplyDecision(
            should_reply=True,
            category="question",
            reason_it="domanda",
            reply_text="Ciao!",
        )
        with tempfile.TemporaryDirectory() as tmp:
            seen_file = Path(tmp) / "seen_comments.json"
            pending_file = Path(tmp) / "pending_comment_replies.json"
            history_file = Path(tmp) / "history.json"
            with patch.object(cm, "SEEN_COMMENTS_FILE", str(seen_file)), \
                 patch.object(cm, "PENDING_REPLIES_FILE", str(pending_file)), \
                 patch.object(cm, "HISTORY_FILE", str(history_file)), \
                 patch.object(cm, "MAX_REPLIES_PER_RUN", 1), \
                 patch.object(cm, "NOTIFY_IF_EMPTY", False):
                cm.main()

            self.assertEqual(mock_eval.call_count, 1)
            seen_ids = json.loads(seen_file.read_text(encoding="utf-8"))["ids"]
            self.assertIn("yt_c0", seen_ids)
            self.assertNotIn("yt_c1", seen_ids)
            self.assertNotIn("yt_c2", seen_ids)


class TestRegenerateRequestedReplies(unittest.TestCase):
    def _item(self):
        return {
            "id": "c_1",
            "status": "draft",
            "raw_comment_id": "raw1",
            "platform": "youtube",
            "channel": "channel_a",
            "artist": "Channel A",
            "author": "Luca",
            "original_comment": "Lo fate anche in spagnolo?",
            "reply_text": "vecchia bozza",
            "regenerate_requested": True,
        }

    @patch("comments_monitor.evaluate_comment_with_smm")
    def test_regenerate_replaces_draft_and_keeps_history(self, mock_eval):
        mock_eval.return_value = cm.CommentReplyDecision(
            should_reply=True,
            category="request_idea_lang",
            reason_it="chiede una versione",
            reply_text="Nuova bozza!",
        )
        pending = [self._item()]
        processed = cm._regenerate_requested_replies(pending)
        self.assertEqual(processed, 1)
        item = pending[0]
        self.assertEqual(item["reply_text"], "Nuova bozza!")
        self.assertFalse(item["regenerate_requested"])
        self.assertEqual(item["previous_drafts"][-1]["reply_text"], "vecchia bozza")
        self.assertEqual(item["tone"], "auto")

    @patch("comments_monitor.evaluate_comment_with_smm")
    def test_regenerate_without_reply_keeps_old_draft_and_reason(self, mock_eval):
        mock_eval.return_value = cm.CommentReplyDecision(
            should_reply=False,
            category="low_value",
            reason_it="solo emoji",
            reply_text="",
        )
        pending = [self._item()]
        cm._regenerate_requested_replies(pending)
        self.assertEqual(pending[0]["reply_text"], "vecchia bozza")
        self.assertEqual(pending[0]["regenerate_error"], "solo emoji")
        self.assertFalse(pending[0]["regenerate_requested"])

    @patch("comments_monitor.evaluate_comment_with_smm", side_effect=RuntimeError("quota"))
    def test_regenerate_error_does_not_loop(self, _mock_eval):
        pending = [self._item()]
        cm._regenerate_requested_replies(pending)
        self.assertFalse(pending[0]["regenerate_requested"])
        self.assertIn("quota", pending[0]["regenerate_error"])
        self.assertEqual(pending[0]["reply_text"], "vecchia bozza")

    @patch("comments_monitor.evaluate_comment_with_smm")
    def test_regenerate_caps_items_per_run(self, mock_eval):
        mock_eval.return_value = cm.CommentReplyDecision(
            should_reply=True, category="question", reason_it="ok", reply_text="Ciao"
        )
        pending = [self._item() for _ in range(3)]
        processed = cm._regenerate_requested_replies(pending, max_items=2)
        self.assertEqual(processed, 2)
        self.assertTrue(pending[2]["regenerate_requested"])


if __name__ == "__main__":
    unittest.main()
