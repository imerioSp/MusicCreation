import os
import unittest

os.environ.setdefault("GOOGLE_API_KEY", "test-key")
os.environ.setdefault("TELEGRAM_TOKEN", "123456:TESTTOKEN")
os.environ.setdefault("TELEGRAM_CHAT_ID", "999999")

import social_audit as sa
import yt_catalog_audit as yca
import yt_playlist_audit as ypa


class TestAuditTelegramFormat(unittest.TestCase):
    def test_yt_proposal_html_is_schematic_and_under_photo_limit(self):
        proposal = {
            "id": "b1_v1",
            "channel": "itphonk",
            "video_id": "abc123",
            "current": {
                "title": "Old Title",
                "description": "Short desc",
                "tags": ["phonk"],
                "category_id": "22",
                "default_language": None,
                "default_audio_language": None,
                "privacy_status": "private",
                "auto_scheduled_label": "Ven 27/11 19:00 CET",
                "is_short": False,
                "views": 0,
                "views_per_day": 0.0,
            },
            "proposed": {
                "new_title": "Saluta Antonio Funk 🔥 Brazilian Phonk",
                "new_description": "A" * 600,
                "new_tags": [f"tag{i}" for i in range(12)],
                "new_hashtags": ["phonk", "italianphonk", "brazilianfunk"],
                "category_id": "10",
                "default_language": "it",
                "default_audio_language": "it",
                "suggest_new_thumbnail": True,
                "rationale": "Titolo e tag troppo generici -> allineamento query virale per alzare CTR.",
            },
            "drive_context": {
                "folder_name": "2026-11-27_0609_saluta_antonio_funk",
                "missing_srt": [{"file_name": "saluta_it.srt", "language": "it"}],
            },
        }
        photo_caption = yca.build_proposal_html(proposal, is_photo=True)
        self.assertLessEqual(len(photo_caption), 1024)
        self.assertIn("🔧 Modifiche proposte:", photo_caption)
        self.assertIn("💡 <b>Perché:</b>", photo_caption)
        self.assertIn("🔒 Privato", photo_caption)
        self.assertIn("allega SRT", photo_caption)

    def test_social_card_is_schematic_with_before_after_score(self):
        rec = {
            "platform": "instagram",
            "artist": "ItPhonk",
            "current": {
                "text": "Nuovo brano #fyp",
                "due_at": "2026-11-28T18:00:00Z",
                "seo_score": 45,
                "issues": ["Hashtag spam rilevati (#fyp)"],
            },
            "proposed": {
                "new_caption": "Saluta Antonio Funk è out! Manda questo Reel a un amico.\n\n#italianphonk #brazilianfunk #itphonk",
                "rationale": "Rimossi hashtag spam e aggiunta DM CTA per spingere condivisioni.",
            },
        }
        card = sa.build_social_card_html(rec)
        self.assertIn("🔧 Modifica proposta", card)
        self.assertIn("💡 <b>Perché:</b>", card)
        self.assertIn("SEO 45→", card)

    def test_playlist_message_is_schematic_with_why_and_links(self):
        prop = {
            "channel": "spim",
            "plan": {
                "rationale": "Raggruppa i brani multilingua per migliorare la durata sessione.",
                "new_playlists": [],
                "add_to_existing": [{
                    "playlist_id": "PL123",
                    "playlist_title": "Traduzioni Italiane",
                    "video_ids": ["v1"],
                    "video_titles": ["Gata Only Italiano"],
                    "reason": "Coerente con lingua italiana",
                }],
                "remove_from_existing": [],
                "total_ops": 1,
            },
        }
        msg = ypa.build_proposal_message(prop)
        self.assertIn("💡 <b>Perché:</b>", msg)
        self.assertIn("https://www.youtube.com/playlist?list=PL123", msg)
        self.assertIn("Gata Only Italiano", msg)


if __name__ == "__main__":
    unittest.main()
