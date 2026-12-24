import unittest

import notion_mapping as nm


class TestChannelMapping(unittest.TestCase):
    def test_channel_to_notion(self):
        self.assertEqual(nm.channel_to_notion("channel_a"), "Channel A")
        self.assertEqual(nm.channel_to_notion("channel_b"), "Channel B")
        self.assertEqual(nm.channel_to_notion("CHANNEL_B"), "Channel B")
        self.assertEqual(nm.channel_to_notion(""), "Channel A")

    def test_notion_to_channel(self):
        self.assertEqual(nm.notion_to_channel("Channel A"), "channel_a")
        self.assertEqual(nm.notion_to_channel("Channel B"), "channel_b")
        self.assertEqual(nm.notion_to_channel("sconosciuto"), "channel_a")

    def test_channel_from_artist(self):
        self.assertEqual(nm.channel_from_artist("Channel B"), "channel_b")
        self.assertEqual(nm.channel_from_artist("phonk edit"), "channel_b")
        self.assertEqual(nm.channel_from_artist("Channel A"), "channel_a")


class TestLanguageMapping(unittest.TestCase):
    def test_language_to_notion(self):
        self.assertEqual(nm.language_to_notion("it"), "IT")
        self.assertEqual(nm.language_to_notion("EN"), "EN")
        self.assertEqual(nm.language_to_notion("de"), "DE")
        self.assertEqual(nm.language_to_notion("multi"), "MULTI")
        self.assertEqual(nm.language_to_notion(""), "MULTI")
        self.assertEqual(nm.language_to_notion("xx"), "MULTI")


class TestPublishStatus(unittest.TestCase):
    def test_pending_is_proposto(self):
        self.assertEqual(nm.publish_status_for("pending"), "Proposto")

    def test_skipped_is_bozza(self):
        self.assertEqual(nm.publish_status_for("skipped"), "Bozza")

    def test_all_ok_is_pubblicato(self):
        self.assertEqual(
            nm.publish_status_for("applied", {"youtube": "OK (url)", "instagram": "OK"}),
            "Pubblicato",
        )

    def test_partial_is_pubblicato(self):
        self.assertEqual(
            nm.publish_status_for("partial", {"youtube": "OK", "instagram": "errore"}),
            "Pubblicato",
        )

    def test_all_ko_is_fallito(self):
        self.assertEqual(
            nm.publish_status_for("error", {"youtube": "errore", "instagram": "errore"}),
            "Fallito",
        )

    def test_applied_without_outcomes_is_pubblicato(self):
        self.assertEqual(nm.publish_status_for("applied"), "Pubblicato")

    def test_error_without_outcomes_is_fallito(self):
        self.assertEqual(nm.publish_status_for("error"), "Fallito")

    def test_explicit_approved_and_scheduled(self):
        self.assertEqual(nm.publish_status_for("approved"), "Approvato")
        self.assertEqual(nm.publish_status_for("scheduled"), "Programmato")


class TestMonetization(unittest.TestCase):
    def test_values(self):
        self.assertEqual(nm.monetization_to_notion("attiva"), "Attiva")
        self.assertEqual(nm.monetization_to_notion("Disattivata"), "Disattivata")
        self.assertEqual(nm.monetization_to_notion(""), "Da verificare")
        self.assertEqual(nm.monetization_to_notion("boh"), "Da verificare")


class TestRecordName(unittest.TestCase):
    def test_name_is_stable_and_slugged(self):
        name = nm.build_record_name("channel_b", "2026-12-12T10:00:00", "Titolo: con spazi!")
        self.assertEqual(name, "channel_b-2026-12-12-titolo-con-spazi")

    def test_name_fallbacks(self):
        self.assertEqual(nm.build_record_name("", "", ""), "channel_a-0000-00-00-video")


if __name__ == "__main__":
    unittest.main()
