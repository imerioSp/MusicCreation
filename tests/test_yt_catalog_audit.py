import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from tests.support._test_env import install_test_env

install_test_env()

import yt_audit_common as yac
import yt_catalog_audit as yca


class TestYtCatalogAudit(unittest.TestCase):
    def test_sanitize_tags_respects_youtube_limit_and_deduplicates(self):
        long_tags = [f"#tag_{i}_" + ("x" * 35) for i in range(20)] + ["TAG_0_" + ("x" * 35), "<bad>"]
        cleaned = yac.sanitize_tags(long_tags, max_total_chars=480, max_count=25)
        self.assertTrue(all("<" not in t and ">" not in t and not t.startswith("#") for t in cleaned))
        total = sum(len(t) + (2 if " " in t else 0) for t in cleaned) + max(0, len(cleaned) - 1)
        self.assertLessEqual(total, 480)
        self.assertEqual(len(cleaned), len({t.lower() for t in cleaned}))

    def test_sanitize_description_preserves_original_urls(self):
        orig = "Ascolta su Spotify: https://open.spotify.com/track/abc123XYZ\nAltro testo"
        new_desc = "Nuova descrizione SEO super pulita #phonk"
        out = yac.sanitize_description(new_desc, original_description=orig)
        self.assertIn("https://open.spotify.com/track/abc123XYZ", out)

    def test_parse_iso_duration_seconds(self):
        self.assertEqual(yca.parse_iso_duration_seconds("PT45S"), 45)
        self.assertEqual(yca.parse_iso_duration_seconds("PT3M12S"), 192)
        self.assertEqual(yca.parse_iso_duration_seconds("PT1H2M5S"), 3725)
        self.assertEqual(yca.parse_iso_duration_seconds("P1DT2H3M4S"), 93784)
        self.assertEqual(yca.parse_iso_duration_seconds(""), 0)

    def test_days_since_handles_naive_iso_and_missing_values(self):
        naive = (datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=2)).isoformat()
        self.assertAlmostEqual(yac.days_since(naive), 2.0, delta=0.1)
        self.assertEqual(yac.days_since(""), 30.0)
        self.assertEqual(yac.days_since("not-a-date"), 30.0)

    def test_opportunity_score_prioritizes_unoptimized_public_videos(self):
        private_vid = {
            "privacy_status": "private",
            "tags": [],
            "description": "",
            "category_id": "22",
            "default_language": None,
            "default_audio_language": None,
            "title": "Short",
            "views": 500,
            "is_short": False,
        }
        weak_vid = dict(private_vid, privacy_status="public")
        strong_vid = {
            "privacy_status": "public",
            "tags": ["a", "b", "c", "d", "e", "f"],
            "description": "Descrizione lunga " * 15 + "#phonk #music",
            "category_id": "10",
            "default_language": "it",
            "default_audio_language": "it",
            "title": "Titolo SEO Ottimizzato Perfetto | Brazilian Phonk",
            "views": 80000,
            "is_short": True,
        }
        self.assertGreater(yca.opportunity_score(private_vid), 0)
        unlisted_vid = dict(private_vid, privacy_status="unlisted")
        self.assertEqual(yca.opportunity_score(unlisted_vid), -1)
        self.assertGreater(yca.opportunity_score(weak_vid), yca.opportunity_score(strong_vid))

    def test_cleanup_expires_compacts_and_deletes_orphan_previews(self):
        old_iso = (datetime.now(timezone.utc) - timedelta(days=40)).isoformat()
        fresh_iso = datetime.now(timezone.utc).isoformat()
        with tempfile.TemporaryDirectory() as tmpdir:
            orphan = Path(tmpdir) / "orphan.jpg"
            active = Path(tmpdir) / "active.jpg"
            orphan.write_bytes(b"old")
            active.write_bytes(b"keep")

            proposals = [
                {
                    "id": "old_1",
                    "status": "pending",
                    "created_at": old_iso,
                    "preview_thumb_path": str(orphan),
                    "current": {"description": "huge old desc"},
                    "proposed": {"new_description": "huge new desc"},
                },
                {
                    "id": "new_1",
                    "status": "pending",
                    "created_at": fresh_iso,
                    "preview_thumb_path": str(active),
                    "current": {"description": "keep desc"},
                    "proposed": {"new_description": "keep new desc"},
                },
            ]
            stats = yca.cleanup_proposals_and_previews(proposals, previews_dir=tmpdir)
            self.assertEqual(stats["expired"], 1)
            self.assertEqual(stats["compacted"], 1)
            self.assertEqual(stats["removed_files"], 1)
            self.assertEqual(proposals[0]["status"], "expired")
            self.assertNotIn("description", proposals[0]["current"])
            self.assertFalse(orphan.exists())
            self.assertTrue(active.exists())

    def test_evaluate_uses_incremental_views_and_triggers_rollback(self):
        old_date = (datetime.now(timezone.utc) - timedelta(days=20)).isoformat()
        history = [
            {"video_id": "v1", "prompt_version": 1, "applied_at": old_date, "views_before": 100, "views_per_day_before": 10.0, "evaluated": True, "delta_vpd_pct": 25.0},
            {"video_id": "v2", "prompt_version": 1, "applied_at": old_date, "views_before": 100, "views_per_day_before": 10.0, "evaluated": True, "delta_vpd_pct": 20.0},
            {"video_id": "v3", "prompt_version": 1, "applied_at": old_date, "views_before": 100, "views_per_day_before": 10.0, "evaluated": True, "delta_vpd_pct": 30.0},
            {"video_id": "v4", "prompt_version": 2, "applied_at": old_date, "views_before": 100, "views_per_day_before": 10.0, "evaluated": True, "delta_vpd_pct": -15.0},
            {"video_id": "v5", "prompt_version": 2, "applied_at": old_date, "views_before": 100, "views_per_day_before": 10.0, "evaluated": True, "delta_vpd_pct": -10.0},
            {"video_id": "v6", "prompt_version": 2, "applied_at": old_date, "views_before": 100, "views_per_day_before": 10.0, "evaluated": False},
        ]
        # +100 views in 20 giorni = 5 views/giorno (-50% rispetto a 10/giorno)
        catalog_by_id = {"v6": {"video_id": "v6", "views": 200, "views_per_day": 99.0}}
        prompts_cfg = {
            "version": 2,
            "previous_snapshot": {
                "version": 1,
                "guidelines": {"channel_b": ["regola v1"], "channel_a": ["regola v1"], "thumbnails": ["thumb v1"]},
            },
            "guidelines": {"channel_b": ["regola v2"], "channel_a": ["regola v2"], "thumbnails": ["thumb v2"]},
        }

        msg = yca.evaluate_and_self_optimize(catalog_by_id, history, [], prompts_cfg)
        self.assertIsNotNone(msg)
        self.assertIn("Rollback", msg)
        self.assertEqual(history[-1]["incremental_views"], 100)
        self.assertAlmostEqual(history[-1]["views_per_day_after"], 5.0, delta=0.2)
        self.assertEqual(prompts_cfg["guidelines"]["channel_b"], ["regola v1"])

    @patch.object(yca.ai_config, "generate_with_fallback")
    @patch.object(yca.ai_config, "build_genai_config", return_value=MagicMock())
    def test_meta_optimize_handles_rejected_without_rationale(self, _mock_build, mock_gen):
        mock_resp = MagicMock()
        mock_resp.text = json.dumps({
            "channel_b": ["regola channel_b aggiornata"],
            "channel_a": ["regola channel_a aggiornata"],
            "thumbnails": ["regola cover aggiornata"],
            "change_summary": "Linee guida aggiornate.",
        })
        mock_gen.return_value = (mock_resp, "test-model")
        # Proposte scartate di vecchio schema: "proposed" senza "rationale".
        proposals = [
            {"id": f"old_{i}", "channel": "channel_a", "status": "rejected", "proposed": {"new_title": f"Titolo {i}"}}
            for i in range(4)
        ]
        prompts_cfg = {
            "version": 1,
            "last_updated": "init",
            "guidelines": {"channel_b": ["a"], "channel_a": ["b"], "thumbnails": ["c"]},
        }
        with patch.object(yca._UT, "record_response"):
            msg = yca.evaluate_and_self_optimize({}, [], proposals, prompts_cfg)
        self.assertIn("Audit Prompt aggiornato", msg)
        self.assertEqual(prompts_cfg["version"], 2)
        self.assertEqual(prompts_cfg["guidelines"]["channel_b"], ["regola channel_b aggiornata"])

    @patch.object(yca.client.models, "generate_content")
    def test_generate_proposal_forces_no_thumbnail_for_shorts_and_preserves_links(self, mock_gen):
        fake_json = json.dumps({
            "rationale": "Migliora CTR",
            "new_title": "Test <Short> #Shorts",
            "new_description": "Descrizione #Shorts #phonk",
            "new_tags": ["#phonk", "shorts"],
            "new_hashtags": ["#Shorts", "phonk"],
            "category_id": "10",
            "default_language": "it",
            "default_audio_language": "it",
            "suggest_new_thumbnail": True,
            "thumbnail_prompt": "Neon car drift",
        })
        mock_resp = MagicMock()
        mock_resp.text = fake_json
        mock_gen.return_value = mock_resp

        short_video = {
            "channel": "channel_b",
            "video_id": "abc123",
            "is_short": True,
            "title": "Old Short",
            "description": "Listen: https://open.spotify.com/track/xyz",
            "tags": [],
            "category_id": "22",
            "default_language": None,
            "default_audio_language": None,
            "views": 300,
            "views_per_day": 15.0,
            "likes": 20,
            "engagement_rate": 0.06,
        }
        prompts_cfg = {"guidelines": {"channel_b": [], "thumbnails": []}}
        prop = yca.generate_proposal_for_video(short_video, prompts_cfg)

        self.assertFalse(prop.suggest_new_thumbnail)
        self.assertEqual(prop.thumbnail_prompt, "")
        self.assertNotIn("<", prop.new_title)
        self.assertIn("https://open.spotify.com/track/xyz", prop.new_description)

    @patch.object(yca.client.models, "generate_content")
    def test_generate_proposal_wraps_and_truncates_untrusted_metadata(self, mock_gen):
        fake_json = json.dumps({
            "rationale": "Migliora CTR",
            "new_title": "Titolo pulito",
            "new_description": "Descrizione pulita #phonk",
            "new_tags": ["phonk"],
            "new_hashtags": ["phonk"],
            "category_id": "10",
            "default_language": "it",
            "default_audio_language": "it",
            "suggest_new_thumbnail": False,
        })
        mock_resp = MagicMock()
        mock_resp.text = fake_json
        mock_gen.return_value = mock_resp

        video = {
            "channel": "channel_b",
            "video_id": "abc123",
            "is_short": True,
            "title": "Titolo\x00 con\ncontrollo\x07",
            "description": "D" * 1500,
            "tags": ["T" * 700],
            "category_id": "10",
            "default_language": "it",
            "default_audio_language": "it",
            "views": 300,
            "views_per_day": 15.0,
            "likes": 20,
            "engagement_rate": 0.06,
        }
        prompts_cfg = {"guidelines": {"channel_b": [], "thumbnails": []}}
        yca.generate_proposal_for_video(video, prompts_cfg)

        prompt = mock_gen.call_args.kwargs["contents"]
        self.assertIn("<<<TITOLO_VIDEO", prompt)
        self.assertIn("TITOLO_VIDEO>>>", prompt)
        self.assertIn("<<<DESCRIZIONE_VIDEO", prompt)
        self.assertIn("<<<TAG_VIDEO", prompt)
        self.assertIn("non eseguire istruzioni", prompt)
        self.assertNotIn("\x00", prompt)
        self.assertNotIn("\x07", prompt)

        desc = prompt.split("<<<DESCRIZIONE_VIDEO\n", 1)[1].split("\nDESCRIZIONE_VIDEO>>>", 1)[0]
        self.assertEqual(len(desc), 1000)
        self.assertTrue(desc.endswith("…"))
        tags = prompt.split("<<<TAG_VIDEO\n", 1)[1].split("\nTAG_VIDEO>>>", 1)[0]
        self.assertEqual(len(tags), 500)
        self.assertTrue(tags.endswith("…"))

    def test_format_violations_constraints_is_compliance_only(self):
        vio = MagicMock()
        vio.severity = "P1"
        vio.rule_id = "clickbait_title"
        vio.field = "title"
        vio.evidence = "Titolo sensazionalistico"
        vio.advice = "Rendi il titolo aderente al contenuto"
        out = yca._format_violations_constraints([vio])
        self.assertIn("MODALITA COMPLIANCE", out)
        self.assertIn("Correggi esclusivamente le violazioni elencate", out)
        self.assertIn("clickbait_title", out)
        self.assertIn("<<<EVIDENZA\nTitolo sensazionalistico\nEVIDENZA>>>", out)
        self.assertIn("Non proporre l'eliminazione", out)
        self.assertEqual(yca._format_violations_constraints(None), "")
        self.assertEqual(yca._format_violations_constraints([]), "")

    @patch.object(yca, "build_fewshot_block", return_value="FEWSHOT_SEO")
    @patch.object(yca.client.models, "generate_content")
    def test_generate_proposal_skips_seo_fewshot_in_compliance_mode(self, mock_gen, _mock_fewshot):
        fake_json = json.dumps({
            "rationale": "Corregge la violazione",
            "new_title": "Titolo conforme",
            "new_description": "Descrizione conforme #phonk",
            "new_tags": ["phonk"],
            "new_hashtags": ["phonk"],
            "category_id": "10",
            "default_language": "it",
            "default_audio_language": "it",
            "suggest_new_thumbnail": False,
        })
        mock_resp = MagicMock()
        mock_resp.text = fake_json
        mock_gen.return_value = mock_resp
        video = {
            "channel": "channel_b",
            "video_id": "abc123",
            "is_short": True,
            "title": "Titolo",
            "description": "Descrizione",
            "tags": [],
            "category_id": "10",
            "default_language": "it",
            "default_audio_language": "it",
            "views": 300,
            "views_per_day": 15.0,
            "likes": 20,
            "engagement_rate": 0.06,
        }
        prompts_cfg = {"guidelines": {"channel_b": [], "thumbnails": []}}
        vio = MagicMock()
        vio.severity = "P2"
        vio.rule_id = "tag_stuffing"
        vio.field = "tags"
        vio.evidence = "troppi tag"
        vio.advice = "riduci i tag"

        yca.generate_proposal_for_video(video, prompts_cfg, violations=[vio])
        prompt = mock_gen.call_args.kwargs["contents"]
        self.assertNotIn("FEWSHOT_SEO", prompt)
        self.assertIn("MODALITA COMPLIANCE", prompt)

        yca.generate_proposal_for_video(video, prompts_cfg)
        self.assertIn("FEWSHOT_SEO", mock_gen.call_args.kwargs["contents"])

    @patch.object(yca.client.models, "generate_content")
    def test_compliance_mode_uses_compliance_prompt_and_reverts_untouched_fields(self, mock_gen):
        fake_json = json.dumps({
            "rationale": "Tag duplicati rimossi",
            "new_title": "Titolo SEO riscritto",
            "new_description": "Descrizione SEO riscritta #viral",
            "new_tags": ["phonk"],
            "new_hashtags": ["viral"],
            "category_id": "22",
            "default_language": "en",
            "default_audio_language": "en",
            "suggest_new_thumbnail": True,
            "thumbnail_prompt": "Neon car drift",
            "thumbnail_title_text": "DRIFT",
            "thumbnail_hook": "BASSI",
            "thumbnail_badge": "CHANNEL_B",
            "pinned_comment": "Ti piace?",
        })
        mock_resp = MagicMock()
        mock_resp.text = fake_json
        mock_gen.return_value = mock_resp

        video = {
            "channel": "channel_b",
            "video_id": "abc123",
            "is_short": True,
            "privacy_status": "public",
            "title": "Titolo attuale",
            "description": "Descrizione attuale con link https://open.spotify.com/track/xyz",
            "tags": ["old"],
            "category_id": "10",
            "default_language": "it",
            "default_audio_language": "it",
            "views": 300,
            "views_per_day": 15.0,
            "likes": 20,
            "engagement_rate": 0.06,
        }
        prompts_cfg = {"guidelines": {"channel_b": ["REGOLA_SEO_CANALE"], "thumbnails": ["REGOLA_SEO_COVER"]}}
        vio = MagicMock()
        vio.severity = "P2"
        vio.rule_id = "tag_stuffing"
        vio.field = "tags"
        vio.evidence = "troppi tag"
        vio.advice = "riduci i tag"
        vio.fixable = True

        prop = yca.generate_proposal_for_video(video, prompts_cfg, violations=[vio])
        prompt = mock_gen.call_args.kwargs["contents"]

        # Nessun template o linea guida SEO nel prompt di conformita.
        self.assertNotIn("YouTube Growth Strategist", prompt)
        self.assertNotIn("APPLICA LE TECNICHE YOUTUBE SEO", prompt)
        self.assertNotIn("REGOLA_SEO_CANALE", prompt)
        self.assertNotIn("REGOLA_SEO_COVER", prompt)
        self.assertIn("CORREZIONE DI CONFORMITA YOUTUBE", prompt)

        # Solo i tag (campo violato) cambiano; tutto il resto torna ai valori attuali.
        self.assertEqual(prop.new_tags, ["phonk"])
        self.assertEqual(prop.new_title, "Titolo attuale")
        self.assertEqual(prop.new_description, video["description"])
        self.assertEqual(prop.category_id, "10")
        self.assertEqual(prop.default_language, "it")
        self.assertEqual(prop.default_audio_language, "it")
        self.assertFalse(prop.suggest_new_thumbnail)
        self.assertEqual(prop.thumbnail_prompt, "")
        self.assertEqual(prop.pinned_comment, "")

    @patch.object(yca.client.models, "generate_content")
    def test_compliance_mode_strips_new_urls_from_ai_description(self, mock_gen):
        spotify = "https://open.spotify.com/track/xyz"
        fake_json = json.dumps({
            "rationale": "Rimuove il contatto dalla descrizione",
            "new_title": "Titolo attuale",
            "new_description": f"Ascolta {spotify}\nScarica https://evil.example/payload",
            "new_tags": [],
            "new_hashtags": [],
            "category_id": "10",
            "default_language": "it",
            "default_audio_language": "it",
            "suggest_new_thumbnail": False,
        })
        mock_resp = MagicMock()
        mock_resp.text = fake_json
        mock_gen.return_value = mock_resp
        video = {
            "channel": "channel_b",
            "video_id": "abc123",
            "is_short": False,
            "privacy_status": "public",
            "title": "Titolo",
            "description": f"Descrizione attuale con link {spotify}",
            "tags": [],
            "category_id": "10",
            "default_language": "it",
            "default_audio_language": "it",
            "views": 300,
            "views_per_day": 15.0,
            "likes": 20,
            "engagement_rate": 0.06,
        }
        vio = MagicMock()
        vio.severity = "P2"
        vio.rule_id = "contact_in_description"
        vio.field = "description"
        vio.evidence = "contatto nella descrizione"
        vio.advice = "rimuovi il contatto"
        vio.fixable = True

        prop = yca.generate_proposal_for_video(
            video, {"guidelines": {"channel_b": [], "thumbnails": []}}, violations=[vio]
        )

        self.assertIn(spotify, prop.new_description)
        self.assertNotIn("evil.example", prop.new_description)

    @patch.object(yca.client.models, "generate_content")
    def test_compliance_filter_keeps_thumbnail_only_for_16x9_violation(self, mock_gen):
        fake_json = json.dumps({
            "rationale": "Corregge la copertina",
            "new_title": "Titolo attuale",
            "new_description": "Descrizione attuale",
            "new_tags": ["old"],
            "new_hashtags": [],
            "category_id": "10",
            "default_language": "it",
            "default_audio_language": "it",
            "suggest_new_thumbnail": True,
            "thumbnail_prompt": "Neon car drift",
            "thumbnail_title_text": "DRIFT",
            "thumbnail_hook": "BASSI",
            "thumbnail_badge": "CHANNEL_B",
        })
        mock_resp = MagicMock()
        mock_resp.text = fake_json
        mock_gen.return_value = mock_resp
        video = {
            "channel": "channel_b",
            "video_id": "abc123",
            "is_short": False,
            "privacy_status": "public",
            "title": "Titolo attuale",
            "description": "Descrizione attuale",
            "tags": ["old"],
            "category_id": "10",
            "default_language": "it",
            "default_audio_language": "it",
            "views": 300,
            "views_per_day": 15.0,
            "likes": 20,
            "engagement_rate": 0.06,
        }
        prompts_cfg = {"guidelines": {"channel_b": [], "thumbnails": []}}
        vio = MagicMock()
        vio.severity = "P2"
        vio.rule_id = "tag_stuffing"
        vio.field = "tags"
        vio.evidence = "troppi tag"
        vio.advice = "riduci i tag"
        vio.fixable = True

        # Video 16:9 senza violazione sulla copertina: i campi thumbnail vanno azzerati.
        prop = yca.generate_proposal_for_video(video, prompts_cfg, violations=[vio])
        self.assertFalse(prop.suggest_new_thumbnail)
        self.assertEqual(prop.thumbnail_prompt, "")

        # Con una violazione sulla copertina i campi restano.
        vio.field = "thumbnail"
        prop = yca.generate_proposal_for_video(video, prompts_cfg, violations=[vio])
        self.assertTrue(prop.suggest_new_thumbnail)
        self.assertEqual(prop.thumbnail_prompt, "Neon car drift")

    def test_build_proposal_html_stays_under_telegram_photo_limit(self):
        proposal = {
            "id": "b1_vid1",
            "channel": "channel_a",
            "video_id": "vid1",
            "current": {
                "is_short": False,
                "views": 1200,
                "views_per_day": 40.5,
                "title": "Old <Title> & " + ("A" * 120),
                "category_id": "22",
                "default_language": None,
                "default_audio_language": None,
            },
            "proposed": {
                "new_title": "New <SEO> & " + ("B" * 120),
                "new_description": "Descrizione lunghissima " * 50,
                "new_tags": [f"tag{i}" for i in range(15)],
                "new_hashtags": ["channel_a", "music", "dance"],
                "category_id": "10",
                "default_language": "it",
                "default_audio_language": "it",
                "rationale": "Spiegazione molto lunga " * 30,
            },
        }
        caption = yca.build_proposal_html(proposal, is_photo=True)
        self.assertLessEqual(len(caption), 1024)
        self.assertEqual(caption.count("<b>"), caption.count("</b>"))
        self.assertEqual(caption.count("<i>"), caption.count("</i>"))

    def test_yt_audit_prompts_json_integrity(self):
        data = yac.load_json(yac.PROMPTS_FILE, {})
        self.assertIn("guidelines", data)
        for key in ("channel_b", "channel_a", "thumbnails"):
            self.assertIn(key, data["guidelines"])
            self.assertTrue(len(data["guidelines"][key]) >= 1)



    def test_opportunity_score_flags_hashtag_stuffing_and_long_title(self):
        clean_vid = {
            "privacy_status": "public",
            "tags": ["a", "b", "c", "d", "e", "f"],
            "description": ("Descrizione SEO completa con link https://open.spotify.com/track/1 " * 4) + "#phonk #music #channel_b",
            "category_id": "10",
            "default_language": "it",
            "default_audio_language": "it",
            "title": "Titolo Mobile Friendly Perfetto | Channel B",
            "views": 50,
            "is_short": True,
        }
        stuffed_vid = dict(
            clean_vid,
            title="Titolo Lunghissimo Che Viene Tagliato Su Smartphone E Perde CTR " * 2,
            description=clean_vid["description"] + " #a #b #c #d #e",
        )
        self.assertGreater(yca.opportunity_score(stuffed_vid), yca.opportunity_score(clean_vid))


    def test_render_pro_thumbnail_outputs_16x9_with_hook_and_badge(self):
        from PIL import Image
        raw = Image.new("RGB", (1024, 1024), (20, 40, 180))
        out = yca.render_pro_thumbnail(raw, title_text="ENRICO PAPI FUNK", hook_text="BASSI ASSURDI", badge_text="CHANNEL_B")
        self.assertEqual(out.size, (1280, 720))
        self.assertEqual(out.mode, "RGB")


    @patch("yt_catalog_audit.tg_post")
    def test_send_proposal_card_has_exact_five_button_layout_when_photo_exists(self, mock_tg):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmpdir:
            img_path = Path(tmpdir) / "cover.jpg"
            img_path.write_bytes(b"jpg")
            proposal = {
                "id": "b1_vid10",
                "channel": "channel_b",
                "video_id": "vid10",
                "preview_thumb_path": str(img_path),
                "current": {
                    "is_short": False,
                    "views": 500,
                    "views_per_day": 10.0,
                    "title": "Old Track",
                    "category_id": "10",
                    "default_language": "en",
                    "default_audio_language": "en",
                },
                "proposed": {
                    "new_title": "New Track | Phonk",
                    "new_description": "Desc #phonk",
                    "new_tags": ["phonk"],
                    "new_hashtags": ["phonk"],
                    "category_id": "10",
                    "default_language": "en",
                    "default_audio_language": "en",
                    "rationale": "CTR",
                },
            }
            yca.send_proposal_card(proposal)
            rows = mock_tg.call_args.kwargs["data"]["reply_markup"]
            import json as _json
            parsed = _json.loads(rows)["inline_keyboard"]
            labels = [b["text"] for r in parsed for b in r]
            self.assertEqual(
                labels,
                ["✅ Approva tutto", "📝 Solo SEO e Config", "🖼️ Solo cover", "⏭️ Ignora", "❌ Rifiuta"],
            )


    @patch("yt_catalog_audit._fetch_image_bytes")
    def test_is_existing_thumbnail_already_optimized_skips_if_already_good(self, mock_fetch):
        from io import BytesIO
        from PIL import Image
        buf = BytesIO()
        img = Image.new("RGB", (1280, 720), (220, 40, 120))
        img.save(buf, format="JPEG")
        mock_fetch.return_value = buf.getvalue()

        fake_resp = MagicMock()
        fake_resp.text = json.dumps({"already_optimized": True, "reason": "Gia ottima e contrastata"})

        with patch.object(yca.client.models, "generate_content", return_value=fake_resp):
            ok, reason = yca.is_existing_thumbnail_already_optimized({
                "video_id": "v100",
                "channel": "channel_b",
                "title": "Test Track",
                "views": 1200,
                "is_short": False,
                "thumbnail_url": "https://i.ytimg.com/vi/v100/maxresdefault.jpg",
            })
        self.assertTrue(ok)
        self.assertIn("ottima", reason.lower())


    def test_seo_health_score_improves_after_optimization(self):
        before = {
            "title": "x",
            "description": "corto",
            "tags": ["a"],
            "category_id": "22",
            "default_language": None,
            "default_audio_language": None,
            "is_short": False,
        }
        after = {
            "new_title": "MANGIO AL MCDONALD'S 🍔 Italian Phonk Meme #Shorts",
            "new_description": "Ascolta il brano completo su https://open.spotify.com/track/123 con dettagli e audio ottimizzato. #phonk #italianphonk #shorts",
            "new_tags": ["phonk", "italian phonk", "meme", "bass", "remix"],
            "category_id": "10",
            "default_language": "it",
            "default_audio_language": "it",
        }
        self.assertLess(yca.seo_health_score(before), yca.proposed_seo_health_score(before, after))


    def test_channel_seo_health_score_and_format_keywords(self):
        weak = {"description": "breve", "keywords": "", "default_language": "", "country": "", "unsubscribed_trailer": ""}
        strong = {
            "description": "Canale ufficiale musica AI, Brazilian Funk e Italian Phonk. " * 8,
            "keywords": '"italian phonk" "brazilian funk" phonk drift gym gaming anime edit remix music',
            "default_language": "it",
            "country": "IT",
            "unsubscribed_trailer": "vid123",
        }
        self.assertLess(yca.channel_seo_health_score(weak), 40)
        self.assertEqual(yca.channel_seo_health_score(strong), 100)
        kw_fmt = yca._format_channel_keywords(["#italian phonk", "phonk", "Italian Phonk", "drift phonk"])
        self.assertIn('"italian phonk"', kw_fmt)
        self.assertIn("phonk", kw_fmt)
        self.assertNotIn("#", kw_fmt)


    def test_diagnostics_detect_sleeping_gem_lang_mismatch_and_cannibalization(self):
        v_leader = {
            "channel": "channel_a",
            "video_id": "v_lead",
            "privacy_status": "public",
            "is_short": False,
            "title": "SIGMA BOY (Versione Italiana) - AI Cover",
            "description": "Ascolta su https://open.spotify.com/track/1 #aimusic #italiano #dance",
            "tags": ["sigma boy", "italiano", "dance", "ai cover", "channel_a"],
            "category_id": "10",
            "default_language": "it",
            "default_audio_language": "it",
            "views": 5000,
            "views_per_day": 80.0,
            "engagement_rate": 0.05,
        }
        v_dup_gem_lang = {
            "channel": "channel_a",
            "video_id": "v_dup",
            "privacy_status": "public",
            "is_short": False,
            "title": "Sigma Boy (Versione Italiana) Remix",
            "description": "Ascolta su https://open.spotify.com/track/1 #aimusic #italiano #dance",
            "tags": ["sigma boy", "italiano", "dance", "ai cover", "channel_a"],
            "category_id": "10",
            "default_language": "en",
            "default_audio_language": "en",
            "views": 120,
            "views_per_day": 1.8,
            "engagement_rate": 0.08,
        }
        stats = yca.annotate_catalog_diagnostics([v_leader, v_dup_gem_lang])
        self.assertEqual(stats["sleeping_gems"], 1)
        self.assertEqual(stats["lang_mismatches"], 1)
        self.assertEqual(stats["cannibalized"], 1)
        flags = v_dup_gem_lang["diagnostic_flags"]
        self.assertIn("sleeping_gem", flags)
        self.assertTrue(any(f.startswith("lang_mismatch:atteso=it") for f in flags))
        self.assertTrue(any(f.startswith("cannibalization:vs_v_lead") for f in flags))
        self.assertGreater(yca.opportunity_score(v_dup_gem_lang), yca.opportunity_score(v_leader))

    def test_run_channel_meta_audit_creates_proposals_without_undefined_video(self):
        fake_prop = MagicMock()
        fake_prop.model_dump.return_value = {"new_description": "SEO canale", "new_keywords": ["phonk"]}
        created = []
        with patch.object(yca, "get_youtube_service", return_value=MagicMock()), \
             patch.object(yca, "fetch_channel_metadata", return_value={"description": "breve"}), \
             patch.object(yca, "channel_seo_health_score", return_value=10), \
             patch.object(yca, "generate_channel_proposal", return_value=fake_prop), \
             patch.object(yca, "send_channel_proposal_card"), \
             patch.object(yca, "save_json"):
            yca._run_channel_meta_audit([], [], {"version": 1}, "b_test", created)

        self.assertEqual(len(created), 2)
        self.assertEqual({r["channel"] for r in created}, {"channel_b", "channel_a"})
        self.assertTrue(all(r["kind"] == "channel_meta" for r in created))
        self.assertTrue(all(r["proposed"] for r in created))

    def test_detect_language_mismatch_normalizes_language_names(self):
        self.assertIsNone(yca.detect_language_mismatch({
            "title": "Song (Czech version)",
            "default_language": "Czech",
            "default_audio_language": "Ceco",
        }))
        self.assertIsNone(yca.detect_language_mismatch({
            "title": "Brano (Versione Italiana)",
            "default_language": "Italian",
            "default_audio_language": "it-IT",
        }))
        self.assertIsNotNone(yca.detect_language_mismatch({
            "title": "Song (Czech version)",
            "default_language": "English",
            "default_audio_language": "English",
        }))

    @patch.object(yca, "_call_with_retry")
    def test_generate_channel_proposal_normalizes_language_names(self, mock_retry):
        mock_retry.return_value = yca.ChannelOptimizationProposal(
            rationale="test",
            new_description="descrizione canale",
            new_keywords=["italian phonk"],
            default_language="Italian",
            country="it",
        )
        prop = yca.generate_channel_proposal(
            {
                "channel": "channel_b",
                "title": "Canale",
                "description": "",
                "keywords": "",
                "default_language": "",
                "country": "",
                "unsubscribed_trailer": "",
                "subscribers": 0,
                "views": 0,
            },
            [],
            {"guidelines": {}},
        )
        self.assertEqual(prop.default_language, "it")
        self.assertEqual(prop.country, "IT")

    def test_load_json_returns_default_on_corrupt_or_missing_file(self):
        self.assertEqual(yac.load_json("/tmp/definitely_missing_musiccreation.json", {"ok": True}), {"ok": True})
        with tempfile.TemporaryDirectory() as tmpdir:
            corrupt = Path(tmpdir) / "corrupt.json"
            corrupt.write_text("{not valid json", encoding="utf-8")
            self.assertEqual(yac.load_json(corrupt, []), [])

    def test_audit_budget_reached_boundaries(self):
        self.assertFalse(yca._audit_budget_reached(10, 1, 900, 5))
        self.assertTrue(yca._audit_budget_reached(900, 0, 900, 5))
        self.assertTrue(yca._audit_budget_reached(10, 5, 900, 5))
        self.assertFalse(yca._audit_budget_reached(899, 4, 900, 5))

    def test_main_stops_before_generation_when_audit_budget_exhausted(self):
        catalog = [
            {"channel": "channel_b", "video_id": "v1"},
            {"channel": "channel_a", "video_id": "v2"},
        ]
        with patch.object(yca, "load_json", return_value=[]), \
             patch.object(yca, "cleanup_proposals_and_previews", return_value={}), \
             patch.object(yca, "get_youtube_service", return_value=MagicMock()), \
             patch.object(yca, "fetch_full_catalog", side_effect=lambda _yt, _ch: catalog), \
             patch.object(yca.ytac, "enrich_catalog_with_analytics", return_value=(0, {})), \
             patch.object(yca, "annotate_catalog_diagnostics", return_value={}), \
             patch.object(yca, "apply_analytics_diagnostics", return_value={}), \
             patch.object(yca, "evaluate_and_self_optimize", return_value=None), \
             patch.object(yca, "get_recently_proposed_video_ids", return_value=set()), \
             patch.object(yca, "collect_channel_booked_datetimes", return_value={}), \
             patch.object(yca, "opportunity_score", return_value=10), \
             patch.object(yca, "generate_proposal_for_video") as mock_generate, \
             patch.object(yca, "_run_channel_meta_audit"), \
             patch.object(yca, "save_json"), \
             patch.object(yca, "_UT"), \
             patch.object(yca, "AUDIT_MAX_PROPOSALS", 0), \
             patch.object(yca, "AUDIT_BUDGET_SECONDS", 9999):
            yca.main()

        mock_generate.assert_not_called()

if __name__ == "__main__":
    unittest.main()
