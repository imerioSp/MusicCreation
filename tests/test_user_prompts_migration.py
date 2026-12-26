import os
import unittest

os.environ["TESTING"] = "1"

import prompt_registry


class TestUserPromptsMigration(unittest.TestCase):
    def setUp(self):
        prompt_registry.clear_registry_cache()

    def test_comments_monitor_user_prompt_renders_untrusted_block(self):
        cm_p = prompt_registry.render_user_prompt(
            "comments_monitor.smm_reply",
            variables={
                "platform": "YOUTUBE",
                "artist": "Channel A",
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
