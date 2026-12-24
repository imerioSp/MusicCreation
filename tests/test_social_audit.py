import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from tests.support._test_env import install_test_env

install_test_env()

import social_audit as sa
import social_apply as sap


class TestSocialAudit(unittest.TestCase):
    def test_seo_health_score_penalizes_spam_and_missing_cta(self):
        weak = "Nuova canzone! (intro synth) #fyp #viral #trending #a #b #c"
        strong = (
            "Ciao sono Enrico Papi Funk: bassi 808 per car edit e gym!\n\n"
            "Manda questo Reel a chi ha bisogno di carica 🔥\n\n"
            "#italianphonk #brazilianfunk #channel_b #driftphonk"
        )
        sc_w, issues_w = sa.social_seo_health_score(weak, "tiktok")
        sc_s, issues_s = sa.social_seo_health_score(strong, "instagram")
        self.assertLess(sc_w, 50)
        self.assertEqual(sc_s, 100)
        self.assertEqual(issues_s, [])
        self.assertTrue(any("spam" in i.lower() for i in issues_w))

    def test_build_social_card_html_valid_tags(self):
        proposal = {
            "id": "sa1_itp_ig_1",
            "kind": "scheduled_fix",
            "channel": "channel_b",
            "artist": "Channel B",
            "platform": "instagram",
            "current": {"text": "Old <text>", "seo_score": 45, "issues": ["Hashtag spam"]},
            "proposed": {
                "new_caption": "Nuovo hook <top>!\n\n#italianphonk #channel_b",
                "rationale": "Migliora IG Search e condivisioni DM.",
            },
        }
        msg = sa.build_social_card_html(proposal)
        self.assertIn("SOCIAL AUDIT INSTAGRAM", msg)
        self.assertEqual(msg.count("<b>"), msg.count("</b>"))
        self.assertEqual(msg.count("<code>"), msg.count("</code>"))
        self.assertLessEqual(len(msg), 3900)

    @patch("social_apply.nb.buffer_graphql")
    def test_apply_scheduled_fix_updates_buffer(self, mock_gql):
        mock_gql.return_value = {"updatePost": {"post": {"id": "p_1", "status": "scheduled"}}}
        target = {
            "id": "sa1_1",
            "kind": "scheduled_fix",
            "channel": "channel_a",
            "artist": "Channel A",
            "platform": "instagram",
            "post_id": "p_1",
            "proposed": {"new_caption": "Nuova caption SEO #aimusic #eurodance"},
        }
        with patch.dict(os.environ, {"BUFFER_API_TOKEN": "tok_channel_a"}):
            status, msg = sap.apply_social_proposal(target)
        self.assertEqual(status, "applied")
        self.assertIn("aggiornato automaticamente su Buffer", msg)
        mock_gql.assert_called_once()

    def test_apply_raises_on_empty_caption(self):
        target = {
            "id": "sa1_empty",
            "kind": "scheduled_fix",
            "channel": "channel_b",
            "artist": "Channel B",
            "platform": "tiktok",
            "post_id": "p_2",
            "proposed": {"new_caption": ""},
        }
        with self.assertRaises(ValueError):
            sap.apply_social_proposal(target)



    @patch("social_apply.nb.buffer_graphql")
    def test_apply_saves_pre_snapshot_and_verify_marks_published(self, mock_gql):
        mock_gql.return_value = {"updatePost": {"post": {"id": "p_fb_1", "status": "scheduled"}}}
        target = {
            "id": "sa_fb_1",
            "kind": "scheduled_fix",
            "channel": "channel_b",
            "artist": "Channel B",
            "platform": "instagram",
            "post_id": "p_fb_1",
            "status": "approved",
            "current": {"text": "Short #fyp", "seo_score": 30, "due_at": "2026-11-26T18:00:00Z"},
            "proposed": {
                "new_caption": "Enrico Papi Funk: bassi 808 per car edit e gym!\n\nManda in DM a un amico 🔥\n\n#italianphonk #brazilianfunk #channel_b"
            },
        }
        with patch.dict(os.environ, {"BUFFER_API_TOKEN_CHANNEL_B": "tok_itp"}):
            st, _ = sap.apply_social_proposal(target)
        target["status"] = st
        self.assertEqual(st, "applied")
        self.assertTrue(target["post_check_due"])
        self.assertFalse(target["published_verified"])
        self.assertGreater(target["seo_delta"], 0)
        self.assertEqual(target["pre_snapshot"]["seo_score_before"], 30)

        verified = sa.verify_applied_social_posts([target], "channel_b", "instagram", sent_ids={"p_fb_1"}, scheduled_ids=set())
        self.assertEqual(verified, 1)
        self.assertTrue(target["published_verified"])
        self.assertFalse(target["post_check_due"])

    def test_verify_marks_old_unconfirmed_post_as_not_verified(self):
        old = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
        target = {
            "id": "sa_old",
            "channel": "channel_b",
            "platform": "instagram",
            "post_id": "p_old",
            "status": "applied",
            "post_check_due": True,
            "applied_at": old,
        }
        verified = sa.verify_applied_social_posts(
            [target], "channel_b", "instagram", sent_ids=set(), scheduled_ids=set()
        )
        self.assertEqual(verified, 0)
        self.assertFalse(target["published_verified"])
        self.assertFalse(target["post_check_due"])
        self.assertEqual(target.get("verification_status"), "unconfirmed_timeout")

    def test_load_json_is_resilient_to_corrupt_state_file(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "social_audit_proposals.json"
            bad.write_text("{not valid json", encoding="utf-8")
            self.assertEqual(sa.load_json(str(bad), []), [])
            self.assertEqual(sa.load_json(str(Path(tmp) / "missing.json"), {"ok": True}), {"ok": True})

    def test_save_json_writes_atomically(self):
        import json
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "state.json"
            sa.save_json(str(target), [{"id": "x"}])
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), [{"id": "x"}])
            self.assertFalse(any(p.name.startswith(".state.json.") for p in Path(tmp).iterdir()))

if __name__ == "__main__":
    unittest.main()
