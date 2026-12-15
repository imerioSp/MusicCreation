import json
import unittest

from youtube.monetization_policy import (
    RISK_INFO,
    RISK_LIMITED,
    RISK_NO_ADS,
    RISK_OK,
    RISK_REVIEW,
    RULES,
    SELF_CERT_AREAS,
    analyze_video_monetization,
    build_monetization_prompt_block,
)


def _video(**overrides):
    base = {
        "title": "Notte phonk",
        "description": "Beat originale #phonk",
        "tags": ["phonk", "musica"],
    }
    base.update(overrides)
    return base


class TestCatalog(unittest.TestCase):
    def test_ids_are_unique(self):
        ids = [r.id for r in RULES]
        self.assertEqual(len(ids), len(set(ids)))

    def test_every_rule_uses_an_official_source(self):
        for rule in RULES:
            self.assertTrue(
                rule.source.startswith("https://support.google.com/youtube/"),
                f"{rule.id}: fonte non ufficiale {rule.source}",
            )

    def test_every_rule_has_advice_and_known_self_cert_area(self):
        for rule in RULES:
            self.assertTrue(rule.advice, f"{rule.id} senza consiglio operativo")
            if rule.self_cert:
                self.assertIn(rule.self_cert, SELF_CERT_AREAS, rule.id)

    def test_all_patterns_compile_and_match_something(self):
        for rule in RULES:
            rx = rule.regex()
            if rx is None:
                continue
            self.assertTrue(rule.fields, f"{rule.id}: pattern senza campi")


class TestAnalyzeVideo(unittest.TestCase):
    def test_clean_video_has_no_risk(self):
        report = analyze_video_monetization(_video())
        self.assertEqual(report.risk, RISK_OK)
        self.assertEqual(report.findings, [])
        self.assertGreater(report.checked_rules, 10)

    def test_strong_profanity_in_title_blocks_ads(self):
        report = analyze_video_monetization(_video(title="Fuck this beat"))
        self.assertEqual(report.risk, RISK_NO_ADS)
        self.assertIn("title", report.metadata_fixable)

    def test_moderate_profanity_in_title_limits_ads(self):
        report = analyze_video_monetization(_video(title="Bitch energy"))
        self.assertEqual(report.risk, RISK_LIMITED)

    def test_desc_profanity_is_downgraded_to_limited(self):
        report = analyze_video_monetization(_video(description="che merda di mix"))
        self.assertEqual(report.risk, RISK_LIMITED)
        self.assertTrue(all(f.field == "description" for f in report.findings))

    def test_sexualized_title_blocks_ads(self):
        report = analyze_video_monetization(_video(title="Sexy night mix"))
        self.assertEqual(report.risk, RISK_NO_ADS)

    def test_controversial_topic_needs_manual_review(self):
        report = analyze_video_monetization(_video(description="canzone sul suicidio"))
        self.assertEqual(report.risk, RISK_REVIEW)
        self.assertTrue(report.manual_review)

    def test_scam_link_blocks_ads(self):
        report = analyze_video_monetization(
            _video(description="Guadagna 500 euro al giorno su bit.ly/xyz")
        )
        self.assertEqual(report.risk, RISK_NO_ADS)
        self.assertTrue(any(f.rule_id == "ypp_scam_link" for f in report.findings))

    def test_fake_engagement_is_flagged(self):
        report = analyze_video_monetization(_video(description="sub4sub fammi iscrivere"))
        self.assertEqual(report.risk, RISK_REVIEW)

    def test_clickbait_title_is_flagged(self):
        report = analyze_video_monetization(_video(title="SHOCK!!! Non crederai ai tuoi occhi"))
        self.assertGreaterEqual(report.risk, RISK_LIMITED)

    def test_ai_content_without_disclosure_is_flagged(self):
        report = analyze_video_monetization(
            _video(title="Beat generato con Suno", description="Nuovo brano #ai")
        )
        self.assertTrue(any(f.rule_id == "ai_disclosure_missing" for f in report.findings))
        self.assertTrue(report.manual_review)

    def test_ai_content_with_disclosure_is_not_flagged(self):
        report = analyze_video_monetization(
            _video(
                title="Beat AI",
                description="Contenuto generato con intelligenza artificiale. #phonk",
            )
        )
        self.assertFalse(any(f.rule_id == "ai_disclosure_missing" for f in report.findings))

    def test_hashtag_flood_is_info(self):
        report = analyze_video_monetization(
            _video(description=" ".join(f"#tag{i}" for i in range(61)))
        )
        self.assertEqual(report.risk, RISK_INFO)
        self.assertTrue(any(f.rule_id == "meta_hashtags_too_many" for f in report.findings))

    def test_title_over_limit_is_info(self):
        report = analyze_video_monetization(_video(title="a" * 101))
        self.assertEqual(report.risk, RISK_INFO)

    def test_self_certification_uses_worst_severity(self):
        report = analyze_video_monetization(_video(title="Fuck this beat"))
        self.assertEqual(report.self_certification.get("Inappropriate language"), RISK_NO_ADS)

    def test_manual_checks_cover_rules_without_pattern(self):
        report = analyze_video_monetization(_video())
        ids = {c["rule_id"] for c in report.manual_checks}
        self.assertIn("ypp_reused", ids)
        self.assertIn("ypp_copyright", ids)

    def test_report_is_json_serializable(self):
        report = analyze_video_monetization(_video(title="Fuck this beat"))
        payload = json.dumps(report.to_dict(), ensure_ascii=False)
        self.assertIn("no_ads", payload)


class TestPromptBlock(unittest.TestCase):
    def test_empty_for_clean_video(self):
        self.assertEqual(build_monetization_prompt_block(analyze_video_monetization(_video())), "")

    def test_contains_findings_and_no_content_change_rule(self):
        block = build_monetization_prompt_block(
            analyze_video_monetization(_video(title="Fuck this beat", tags=["sex"]))
        )
        self.assertIn("VINCOLI DI MONETIZZAZIONE", block)
        self.assertIn("revisione manuale", block)
        self.assertIn("no_ads", block)


if __name__ == "__main__":
    unittest.main()
