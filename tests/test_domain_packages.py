"""Test unitari per i package tematici ``ai/``, ``gmail/`` e ``youtube/``.

Verificano che gli helper estratti mantengano il comportamento originale e che
i root module li riesportino senza ridefinirli (opzione A: package per dominio).
I sottomoduli come ``gmail.telegram`` sono intenzionali e non vanno accorpati.
"""
import ast
import base64
import json
import re
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from tests.support._test_env import install_test_env

install_test_env()

from ai import retry as ai_retry
from gmail import parsing as gmail_parsing
from gmail import telegram as gmail_telegram
from youtube import audit_scoring
from youtube import audit_text
from youtube import text as yt_text

import gmail_digest
import yt_catalog_audit

REPO_ROOT = Path(__file__).resolve().parents[1]


def _top_level_defs(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return {
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }


class TestAiRetry(unittest.TestCase):
    def test_docstring_documents_callbacks_and_placeholders(self):
        doc = ai_retry.call_with_retry.__doc__ or ""
        self.assertIn("{retries}", doc)
        self.assertIn("{error}", doc)
        self.assertIn("on_error", doc)
        self.assertIn("on_retry", doc)

    def test_returns_first_success(self):
        self.assertEqual(ai_retry.call_with_retry(lambda: 42), 42)

    def test_retries_then_succeeds_with_callbacks(self):
        errors, retries_seen, calls = [], [], []

        def flaky():
            calls.append(1)
            if len(calls) < 3:
                raise ValueError("transient")
            return "ok"

        with patch.object(ai_retry.time, "sleep") as sleep_mock:
            result = ai_retry.call_with_retry(
                flaky,
                retries=3,
                delays=(0, 0),
                on_error=lambda attempt, total, exc: errors.append((attempt, str(exc))),
                on_retry=lambda attempt, total, wait, exc: retries_seen.append((attempt, wait)),
            )

        self.assertEqual(result, "ok")
        self.assertEqual(len(calls), 3)
        self.assertEqual(errors, [(0, "transient"), (1, "transient")])
        self.assertEqual(retries_seen, [(0, 0), (1, 0)])
        self.assertEqual(sleep_mock.call_count, 2)

    def test_raises_runtime_error_with_formatted_message_and_cause(self):
        with patch.object(ai_retry.time, "sleep"):
            with self.assertRaises(RuntimeError) as ctx:
                ai_retry.call_with_retry(
                    lambda: 1 / 0,
                    retries=2,
                    delays=(0, 0),
                    error_message="boom after {retries}: {error}",
                )
        self.assertIn("boom after 2:", str(ctx.exception))
        self.assertIsInstance(ctx.exception.__cause__, ZeroDivisionError)

    def test_gmail_digest_retry_keeps_legacy_error_message(self):
        with patch.object(ai_retry.time, "sleep"):
            with self.assertRaises(RuntimeError) as ctx:
                gmail_digest._call_with_retry(lambda: 1 / 0, retries=2, delays=(0, 0))
        self.assertIn("Chiamata Gemini fallita dopo 2 tentativi:", str(ctx.exception))


class TestGmailParsing(unittest.TestCase):
    def test_parse_json_text_strips_code_fences(self):
        self.assertEqual(
            gmail_parsing.parse_json_text('```json\n{"a": 1}\n```'),
            {"a": 1},
        )

    def test_parse_json_text_extracts_array_when_requested(self):
        self.assertEqual(
            gmail_parsing.parse_json_text("risposta: [1, 2, 3] fine", expect_array=True),
            [1, 2, 3],
        )

    def test_parse_json_text_invalid_raises(self):
        with self.assertRaises(json.JSONDecodeError):
            gmail_parsing.parse_json_text("testo senza json")

    def test_build_gmail_url_encodes_account(self):
        url = gmail_parsing.build_gmail_url("a+b@example.com", "msg1")
        self.assertIn("a%2Bb%40example.com", url)
        self.assertTrue(url.endswith("#all/msg1"))

    def test_parse_unsubscribe_headers(self):
        info = gmail_parsing.parse_unsubscribe_headers({
            "list-unsubscribe": "<https://example.com/unsub>, <mailto:stop@example.com>",
            "list-unsubscribe-post": "List-Unsubscribe=One-Click",
        })
        self.assertEqual(info["unsubscribe_url"], "https://example.com/unsub")
        self.assertEqual(info["unsubscribe_mailto"], "mailto:stop@example.com")
        self.assertTrue(info["one_click"])
        self.assertIsNone(gmail_parsing.parse_unsubscribe_headers({}))

    def test_extract_body_and_attachments_appends_missing_spotify_links(self):
        plain = b"Body line   one\nhttps://open.spotify.com/track/abc"
        html = b'<a href="https://open.spotify.com/track/xyz">x</a>'
        payload = {
            "mimeType": "multipart/mixed",
            "parts": [
                {"mimeType": "text/plain", "body": {"data": base64.urlsafe_b64encode(plain).decode()}},
                {"mimeType": "text/html", "body": {"data": base64.urlsafe_b64encode(html).decode()}},
                {"mimeType": "application/pdf", "filename": "f.pdf", "body": {"attachmentId": "att1"}},
            ],
        }
        body, attachments = gmail_parsing.extract_body_and_attachments(payload)
        self.assertIn("Body line one", body)
        self.assertIn("https://open.spotify.com/track/abc", body)
        self.assertIn("https://open.spotify.com/track/xyz", body)
        self.assertEqual(
            attachments,
            [{"filename": "f.pdf", "attachment_id": "att1", "mime_type": "application/pdf"}],
        )

    def test_extract_body_rejects_spotify_hostname_substring(self):
        html = b'<a href="https://evil.example/open.spotify.com/track/xyz">x</a>'
        payload = {
            "mimeType": "text/html",
            "parts": [
                {"mimeType": "text/html", "body": {"data": base64.urlsafe_b64encode(html).decode()}},
            ],
        }
        body, attachments = gmail_parsing.extract_body_and_attachments(payload)
        self.assertNotIn("open.spotify.com", body)

    def test_collect_unsubscribe_candidates_groups_and_skips_decided(self):
        def email(sender, count=1):
            return {
                "account": "A@x.com" if count == 1 else "a@x.com",
                "sender_email": sender,
                "sender_name": sender.upper(),
                "subject": "Sample subject",
                "unsubscribe_info": {"unsubscribe_url": f"u-{sender}", "one_click": False},
            }

        emails = [email("n1@s.com"), email("n1@s.com", 2), email("n2@s.com"), {
            "account": "a@x.com", "sender_email": "n3@s.com",
        }]
        pending = [{"account": "a@x.com", "sender_email": "n2@s.com", "status": "kept"}]
        candidates = gmail_parsing.collect_unsubscribe_candidates(emails, pending)

        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["sender_email"], "n1@s.com")
        self.assertEqual(candidates[0]["count_24h"], 2)

    def test_collect_unsubscribe_candidates_normalizes_decided_key(self):
        emails = [{
            "account": " A@X.com ",
            "sender_email": " n1@s.com ",
            "unsubscribe_info": {"unsubscribe_url": "u"},
        }]
        pending = [{"account": "a@x.com", "sender_email": "n1@s.com", "status": "kept"}]
        self.assertEqual(gmail_parsing.collect_unsubscribe_candidates(emails, pending), [])

    def test_collect_unsubscribe_candidates_handles_none_fields(self):
        emails = [
            {"account": None, "sender_email": "a@s.com", "unsubscribe_info": {"unsubscribe_url": "u"}},
            {"account": "a@x.com", "sender_email": None, "unsubscribe_info": {"unsubscribe_url": "u"}},
        ]
        pending = [{"account": None, "sender_email": None, "status": "kept"}]
        self.assertEqual(gmail_parsing.collect_unsubscribe_candidates(emails, pending), [])

    def test_find_pdf_for_billing_item_picks_best_match(self):
        emails = [
            {
                "account": "a@x.com",
                "from": "Vodafone <billing@vodafone.it>",
                "subject": "Fattura",
                "attachments": [{"filename": "fattura.pdf", "body": {"attachmentId": "1"}}],
            },
            {
                "account": "a@x.com",
                "from": "Other <x@y.it>",
                "subject": "News",
                "attachments": [{"filename": "news.pdf", "body": {"attachmentId": "2"}}],
            },
        ]
        match = gmail_parsing.find_pdf_for_billing_item(
            {"account": "A@X.com", "service": "Fattura Vodafone"}, emails
        )
        self.assertIsNotNone(match)
        self.assertEqual(match[1]["filename"], "fattura.pdf")

    def test_find_pdf_for_billing_item_handles_none_fields(self):
        emails = [{
            "account": None,
            "from": "Vodafone <billing@vodafone.it>",
            "subject": "Fattura",
            "attachments": [{"filename": None, "mime_type": "application/pdf"}],
        }]
        match = gmail_parsing.find_pdf_for_billing_item(
            {"account": "", "service": "Fattura Vodafone"}, emails
        )
        self.assertIsNotNone(match)


class TestGmailTelegram(unittest.TestCase):
    def test_sanitize_telegram_html_normalizes_tags(self):
        self.assertEqual(
            gmail_telegram.sanitize_telegram_html("<p>Ciao<br/>mondo</p><div>x</div>"),
            "Ciao\nmondo\n\nx",
        )

    def test_split_telegram_chunks_short_text(self):
        self.assertEqual(gmail_telegram.split_telegram_chunks("abc", max_len=10), ["abc"])

    def test_split_telegram_chunks_respects_newlines(self):
        chunks = gmail_telegram.split_telegram_chunks("aaaa\nbbbb\ncccc\n", max_len=5)
        self.assertEqual(chunks, ["aaaa\n", "bbbb\n", "cccc\n"])

    def test_split_telegram_chunks_splits_very_long_line(self):
        chunks = gmail_telegram.split_telegram_chunks("x" * 25, max_len=10)
        self.assertEqual([len(c) for c in chunks], [10, 10, 5])


class TestYoutubeText(unittest.TestCase):
    def test_resolve_lang_code_uses_whole_words(self):
        self.assertEqual(yt_text.resolve_lang_code("British English"), "en")
        self.assertEqual(yt_text.resolve_lang_code("Italiano"), "it")
        self.assertEqual(yt_text.resolve_lang_code("Unknown market"), "it")

    def test_format_yt_tags_500_deduplicates_and_limits(self):
        cleaned = yt_text.format_yt_tags_500(
            ["#a", "a", "hello world", "<bad>", "x" * 600]
        )
        self.assertEqual(len(cleaned), len(set(t.lower() for t in cleaned)))
        self.assertTrue(all("<" not in t and ">" not in t for t in cleaned))
        total = sum(len(t) + (2 if " " in t else 0) for t in cleaned) + max(0, len(cleaned) - 1)
        self.assertLessEqual(total, 490)

    def test_strip_angle_brackets(self):
        self.assertEqual(yt_text.strip_angle_brackets("<Title> & stuff"), "Title & stuff")

    def test_extract_lyrics_text(self):
        raw = "before\n=== GEMINI LYRICS & ARRANGEMENT ===\nlyrics here\n"
        self.assertEqual(yt_text.extract_lyrics_text(raw), "lyrics here")

    def test_format_mm_ss(self):
        self.assertEqual(yt_text.format_mm_ss(65), "1:05")
        self.assertEqual(yt_text.format_mm_ss(3661), "1:01:01")
        self.assertEqual(yt_text.format_mm_ss(-3), "0:00")

    def test_strip_parenthetical_cues_preserves_sections_and_blank_lines(self):
        self.assertEqual(
            yt_text.strip_parenthetical_cues("[Verse]\nHello (fade in) world\n\n(beat)"),
            "[Verse]\nHello world",
        )

    def test_format_channel_keywords_quotes_multiword(self):
        self.assertEqual(
            yt_text.format_channel_keywords(["phonk", "hard phonk", "phonk", "<x>"]),
            'phonk "hard phonk" x',
        )

    def test_build_end_cta_block_uses_channel_specific_message(self):
        block = yt_text.build_end_cta_block({}, "ItPhonk", True, related_url="https://x")
        self.assertIn("Ascolta il brano completo (16:9)", block)
        self.assertIn("ItPhonk", block)
        self.assertIn("https://x", block)


class TestYoutubeAuditText(unittest.TestCase):
    def test_sanitize_rules_normalizes_truncates_and_limits(self):
        self.assertEqual(
            audit_text.sanitize_rules(["  a   b  ", "", "c" * 200], max_items=2, max_len=10),
            ["a b", "c" * 10],
        )

    def test_has_unwanted_parenthetical_cues(self):
        self.assertTrue(audit_text._has_unwanted_parenthetical_cues("Testo / Lyrics: hi (fade in)"))
        self.assertTrue(audit_text._has_unwanted_parenthetical_cues("voice (whisper) here"))
        self.assertFalse(audit_text._has_unwanted_parenthetical_cues("Title (Remix)"))

    def test_clean_audit_description_removes_stage_cues_but_keeps_remix(self):
        cleaned = audit_text._clean_audit_description_parentheses("Track (fade in) (Remix)")
        self.assertNotIn("fade in", cleaned)
        self.assertIn("(Remix)", cleaned)


class TestYoutubeAuditScoring(unittest.TestCase):
    def test_parse_iso_duration_seconds(self):
        self.assertEqual(audit_scoring.parse_iso_duration_seconds("PT1H2M5S"), 3725)
        self.assertEqual(audit_scoring.parse_iso_duration_seconds("P1DT2H"), 93600)
        self.assertEqual(audit_scoring.parse_iso_duration_seconds("nope"), 0)

    def test_seo_health_score_full_and_empty(self):
        perfect = {
            "title": "A" * 30,
            "description": "http://example.com #a #b #c #d " + "x" * 150,
            "tags": ["t1", "t2", "t3", "t4", "t5"],
            "category_id": "10",
            "default_language": "it",
            "default_audio_language": "it",
            "is_short": False,
        }
        self.assertEqual(audit_scoring.seo_health_score(perfect), 100)
        self.assertEqual(audit_scoring.seo_health_score({}), 0)

    def test_proposed_seo_health_score_uses_proposal_fields(self):
        base = {
            "title": "x", "description": "", "tags": [], "category_id": "22",
            "default_language": "", "default_audio_language": "", "is_short": False,
        }
        proposed = {
            "new_title": "B" * 30,
            "new_description": "http://x #a #b #c #d " + "y" * 150,
            "new_tags": ["a", "b", "c", "d", "e"],
            "category_id": "10",
            "default_language": "it",
            "default_audio_language": "it",
        }
        self.assertEqual(audit_scoring.proposed_seo_health_score(base, proposed), 100)

    def test_infer_expected_language_and_mismatch(self):
        self.assertEqual(audit_scoring.infer_expected_language({"title": "Versione italiana"}), "it")
        self.assertEqual(audit_scoring.infer_expected_language({"title": "Magyar verzió"}), "hu")
        self.assertIsNone(audit_scoring.infer_expected_language({}))
        mismatch = audit_scoring.detect_language_mismatch({
            "title": "Versione italiana",
            "default_language": "en",
            "default_audio_language": "en",
        })
        self.assertTrue(str(mismatch).startswith("lang_mismatch:atteso=it"))
        self.assertIsNone(audit_scoring.detect_language_mismatch({
            "title": "Versione italiana",
            "default_language": "it",
            "default_audio_language": "it",
        }))

    def test_is_sleeping_gem(self):
        base = {"views": 100, "engagement_rate": 0.05, "views_per_day": 2.0}
        self.assertTrue(audit_scoring.is_sleeping_gem(base))
        self.assertFalse(audit_scoring.is_sleeping_gem({**base, "views_per_day": 10.0}))
        self.assertFalse(audit_scoring.is_sleeping_gem({**base, "views": 10}))

    def test_annotate_catalog_diagnostics_detects_cannibalization(self):
        common = {
            "privacy_status": "public", "channel": "c", "is_short": False,
            "title": "Phonk Drive Night Mix", "description": "",
            "default_language": "it", "default_audio_language": "it",
        }
        catalog = [
            {**common, "video_id": "v1", "views": 1000, "engagement_rate": 0.01, "views_per_day": 20.0},
            {**common, "video_id": "v2", "views": 100, "engagement_rate": 0.05, "views_per_day": 2.0},
            {**common, "video_id": "v3", "privacy_status": "private", "views": 0,
             "engagement_rate": 0.0, "views_per_day": 0.0},
        ]
        stats = audit_scoring.annotate_catalog_diagnostics(catalog)
        self.assertEqual(stats["sleeping_gems"], 1)
        self.assertEqual(stats["cannibalized"], 1)
        self.assertIn("sleeping_gem", catalog[1]["diagnostic_flags"])
        self.assertTrue(any(f.startswith("cannibalization") for f in catalog[1]["diagnostic_flags"]))
        self.assertFalse(any(f.startswith("cannibalization") for f in catalog[0]["diagnostic_flags"]))

    def test_opportunity_score_tolerates_sparse_and_invalid_fields(self):
        sparse = {"privacy_status": "public"}
        self.assertGreaterEqual(audit_scoring.opportunity_score(sparse), 0)
        self.assertEqual(
            audit_scoring.opportunity_score({"privacy_status": "public", "views": "many", "tags": None}),
            audit_scoring.opportunity_score({"privacy_status": "public", "views": 0, "tags": []}),
        )
        self.assertEqual(audit_scoring.opportunity_score(None), -1)

    def test_opportunity_score_prioritizes_private_and_rejects_unlisted(self):
        base = {
            "privacy_status": "public", "tags": [], "description": "", "category_id": "22",
            "default_language": "", "default_audio_language": "", "title": "x",
            "views": 1000, "is_short": False, "engagement_rate": 0.0, "views_per_day": 0.0,
        }
        public = audit_scoring.opportunity_score(base)
        private = audit_scoring.opportunity_score({**base, "privacy_status": "private"})
        self.assertGreater(private, public)
        self.assertEqual(audit_scoring.opportunity_score({**base, "privacy_status": "unlisted"}), -1)

    def test_channel_seo_health_score(self):
        self.assertLess(audit_scoring.channel_seo_health_score({}), 50)
        full = {
            "description": "d" * 400,
            "keywords": " ".join(f"k{i}" for i in range(8)),
            "default_language": "it",
            "country": "IT",
            "unsubscribed_trailer": "https://example.com/trailer",
        }
        self.assertEqual(audit_scoring.channel_seo_health_score(full), 100)

    def test_get_recently_proposed_video_ids(self):
        now = datetime.now(timezone.utc).isoformat()
        old = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
        proposals = [
            {"kind": "video", "video_id": "v1", "status": "pending", "created_at": old},
            {"kind": "video", "video_id": "v2", "status": "done", "created_at": now},
            {"kind": "video", "video_id": "v3", "status": "done", "created_at": old},
            {"kind": "channel_meta", "video_id": "v4", "status": "pending", "created_at": now},
        ]
        self.assertEqual(
            audit_scoring.get_recently_proposed_video_ids(proposals, cooldown_days=7),
            {"v1", "v2"},
        )


class TestDomainPackageStructure(unittest.TestCase):
    def test_domain_packages_exist(self):
        for path in (
            "ai/__init__.py", "ai/retry.py",
            "gmail/__init__.py", "gmail/parsing.py", "gmail/telegram.py",
            "youtube/__init__.py", "youtube/audit_scoring.py",
            "youtube/audit_text.py", "youtube/text.py",
        ):
            with self.subTest(path=path):
                self.assertTrue((REPO_ROOT / path).is_file())

    def test_helpers_are_imported_not_redefined_in_root_modules(self):
        expected = {
            "main.py": {
                "_resolve_lang_code", "_format_yt_tags_500", "_strip_angle_brackets",
                "_build_end_cta_block", "_extract_lyrics_text", "_format_mm_ss",
                "strip_parenthetical_cues",
            },
            "gmail_digest.py": {
                "parse_json_text", "build_gmail_url", "sanitize_telegram_html",
                "parse_unsubscribe_headers", "extract_body_and_attachments",
                "split_telegram_chunks", "collect_unsubscribe_candidates",
                "_find_pdf_for_billing_item",
            },
            "yt_catalog_apply.py": {
                "_format_mm_ss", "strip_parenthetical_cues",
            },
            "yt_catalog_audit.py": {
                "parse_iso_duration_seconds", "sanitize_rules", "strip_parenthetical_cues",
                "seo_health_score", "proposed_seo_health_score", "infer_expected_language",
                "detect_language_mismatch", "is_sleeping_gem", "_norm_cannib_title",
                "annotate_catalog_diagnostics", "opportunity_score",
                "_clean_audit_description_parentheses", "_has_unwanted_parenthetical_cues",
            },
        }
        for filename, names in expected.items():
            defs = _top_level_defs(REPO_ROOT / filename)
            for name in names:
                with self.subTest(module=filename, helper=name):
                    self.assertNotIn(name, defs)

    def test_root_modules_reexport_extracted_helpers(self):
        for module, names in (
            (gmail_digest, ("parse_json_text", "build_gmail_url", "sanitize_telegram_html",
                            "split_telegram_chunks", "extract_body_and_attachments")),
            (yt_catalog_audit, ("seo_health_score", "opportunity_score", "sanitize_rules",
                                "strip_parenthetical_cues", "parse_iso_duration_seconds")),
        ):
            for name in names:
                with self.subTest(module=module.__name__, helper=name):
                    self.assertTrue(callable(getattr(module, name, None)))

    def test_workflow_python_entrypoints_still_exist(self):
        entrypoints = set()
        for workflow in (REPO_ROOT / ".github" / "workflows").glob("*.yml"):
            entrypoints.update(re.findall(r"[A-Za-z0-9_/-]+\.py", workflow.read_text(encoding="utf-8")))
        self.assertTrue(entrypoints)
        for name in sorted(entrypoints):
            with self.subTest(entrypoint=name):
                self.assertTrue((REPO_ROOT / name).is_file())


if __name__ == "__main__":
    unittest.main()
