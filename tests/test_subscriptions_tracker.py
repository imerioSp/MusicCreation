import datetime
import unittest

import subscriptions_tracker as st


class TestSubscriptionsTracker(unittest.TestCase):
    def test_upsert_and_totals(self):
        subs = []
        billing = [
            {
                "account": "imerio91@gmail.com",
                "service": "Grok Bot (The X Subscription)",
                "amount_eur": 35.0,
                "frequency": "monthly",
                "next_renewal_date": "2026-12-18",
                "is_recurring": True,
                "notes": "Google Play - web costa 28 EUR",
            },
            {
                "account": "imerio91@gmail.com",
                "service": "Ordine Amazon singolo",
                "amount_eur": 19.99,
                "frequency": "one_off",
                "is_recurring": False,
            },
        ]
        changed = st.upsert_subscriptions(subs, billing, today=datetime.date(2026, 11, 23))
        self.assertTrue(changed)
        self.assertEqual(len(subs), 1)
        count, m, y = st.compute_totals(subs)
        self.assertEqual(count, 1)
        self.assertEqual(m, 35.0)
        self.assertEqual(y, 420.0)

    def test_monthly_cost_normalizes_frequency_casing_and_whitespace(self):
        # Frequenze salvate con casing/spazi diversi non devono valere 0 €/mese.
        self.assertEqual(st.monthly_cost_eur({"amount_eur": 120, "frequency": "Yearly"}), 10.0)
        self.assertEqual(st.monthly_cost_eur({"amount_eur": 30, "frequency": "  Quarterly "}), 10.0)
        self.assertEqual(st.monthly_cost_eur({"amount_eur": 10, "frequency": "WEEKLY"}), 43.3)
        self.assertEqual(st.monthly_cost_eur({"amount_eur": 9.99, "frequency": "Monthly"}), 9.99)
        self.assertEqual(st.monthly_cost_eur({"amount_eur": 9.99, "frequency": "one_off"}), 0.0)

    def test_alert_fires_once_within_5_days(self):
        sent = []
        subs = [{
            "id": "s_1",
            "key": "imerio91_grok",
            "status": "active",
            "account": "imerio91@gmail.com",
            "service": "Grok Bot",
            "amount_eur": 35.0,
            "frequency": "monthly",
            "next_renewal_date": "2026-12-18",
            "notes": "",
            "last_alerted_for": "",
        }]
        # 5 giorni prima -> deve scattare
        changed1 = st.check_upcoming_renewals(
            subs,
            lambda txt, reply_markup=None: sent.append((txt, reply_markup)),
            days_ahead=5,
            today=datetime.date(2026, 12, 13),
        )
        self.assertTrue(changed1)
        self.assertEqual(len(sent), 1)
        self.assertIn("tra 5 giorni", sent[0][0])

        # Giorno dopo stesso ciclo -> non deve ri-spammare
        changed2 = st.check_upcoming_renewals(
            subs,
            lambda txt, reply_markup=None: sent.append((txt, reply_markup)),
            days_ahead=5,
            today=datetime.date(2026, 12, 14),
        )
        self.assertFalse(changed2)
        self.assertEqual(len(sent), 1)

    def test_advance_expired_renewal(self):
        subs = [{
            "id": "s_1",
            "status": "active",
            "frequency": "monthly",
            "next_renewal_date": "2026-11-15",
            "last_alerted_for": "2026-11-15",
        }]
        changed = st.advance_expired_renewals(subs, today=datetime.date(2026, 11, 23))
        self.assertTrue(changed)
        self.assertEqual(subs[0]["next_renewal_date"], "2026-12-15")
        self.assertEqual(subs[0]["last_alerted_for"], "")

    def test_normalize_frequency_mappa_casing_e_sinonimi(self):
        self.assertEqual(st.normalize_frequency("Monthly"), "monthly")
        self.assertEqual(st.normalize_frequency("  MENSILE  "), "monthly")
        self.assertEqual(st.normalize_frequency("mese"), "monthly")
        self.assertEqual(st.normalize_frequency("30d"), "monthly")
        self.assertEqual(st.normalize_frequency("Yearly"), "yearly")
        self.assertEqual(st.normalize_frequency("ANNUO"), "yearly")
        self.assertEqual(st.normalize_frequency("12m"), "yearly")
        self.assertEqual(st.normalize_frequency("Quarterly"), "quarterly")
        self.assertEqual(st.normalize_frequency("trimestrale"), "quarterly")
        self.assertEqual(st.normalize_frequency("3m"), "quarterly")
        self.assertEqual(st.normalize_frequency("Weekly"), "weekly")
        self.assertEqual(st.normalize_frequency("settimanale"), "weekly")
        self.assertEqual(st.normalize_frequency(""), "one_off")
        self.assertEqual(st.normalize_frequency(None), "one_off")
        self.assertEqual(st.normalize_frequency("sconosciuto"), "one_off")

    def test_legacy_capitalized_yearly_frequency_is_not_advanced_monthly(self):
        subs = [{
            "id": "s_y",
            "status": "active",
            "frequency": "Yearly",
            "next_renewal_date": "2025-01-01",
        }]
        changed = st.advance_expired_renewals(subs, today=datetime.date(2026, 6, 1))
        self.assertTrue(changed)
        self.assertEqual(subs[0]["next_renewal_date"], "2027-01-01")

    def test_legacy_frequency_casing_does_not_fake_frequency_change_anomaly(self):
        existing = {
            "id": "s_1",
            "service": "Spotify",
            "account": "a@b.it",
            "amount_eur": 10.99,
            "frequency": "Monthly",
        }
        anomaly = st._detect_amount_anomaly(
            existing, 12.99, "monthly", today_iso="2026-11-25"
        )
        self.assertIsNotNone(anomaly)
        self.assertEqual(anomaly["kind"], "increase")

    def test_check_upcoming_renewals_normalizes_legacy_frequency_label(self):
        sent = []
        subs = [{
            "id": "s_1",
            "status": "active",
            "service": "Cloud",
            "account": "a@b.it",
            "amount_eur": 120.0,
            "frequency": "Yearly",
            "next_renewal_date": "2026-12-18",
            "last_alerted_for": "",
        }]
        changed = st.check_upcoming_renewals(
            subs,
            lambda txt, reply_markup=None: sent.append(txt),
            days_ahead=5,
            today=datetime.date(2026, 12, 15),
        )
        self.assertTrue(changed)
        self.assertIn("annuale", sent[0])
        self.assertNotIn("Yearly", sent[0])



    def test_respects_explicit_non_recurring_and_skips_bank_statements(self):
        subs = []
        billing = [
            {"account": "a@b.it", "service": "American Express Estratto Conto", "amount_eur": 0.0, "frequency": "monthly", "is_recurring": False},
            {"account": "a@b.it", "service": "ING Domiciliazione Bancaria", "amount_eur": 200.0, "frequency": "monthly", "is_recurring": True},
        ]
        changed = st.upsert_subscriptions(subs, billing, today=datetime.date(2026, 11, 25))
        self.assertFalse(changed)
        self.assertEqual(subs, [])


    def test_detects_price_increase_anomaly_and_notifies(self):
        subs = [{
            "id": "s_tim",
            "key": "imerio91_gmail_com_tim_linea_fissa",
            "status": "active",
            "account": "imerio91@gmail.com",
            "service": "TIM Linea Fissa",
            "amount_eur": 39.90,
            "frequency": "monthly",
            "next_renewal_date": "2026-12-09",
            "notes": "",
            "last_alerted_for": "",
        }]
        anomalies = []
        changed = st.upsert_subscriptions(
            subs,
            [{
                "account": "imerio91@gmail.com",
                "service": "TIM Linea Fissa",
                "amount_eur": 44.90,
                "frequency": "monthly",
                "next_renewal_date": "2027-01-09",
                "is_recurring": True,
                "notes": "Adeguamento ISTAT",
            }],
            today=datetime.date(2026, 12, 9),
            anomalies_out=anomalies,
        )
        self.assertTrue(changed)
        self.assertEqual(len(anomalies), 1)
        self.assertEqual(anomalies[0]["kind"], "increase")
        self.assertEqual(anomalies[0]["delta_eur"], 5.0)
        self.assertEqual(subs[0]["previous_amount_eur"], 39.90)

        sent = []
        n = st.notify_price_anomalies(anomalies, lambda txt, reply_markup=None: sent.append((txt, reply_markup)))
        self.assertEqual(n, 1)
        self.assertIn("Rincaro Rilevato", sent[0][0])
        self.assertIn("+5.00 €", sent[0][0])
        self.assertIn("+60.00 €/anno", sent[0][0])

    def test_ignores_tiny_rounding_difference_and_cleans_bank_statements(self):
        subs = [
            {
                "id": "s_1",
                "key": "a_b_it_spotify",
                "status": "active",
                "account": "a@b.it",
                "service": "Spotify",
                "amount_eur": 10.99,
                "frequency": "monthly",
                "next_renewal_date": "2026-12-01",
            },
            {
                "id": "s_2",
                "key": "a_b_it_ing",
                "status": "active",
                "account": "a@b.it",
                "service": "ING Domiciliazione Bancaria",
                "amount_eur": 231.44,
                "frequency": "monthly",
                "next_renewal_date": "2026-12-23",
            },
        ]
        cleaned = st.cleanup_non_subscriptions(subs)
        self.assertTrue(cleaned)
        self.assertEqual(subs[1]["status"], "archived_non_sub")

        anomalies = []
        st.upsert_subscriptions(
            subs,
            [{"account": "a@b.it", "service": "Spotify", "amount_eur": 11.09, "frequency": "monthly", "is_recurring": True}],
            today=datetime.date(2026, 11, 25),
            anomalies_out=anomalies,
        )
        self.assertEqual(anomalies, [])

    def test_parse_amount_eur_handles_thousands_separators_and_currency(self):
        self.assertEqual(st.parse_amount_eur("1.234,56 €"), 1234.56)
        self.assertEqual(st.parse_amount_eur("1,234.56"), 1234.56)
        self.assertEqual(st.parse_amount_eur("1.234.567,89"), 1234567.89)
        self.assertEqual(st.parse_amount_eur("€ 12,50"), 12.5)
        self.assertEqual(st.parse_amount_eur("39.90"), 39.9)
        self.assertEqual(st.parse_amount_eur("1,234"), 1234.0)
        self.assertEqual(st.parse_amount_eur(""), 0.0)
        self.assertEqual(st.parse_amount_eur("nessun importo"), 0.0)
        self.assertEqual(st.parse_amount_eur(True), 0.0)

    def test_parse_amount_eur_uses_babel_for_localized_parsing(self):
        self.assertEqual(st.parse_amount_eur("1.234,56 €", locale="it_IT"), 1234.56)
        self.assertEqual(st.parse_amount_eur("1,234.56 USD", locale="en_US"), 1234.56)
        self.assertEqual(st.parse_amount_eur("1,234", locale="it_IT"), 1.23)
        self.assertEqual(st.parse_amount_eur("1,234", locale="en_US"), 1234.0)
        self.assertEqual(st.parse_amount_eur("-1.234,56 €", locale="it_IT"), -1234.56)
        self.assertEqual(st.parse_amount_eur("  €  1.234,56  ", locale="it_IT"), 1234.56)

    def test_parse_amount_eur_falls_back_without_babel_or_on_invalid_locale(self):
        self.assertEqual(st.parse_amount_eur("1,234", locale="not_a_locale"), 1234.0)
        original = st.parse_decimal
        try:
            st.parse_decimal = None
            self.assertEqual(st.parse_amount_eur("1.234,56 €"), 1234.56)
            self.assertEqual(st.parse_amount_eur("1,234"), 1234.0)
        finally:
            st.parse_decimal = original

    def test_babel_availability_flag_is_consistent(self):
        self.assertIsInstance(st.BABEL_AVAILABLE, bool)
        self.assertEqual(st.BABEL_AVAILABLE, st.parse_decimal is not None)

    def test_parse_amount_eur_auto_detects_locale_with_babel(self):
        if not st.BABEL_AVAILABLE:
            self.skipTest("Babel non installato: ramo opzionale non applicabile")
        self.assertEqual(st.parse_amount_eur("1.234,56 €"), 1234.56)
        self.assertEqual(st.parse_amount_eur("1,234.56 USD"), 1234.56)
        self.assertEqual(st.parse_amount_eur("12,50"), 12.5)
        self.assertEqual(st.parse_amount_eur("39.90"), 39.9)

    def test_detect_amount_locale_heuristic(self):
        self.assertEqual(st._detect_amount_locale("1.234,56"), "it_IT")
        self.assertEqual(st._detect_amount_locale("1,234.56"), "en_US")
        self.assertEqual(st._detect_amount_locale("12,50"), "it_IT")
        self.assertEqual(st._detect_amount_locale("1,234"), "en_US")
        self.assertEqual(st._detect_amount_locale("1.234.567"), "it_IT")
        self.assertEqual(st._detect_amount_locale("39.90"), "en_US")

    def test_parse_amount_eur_falls_back_when_babel_is_disabled(self):
        originals = (st.BABEL_AVAILABLE, st.parse_decimal)
        try:
            st.BABEL_AVAILABLE = False
            st.parse_decimal = None
            self.assertEqual(st.parse_amount_eur("1.234,56 €"), 1234.56)
            self.assertEqual(st.parse_amount_eur("1,234.56"), 1234.56)
            self.assertEqual(st.parse_amount_eur("1,234"), 1234.0)
            self.assertEqual(st.parse_amount_eur("€ 12,50"), 12.5)
            self.assertEqual(st.parse_amount_eur("-1.234,56 €"), -1234.56)
            self.assertEqual(st.parse_amount_eur("nessun importo"), 0.0)
        finally:
            st.BABEL_AVAILABLE, st.parse_decimal = originals

    def test_parse_amount_eur_falls_back_when_babel_raises(self):
        original = st.parse_decimal
        try:
            def _broken_parse(value, locale=None):
                raise ValueError("babel failure")

            st.parse_decimal = _broken_parse
            self.assertEqual(st.parse_amount_eur("1.234,56 €"), 1234.56)
            self.assertEqual(st.parse_amount_eur("1,234.56"), 1234.56)
        finally:
            st.parse_decimal = original

    def test_advance_expired_renewals_skips_non_dict_entries(self):
        subs = [
            "string_invece_di_dict",
            42,
            None,
            {
                "id": "s_ok",
                "status": "active",
                "frequency": "monthly",
                "next_renewal_date": "2020-01-01",
            },
        ]
        changed = st.advance_expired_renewals(subs, today=datetime.date(2026, 6, 1))
        self.assertTrue(changed)
        self.assertEqual(subs[0], "string_invece_di_dict")
        self.assertEqual(subs[1], 42)
        self.assertIsNone(subs[2])
        self.assertEqual(subs[3]["next_renewal_date"], "2026-06-01")

    def test_check_upcoming_renewals_skips_non_dict_entries(self):
        sent = []
        subs = [
            "decoy",
            {
                "id": "s_ok",
                "status": "active",
                "service": "S",
                "account": "a@b.it",
                "amount_eur": 9.99,
                "frequency": "monthly",
                "next_renewal_date": "2026-12-18",
                "last_alerted_for": "",
            },
        ]
        changed = st.check_upcoming_renewals(
            subs,
            lambda txt, reply_markup=None: sent.append(txt),
            days_ahead=5,
            today=datetime.date(2026, 12, 15),
        )
        self.assertTrue(changed)
        self.assertEqual(len(sent), 1)
        self.assertEqual(subs[0], "decoy")

if __name__ == "__main__":
    unittest.main()
