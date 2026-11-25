import os
import unittest
from unittest.mock import patch

os.environ.setdefault("GOOGLE_API_KEY", "test-key")
os.environ.setdefault("TELEGRAM_TOKEN", "123456:TESTTOKEN")
os.environ.setdefault("TELEGRAM_CHAT_ID", "999999")

import social_audit as sa
import social_apply as sap


class TestSocialAudit(unittest.TestCase):
    def test_seo_health_score_penalizes_spam_and_missing_cta(self):
        weak = "Nuova canzone! (intro synth) #fyp #viral #trending #a #b #c"
        strong = (
            "Ciao sono Enrico Papi Funk: bassi 808 per car edit e gym!\n\n"
            "Manda questo Reel a chi ha bisogno di carica 🔥\n\n"
            "#italianphonk #brazilianfunk #itphonk #driftphonk"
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
            "channel": "itphonk",
            "artist": "ItPhonk",
            "platform": "instagram",
            "current": {"text": "Old <text>", "seo_score": 45, "issues": ["Hashtag spam"]},
            "proposed": {
                "new_caption": "Nuovo hook <top>!\n\n#italianphonk #itphonk",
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
            "channel": "spim",
            "artist": "spim ai project",
            "platform": "instagram",
            "post_id": "p_1",
            "proposed": {"new_caption": "Nuova caption SEO #aimusic #eurodance"},
        }
        with patch.dict(os.environ, {"BUFFER_API_TOKEN": "tok_spim"}):
            status, msg = sap.apply_social_proposal(target)
        self.assertEqual(status, "applied")
        self.assertIn("aggiornato su Buffer", msg)
        mock_gql.assert_called_once()

    def test_apply_bio_seo_returns_copy_ready_message(self):
        target = {
            "id": "sa1_bio",
            "kind": "bio_seo",
            "channel": "itphonk",
            "artist": "ItPhonk",
            "platform": "tiktok",
            "proposed": {"new_bio": "Italian Phonk & Brazilian Funk 🔥\n🎧 Link in bio", "cta_line": "Spotify"},
        }
        status, msg = sap.apply_social_proposal(target)
        self.assertEqual(status, "approved_copy_sent")
        self.assertIn("Bio SEO pronta", msg)


if __name__ == "__main__":
    unittest.main()
