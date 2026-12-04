import os
import unittest

os.environ["TESTING"] = "1"

import prompt_registry


class TestUserPromptsMigration(unittest.TestCase):
    def setUp(self):
        prompt_registry.clear_registry_cache()

    def test_gmail_triage_pdf_and_curators_render_cleanly(self):
        triage = prompt_registry.render_user_prompt(
            "gmail_digest.triage",
            variables={
                "today_iso": "2026-12-04",
                "emails_block": "<untrusted_emails>[]</untrusted_emails>",
                "unsub_json": "[]",
            },
        )
        self.assertIn("2026-12-04", triage)
        self.assertIn("digest_html", triage)
        self.assertIn("billing_items", triage)

        pdf_p = prompt_registry.render_user_prompt(
            "gmail_digest.pdf_billing",
            variables={"service": "Fibra Tim", "today_iso": "2026-12-04"},
        )
        self.assertIn("Fibra Tim", pdf_p)
        self.assertIn("amount_eur", pdf_p)

        cur_p = prompt_registry.render_user_prompt(
            "gmail_digest.curators",
            variables={
                "artist": "ItPhonk",
                "title": "Test Track",
                "spotify_url": "https://open.spotify.com/album/abc",
                "genre": "Phonk",
                "format_label": "Singolo (1 traccia)",
                "stores_label": "spotify",
                "promo_name": "promo.jpg",
                "excluded_emails_json": "[]",
            },
        )
        self.assertIn("ItPhonk", cur_p)
        self.assertIn("curator_name", cur_p)

    def test_comments_monitor_user_prompt_renders_untrusted_block(self):
        cm_p = prompt_registry.render_user_prompt(
            "comments_monitor.smm_reply",
            variables={
                "platform": "YOUTUBE",
                "artist": "spim ai project",
                "untrusted_comment_block": "<untrusted_comment>{\"text\":\"Bellissima!\"}</untrusted_comment>",
            },
        )
        self.assertIn("YOUTUBE", cm_p)
        self.assertIn("Bellissima!", cm_p)


class TestRemainingUserPrompts100Pct(unittest.TestCase):
    def setUp(self):
        prompt_registry.clear_registry_cache()

    def test_all_user_prompt_modules_have_non_empty_user_templates(self):
        reg = prompt_registry.load_user_prompts()
        prompts = reg.get("prompts") or {}
        expected_ids = (
            "main.songwriting",
            "main.cover_art",
            "generate_ideas.daily_trends",
            "gmail_digest.triage",
            "gmail_digest.pdf_billing",
            "gmail_digest.billing_compare",
            "gmail_digest.curators",
            "curator_crm.reply_analysis",
            "curator_crm.followup",
            "comments_monitor.smm_reply",
            "social_audit.analyze",
            "yt_catalog_audit.optimize",
            "yt_catalog_audit.channel_meta",
            "yt_playlist_audit.plan",
            "translate_song.adapt",
            "opencode_reviewer.review",
        )
        for pid in expected_ids:
            self.assertIn(pid, prompts, f"Template mancante: {pid}")
            tpl = str((prompts[pid] or {}).get("user_template") or "").strip()
            self.assertTrue(len(tpl) >= 20, f"Template troppo corto o vuoto: {pid}")
