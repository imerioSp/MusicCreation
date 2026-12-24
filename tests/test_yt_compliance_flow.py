import os
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from googleapiclient.errors import HttpError

from tests.support._test_env import ensure_vercel_bot_on_path, install_test_env

install_test_env()
ensure_vercel_bot_on_path()

import yt_catalog_audit as yca
import yt_catalog_apply as yca_apply
import youtube.compliance_policy as cp
from core_utils import YouTubeQuotaGuard
from api import webhook as wh


def _video(**over):
    base = {
        "channel": "channel_b",
        "video_id": "vid123",
        "title": "Phonk mix italiano",
        "description": "Musica phonk. Contenuti generati con AI. #phonk",
        "tags": ["phonk", "italian phonk"],
        "category_id": "10",
        "default_language": "it",
        "default_audio_language": "it",
        "privacy_status": "public",
        "publish_at": "",
        "contains_synthetic_media": True,
        "made_for_kids": False,
        "embeddable": True,
        "thumbnail_url": "https://i.ytimg.com/vi/vid123/maxresdefault.jpg",
        "is_short": False,
        "views": 100,
        "views_per_day": 5.0,
        "likes": 3,
        "comments": 0,
        "engagement_rate": 0.03,
    }
    base.update(over)
    return base


def _proposal(**over):
    p = {
        "id": "b1_vid1",
        "batch_id": "b1",
        "channel": "channel_b",
        "video_id": "vid1",
        "status": "pending",
        "action": "delete",
        "current": {
            "is_short": False,
            "views": 500,
            "views_per_day": 10.0,
            "title": "Guadagna soldi su WhatsApp",
            "category_id": "10",
            "default_language": "it",
            "default_audio_language": "it",
            "privacy_status": "public",
            "publish_at": "",
        },
        "proposed": {
            "new_title": "Nuovo titolo pulito",
            "new_description": "Descrizione pulita #phonk",
            "new_tags": ["phonk"],
            "new_hashtags": ["phonk"],
            "category_id": "10",
            "default_language": "it",
            "default_audio_language": "it",
            "rationale": "Rimuove esca e contatto",
        },
        "violations": [
            {
                "rule_id": "title_scam_contact",
                "severity": "P0",
                "field": "title",
                "evidence": "titolo con esca economica",
                "advice": "Rimuovi la promessa",
                "source": cp.SOURCE_SPAM,
            }
        ],
    }
    p.update(over)
    return p


class TestComplianceProposal(unittest.TestCase):
    def test_build_compliance_record_has_extended_schema(self):
        v = _video(title="Guadagna 500€ su WhatsApp")
        viols = cp.analyze_video_compliance(v)
        action = cp.select_action(v, viols)
        record = yca.build_compliance_record(
            v, {"new_title": "x"}, viols, action,
            pid="b1_vid123", batch_id="b1", thumb_path=None, prompts_cfg={"version": 4},
        )
        self.assertEqual(record["audit_mode"], "full")
        self.assertEqual(record["action"], "delete")
        self.assertEqual(record["status"], "pending")
        self.assertEqual(record["prompt_version"], 4)
        self.assertEqual([x["rule_id"] for x in record["violations"]], [x.rule_id for x in viols])
        self.assertIsInstance(record["violations"][0], dict)

    def test_build_proposal_html_shows_violations_and_delete_hint(self):
        text = yca.build_proposal_html(_proposal(), is_photo=False)
        self.assertIn("Conformità", text)
        self.assertIn("title_scam_contact", text)
        self.assertIn("eliminazione", text)

    @patch("yt_catalog_audit.tg_post")
    def test_delete_card_has_double_confirm_button(self, mock_tg):
        yca.send_proposal_card(_proposal())
        markup = mock_tg.call_args.kwargs["payload"]["reply_markup"]
        labels = [b["text"] for row in markup["inline_keyboard"] for b in row]
        self.assertIn("🗑️ Elimina (doppia conferma)", labels)

    def test_format_violations_constraints(self):
        viols = cp.analyze_video_compliance(_video(title="Guadagna 500€ su WhatsApp"))
        block = yca._format_violations_constraints(viols)
        self.assertIn("VIOLAZIONI DI CONFORMITA", block)
        self.assertIn("title_scam_contact", block)
        self.assertIn("Non proporre l'eliminazione", block)
        self.assertEqual(yca._format_violations_constraints(None), "")

    @patch.object(yca, "opportunity_score", return_value=5)
    def test_compliance_queue_checks_whole_catalog_and_reuses_cooldown(self, _mock_score):
        catalog = [
            _video(video_id="clean"),
            _video(video_id="bad1", title="Guadagna 500€ su WhatsApp"),
            _video(video_id="bad2", tags=["dup", "dup"]),
            _video(video_id="cool", title="Guadagna 500€ su WhatsApp"),
        ]
        selected, stats = yca.build_compliance_queue(
            catalog, recent_ids={"cool"}, pending_ids=set(), max_total=10, max_per_channel=10
        )
        self.assertEqual(stats["checked"], 4)
        self.assertEqual(stats["compliant"], 1)
        # Il video in cooldown viene comunque analizzato: il cooldown blocca solo la nuova proposta.
        self.assertEqual(stats["violating"], 3)
        self.assertEqual(stats["skipped_cooldown"], 1)
        self.assertEqual(stats["selected"], 2)
        self.assertNotIn("cool", [it["video"]["video_id"] for it in selected])
        self.assertEqual(selected[0]["video"]["video_id"], "bad1")  # P0 prima

    def test_compliance_summary_html(self):
        text = yca.build_compliance_summary_html(
            {"checked": 10, "compliant": 6, "violating": 4, "by_severity": {"P0": 1, "P1": 2, "P2": 3},
             "proposals": 2, "skipped_cooldown": 1, "skipped_budget": 2},
            paused=True,
        )
        self.assertIn("Video controllati: <b>10</b>", text)
        self.assertIn("P0 <b>1</b>", text)
        self.assertIn("Proposte create: <b>2</b>", text)
        self.assertIn("continuazione automatica", text)

    def test_compliance_summary_markup_has_batch_actions(self):
        markup = yca.build_compliance_summary_markup("b123", 4)
        labels = [b["text"] for row in markup["inline_keyboard"] for b in row]
        calls = [b["callback_data"] for row in markup["inline_keyboard"] for b in row]
        self.assertIn("🚀 Approva TUTTE (4)", labels)
        self.assertIn("🗑️ Rifiuta TUTTE (4)", labels)
        self.assertEqual(calls, ["ytaudit_batch_all:b123", "ytaudit_batch_reject:b123"])
        self.assertIsNone(yca.build_compliance_summary_markup("b123", 0))

    @patch.object(yca, "send_proposal_card")
    @patch.object(yca, "generate_proposal_for_video")
    def test_main_full_mode_skips_clean_videos_and_sends_summary(self, mock_generate, _mock_card):
        catalog = [
            _video(video_id="clean"),
            _video(video_id="bad", title="Guadagna 500€ su WhatsApp"),
        ]
        prop = MagicMock()
        prop.model_dump.return_value = {"new_title": "fix", "rationale": "x"}
        prop.suggest_new_thumbnail = False
        prop.thumbnail_prompt = ""
        prop.new_title = "fix"
        mock_generate.return_value = prop
        monetization = MagicMock()
        monetization.risk = yca.RISK_OK
        monetization.findings = []
        monetization.checked_rules = 0
        monetization.to_dict.return_value = {}

        def _catalog_for(_yt, ch):
            return [v for v in catalog if v["channel"] == ch]

        with patch.dict(os.environ, {"YT_AUDIT_MODE": "full"}, clear=False), \
             patch.object(yca, "load_json", return_value=[]), \
             patch.object(yca, "cleanup_proposals_and_previews", return_value={}), \
             patch.object(yca, "get_youtube_service", return_value=MagicMock()), \
             patch.object(yca, "fetch_full_catalog", side_effect=_catalog_for), \
             patch.object(yca.ytac, "enrich_catalog_with_analytics", return_value=(0, {})), \
             patch.object(yca, "annotate_catalog_diagnostics", return_value={}), \
             patch.object(yca, "apply_analytics_diagnostics", return_value={}), \
             patch.object(yca, "evaluate_and_self_optimize", return_value=None), \
             patch.object(yca, "analyze_video_monetization", return_value=monetization), \
             patch.object(yca, "get_recently_proposed_video_ids", return_value=set()), \
             patch.object(yca, "collect_channel_booked_datetimes", return_value={}), \
             patch.object(yca, "save_json"), \
             patch.object(yca, "save_proposal_incremental"), \
             patch.object(yca, "_git_push_incremental", return_value=False), \
             patch.object(yca, "tg_post") as mock_tg, \
             patch.object(yca, "_UT"):
            yca.main()

        mock_generate.assert_called_once()
        self.assertEqual(mock_generate.call_args.args[0]["video_id"], "bad")
        self.assertIsNotNone(mock_generate.call_args.kwargs["violations"])  # violazioni passate all'AI
        summary_calls = [
            c for c in mock_tg.call_args_list
            if "Audit conformità" in str((c.kwargs.get("payload") or {}).get("text", ""))
        ]
        self.assertEqual(len(summary_calls), 1)

    @patch.object(yca, "send_proposal_card")
    @patch.object(yca, "generate_proposal_for_video")
    def test_main_full_mode_ignores_proposal_cap_and_seo_prompt_update(self, mock_generate, _mock_card):
        catalog = [
            _video(video_id=f"bad{i}", title="Guadagna 500€ su WhatsApp")
            for i in range(3)
        ]
        prop = MagicMock()
        prop.model_dump.return_value = {"new_title": "fix", "rationale": "x"}
        prop.suggest_new_thumbnail = False
        prop.thumbnail_prompt = ""
        prop.new_title = "fix"
        mock_generate.return_value = prop
        monetization = MagicMock()
        monetization.risk = yca.RISK_OK
        monetization.findings = []
        monetization.checked_rules = 0
        monetization.to_dict.return_value = {}

        def _catalog_for(_yt, ch):
            return [v for v in catalog if v["channel"] == ch]

        def _load_json(path, default=None):
            if str(path) in (str(yca.PROPOSALS_FILE), str(yca.HISTORY_FILE)):
                return []
            return {"version": 1, "guidelines": {}}

        saved = []
        with patch.dict(os.environ, {"YT_AUDIT_MODE": "full", "YT_AUDIT_MAX_PROPOSALS": "1"}, clear=False), \
             patch.object(yca, "MAX_TOTAL_PROPOSALS", 1), \
             patch.object(yca, "AUDIT_MAX_PROPOSALS", 1), \
             patch.object(yca, "load_json", side_effect=_load_json), \
             patch.object(yca, "cleanup_proposals_and_previews", return_value={}), \
             patch.object(yca, "get_youtube_service", return_value=MagicMock()), \
             patch.object(yca, "fetch_full_catalog", side_effect=_catalog_for), \
             patch.object(yca.ytac, "enrich_catalog_with_analytics", return_value=(0, {})), \
             patch.object(yca, "annotate_catalog_diagnostics", return_value={}), \
             patch.object(yca, "apply_analytics_diagnostics", return_value={}), \
             patch.object(yca, "evaluate_and_self_optimize") as mock_meta, \
             patch.object(yca, "_load_catalog_cache") as mock_cache, \
             patch.object(yca, "analyze_video_monetization", return_value=monetization), \
             patch.object(yca, "get_recently_proposed_video_ids", return_value=set()), \
             patch.object(yca, "collect_channel_booked_datetimes", return_value={}), \
             patch.object(yca, "save_json"), \
             patch.object(yca, "save_proposal_incremental", side_effect=lambda rec, **kw: saved.append(rec)), \
             patch.object(yca, "_git_push_incremental", return_value=False), \
             patch.object(yca, "tg_post"), \
             patch.object(yca, "_UT"):
            yca.main()

        # YT_AUDIT_MAX_PROPOSALS=1 non deve tagliare la coda di conformita:
        # in full il tetto e il catalogo stesso, non il limite per run.
        self.assertEqual(mock_generate.call_count, 3)
        self.assertEqual(len(saved), 3)
        mock_meta.assert_not_called()
        mock_cache.assert_not_called()


    @patch.object(yca, "send_proposal_card")
    @patch.object(yca, "generate_proposal_for_video")
    def test_main_full_mode_does_not_save_hop_cache(self, mock_generate, _mock_card):
        catalog = [
            _video(video_id=f"bad{i}", title="Guadagna 500€ su WhatsApp")
            for i in range(3)
        ]
        prop = MagicMock()
        prop.model_dump.return_value = {"new_title": "fix", "rationale": "x"}
        prop.suggest_new_thumbnail = False
        prop.thumbnail_prompt = ""
        prop.new_title = "fix"

        def _slow_generate(*_args, **_kwargs):
            time.sleep(0.05)
            return prop

        mock_generate.side_effect = _slow_generate
        monetization = MagicMock()
        monetization.risk = yca.RISK_OK
        monetization.findings = []
        monetization.checked_rules = 0
        monetization.to_dict.return_value = {}

        def _catalog_for(_yt, ch):
            return [v for v in catalog if v["channel"] == ch]

        handoff = MagicMock()
        saved = []

        def _load_json(path, default=None):
            if str(path) in (str(yca.PROPOSALS_FILE), str(yca.HISTORY_FILE)):
                return []
            return {"version": 1, "guidelines": {}}

        with patch.dict(os.environ, {"YT_AUDIT_MODE": "full", "YT_AUDIT_WORKERS": "1"}, clear=False), \
             patch.object(yca, "AUDIT_BUDGET_SECONDS", 0.01), \
             patch.object(yca, "load_json", side_effect=_load_json), \
             patch.object(yca, "cleanup_proposals_and_previews", return_value={}), \
             patch.object(yca, "get_youtube_service", return_value=MagicMock()), \
             patch.object(yca, "fetch_full_catalog", side_effect=_catalog_for), \
             patch.object(yca.ytac, "enrich_catalog_with_analytics", return_value=(0, {})), \
             patch.object(yca, "annotate_catalog_diagnostics", return_value={}), \
             patch.object(yca, "apply_analytics_diagnostics", return_value={}), \
             patch.object(yca, "_save_catalog_cache") as mock_save_cache, \
             patch.object(yca.workflow_handoff, "get_continuation_hop", return_value=0), \
             patch.object(yca.workflow_handoff, "get_max_continuation_hops", return_value=4), \
             patch.object(yca.workflow_handoff, "write_github_handoff_outputs", handoff), \
             patch.object(yca, "analyze_video_monetization", return_value=monetization), \
             patch.object(yca, "collect_channel_booked_datetimes", return_value={}), \
             patch.object(yca, "save_json"), \
             patch.object(yca, "save_proposal_incremental", side_effect=lambda rec, **kw: saved.append(rec)), \
             patch.object(yca, "_git_push_incremental", return_value=False), \
             patch.object(yca, "tg_post"), \
             patch.object(yca, "_UT"):
            yca.main()

        # Pausa per budget: in full la cache hop non va salvata (esclude i non pubblici).
        self.assertEqual(len(saved), 1)
        self.assertTrue(handoff.call_args.kwargs["needs_continue"])
        mock_save_cache.assert_not_called()


class TestApplyDelete(unittest.TestCase):
    def _delete_proposal(self, **over):
        p = _proposal(status="approved_delete", delete_confirmed_at="2026-12-15T10:00:00+00:00")
        p.update(over)
        return p

    @staticmethod
    def _yt_with_live_status(*, found=True, privacy="public", publish_at=""):
        yt = MagicMock()
        if found:
            yt.videos.return_value.list.return_value.execute.return_value = {
                "items": [
                    {
                        "id": "vid1",
                        "snippet": {"title": "Titolo live"},
                        "status": {"privacyStatus": privacy, "publishAt": publish_at},
                    }
                ]
            }
        else:
            yt.videos.return_value.list.return_value.execute.return_value = {"items": []}
        return yt

    @patch("yt_catalog_apply.get_youtube_service")
    def test_apply_delete_reads_live_status_and_calls_youtube_delete(self, mock_get_yt):
        mock_yt = self._yt_with_live_status()
        mock_get_yt.return_value = mock_yt
        parts = yca_apply.apply_single(self._delete_proposal(), "delete")
        self.assertEqual(parts, ["Eliminato"])
        mock_yt.videos().list.assert_called_once_with(part="status,snippet", id="vid1")
        mock_yt.videos().delete.assert_called_once_with(id="vid1")

    @patch("yt_catalog_apply.get_youtube_service")
    def test_apply_delete_allows_public_video_with_past_publish_at(self, mock_get_yt):
        past = (datetime.now(timezone.utc) - timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
        mock_yt = self._yt_with_live_status(privacy="public", publish_at=past)
        mock_get_yt.return_value = mock_yt
        self.assertEqual(yca_apply.apply_single(self._delete_proposal(), "delete"), ["Eliminato"])
        mock_yt.videos().delete.assert_called_once_with(id="vid1")

    @patch("yt_catalog_apply.get_youtube_service")
    def test_apply_delete_blocks_private_unlisted_and_scheduled_live(self, mock_get_yt):
        future = (datetime.now(timezone.utc) + timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
        # Lo snapshot della proposta dice "pubblico, non programmato": deve contare solo lo stato live.
        stale_snapshot = {"privacy_status": "public", "publish_at": ""}
        for privacy, publish_at in (
            ("private", ""),
            ("private", future),
            ("unlisted", ""),
            ("public", future),
        ):
            mock_yt = self._yt_with_live_status(privacy=privacy, publish_at=publish_at)
            mock_get_yt.return_value = mock_yt
            with self.assertRaises(RuntimeError, msg=f"{privacy}/{publish_at}"):
                yca_apply.apply_single(self._delete_proposal(current=stale_snapshot), "delete")
            mock_yt.videos().delete.assert_not_called()

    @patch("yt_catalog_apply.get_youtube_service")
    def test_apply_delete_treats_missing_video_as_already_deleted(self, mock_get_yt):
        # Video assente dalla risposta di videos().list.
        yt = self._yt_with_live_status(found=False)
        mock_get_yt.return_value = yt
        self.assertEqual(yca_apply.apply_single(self._delete_proposal(), "delete"), ["Già eliminato"])
        yt.videos().delete.assert_not_called()

        # videos().list risponde 404: stesso esito, senza errore.
        yt = MagicMock()
        yt.videos.return_value.list.return_value.execute.side_effect = HttpError(
            MagicMock(status=404, reason="Not Found"), b"not found"
        )
        mock_get_yt.return_value = yt
        self.assertEqual(yca_apply.apply_single(self._delete_proposal(), "delete"), ["Già eliminato"])
        yt.videos().delete.assert_not_called()

    @patch("yt_catalog_apply.get_youtube_service")
    def test_apply_delete_404_on_delete_is_already_deleted(self, mock_get_yt):
        # 404 sulla delete vera: il video è già sparito, nessun errore.
        yt = self._yt_with_live_status()
        yt.videos().delete.return_value.execute.side_effect = HttpError(
            MagicMock(status=404, reason="Not Found"), b"not found"
        )
        mock_get_yt.return_value = yt
        self.assertEqual(yca_apply.apply_single(self._delete_proposal(), "delete"), ["Già eliminato"])

    @patch("yt_catalog_apply.get_youtube_service")
    def test_apply_delete_reraises_non_404_http_errors(self, mock_get_yt):
        # Errore non-404 sulla lettura dello stato: deve propagare, non diventare "Già eliminato".
        yt = MagicMock()
        yt.videos.return_value.list.return_value.execute.side_effect = HttpError(
            MagicMock(status=500, reason="Server Error"), b"boom"
        )
        mock_get_yt.return_value = yt
        with self.assertRaises(HttpError):
            yca_apply.apply_single(self._delete_proposal(), "delete")
        yt.videos().delete.assert_not_called()

        # Errore non-404 sulla delete: deve propagare.
        yt = self._yt_with_live_status()
        yt.videos().delete.return_value.execute.side_effect = HttpError(
            MagicMock(status=403, reason="Forbidden"), b"denied"
        )
        mock_get_yt.return_value = yt
        with self.assertRaises(HttpError):
            yca_apply.apply_single(self._delete_proposal(), "delete")

    @patch("yt_catalog_apply.get_youtube_service")
    def test_apply_delete_blocks_unparseable_publish_at(self, mock_get_yt):
        # publishAt illeggibile: fail-closed come per un video programmato.
        yt = self._yt_with_live_status(privacy="public", publish_at="non-una-data")
        mock_get_yt.return_value = yt
        with self.assertRaises(RuntimeError):
            yca_apply.apply_single(self._delete_proposal(), "delete")
        yt.videos().delete.assert_not_called()

    @patch("yt_catalog_apply.get_youtube_service")
    def test_apply_delete_requires_explicit_double_confirmation(self, mock_get_yt):
        mock_get_yt.return_value = self._yt_with_live_status()
        for over in (
            {"status": "pending"},
            {"delete_confirmed_at": ""},
            {"action": "meta"},
        ):
            with self.assertRaises(RuntimeError):
                yca_apply.apply_single(self._delete_proposal(**over), "delete")
        mock_get_yt.return_value.videos().delete.assert_not_called()

    def test_quota_cost_for_delete(self):
        guard = YouTubeQuotaGuard()
        self.assertEqual(guard.estimate_proposal_cost(self._delete_proposal(), "delete"), 50)


class TestHttpErrorStatus(unittest.TestCase):
    """_http_error_status: legge resp.status, poi status_code, e converte a int."""

    def test_prefers_resp_status(self):
        err = HttpError(MagicMock(status=404, reason="Not Found"), b"")
        self.assertEqual(yca_apply._http_error_status(err), 404)

    def test_coerces_string_status_to_int(self):
        err = HttpError(MagicMock(status="429", reason="Too Many Requests"), b"")
        self.assertEqual(yca_apply._http_error_status(err), 429)

    def test_falls_back_to_status_code(self):
        err = Exception("no resp")
        err.status_code = "500"
        self.assertEqual(yca_apply._http_error_status(err), 500)

    def test_non_int_status_code_returns_none(self):
        for bad in ("boom", ["x"], object()):
            err = Exception("no resp")
            err.status_code = bad
            self.assertIsNone(yca_apply._http_error_status(err), repr(bad))

    def test_missing_status_returns_none(self):
        self.assertIsNone(yca_apply._http_error_status(Exception("niente stato")))


class TestTelegramFlow(unittest.TestCase):
    def setUp(self):
        self.client = wh.app.test_client()

    @staticmethod
    def _cb(data, uid=42):
        return {
            "callback_query": {
                "id": "cb1",
                "from": {"id": uid},
                "message": {"chat": {"id": 10}, "message_id": 20},
                "data": data,
            }
        }

    @patch("api.webhook._http_post")
    @patch("api.webhook.tg_post")
    def test_ytaudit_full_dispatches_mode_full(self, mock_tg, mock_post):
        mock_post.return_value = MagicMock(status_code=204)
        resp = self.client.post(
            "/api/webhook",
            json={"message": {"from": {"id": 42}, "chat": {"id": 10}, "text": "/ytaudit full"}},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(mock_post.call_args.kwargs["json"]["inputs"], {"mode": "full"})

    @patch("api.webhook._http_post")
    @patch("api.webhook.tg_post")
    def test_ytaudit_without_slash_is_silent(self, mock_tg, mock_post):
        resp = self.client.post(
            "/api/webhook",
            json={"message": {"from": {"id": 42}, "chat": {"id": 10}, "text": "yaudit full"}},
        )
        self.assertEqual(resp.status_code, 200)
        mock_post.assert_not_called()
        mock_tg.assert_not_called()

    @patch("api.webhook._http_post")
    @patch("api.webhook.tg_post")
    def test_ytaudit_unauthorized_user_is_silent(self, mock_tg, mock_post):
        resp = self.client.post(
            "/api/webhook",
            json={"message": {"from": {"id": 999}, "chat": {"id": 10}, "text": "/ytaudit full"}},
        )
        self.assertEqual(resp.status_code, 200)
        mock_post.assert_not_called()
        mock_tg.assert_not_called()

    @patch("api.webhook.tg_post")
    @patch("api.webhook._gh_get_json_content")
    def test_delete_first_click_only_asks_confirmation(self, mock_read, mock_tg):
        mock_read.return_value = [_proposal()]
        resp = self.client.post("/api/webhook", json=self._cb("ytaudit_delete:b1_vid1"))
        self.assertEqual(resp.status_code, 200)
        edits = [c for c in mock_tg.call_args_list if c.args[0] == "editMessageReplyMarkup"]
        self.assertEqual(len(edits), 1)
        keyboard = edits[0].args[1]["reply_markup"]["inline_keyboard"]
        callbacks = [b["callback_data"] for row in keyboard for b in row]
        self.assertIn("ytaudit_delete_confirm:b1_vid1", callbacks)
        self.assertIn("ytaudit_delete_cancel:b1_vid1", callbacks)

    @patch("api.webhook._http_post")
    @patch("api.webhook._mutate_github_json_with_retry")
    @patch("api.webhook._gh_get_json_content")
    @patch("api.webhook.tg_post")
    def test_delete_confirm_sets_status_and_dispatches_apply(self, mock_tg, mock_read, mock_mutate, mock_post):
        mock_read.return_value = [_proposal()]
        mock_mutate.return_value = ({"id": "b1_vid1"}, False)
        mock_post.return_value = MagicMock(status_code=204)

        resp = self.client.post("/api/webhook", json=self._cb("ytaudit_delete_confirm:b1_vid1"))
        self.assertEqual(resp.status_code, 200)

        mut_fn = mock_mutate.call_args.args[1]
        item = {"id": "b1_vid1", "action": "delete", "status": "pending"}
        (updated, already), changed = mut_fn([item])
        self.assertFalse(already)
        self.assertTrue(changed)
        self.assertEqual(updated["status"], "approved_delete")
        self.assertTrue(updated.get("delete_confirmed_at"))

        self.assertEqual(mock_post.call_args.kwargs["json"]["inputs"]["apply_mode"], "delete")

    @patch("api.webhook.tg_post")
    @patch("api.webhook._gh_get_json_content")
    def test_delete_cancel_restores_standard_markup(self, mock_read, mock_tg):
        mock_read.return_value = [_proposal()]
        self.client.post("/api/webhook", json=self._cb("ytaudit_delete_cancel:b1_vid1"))
        edit = [c for c in mock_tg.call_args_list if c.args[0] == "editMessageReplyMarkup"][0]
        callbacks = [
            b["callback_data"]
            for row in edit.args[1]["reply_markup"]["inline_keyboard"]
            for b in row
        ]
        self.assertIn("ytaudit_all:b1_vid1", callbacks)
        self.assertIn("ytaudit_delete:b1_vid1", callbacks)


if __name__ == "__main__":
    unittest.main()
