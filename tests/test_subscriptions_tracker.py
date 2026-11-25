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



    def test_respects_explicit_non_recurring_and_skips_bank_statements(self):
        subs = []
        billing = [
            {"account": "a@b.it", "service": "American Express Estratto Conto", "amount_eur": 0.0, "frequency": "monthly", "is_recurring": False},
            {"account": "a@b.it", "service": "ING Domiciliazione Bancaria", "amount_eur": 200.0, "frequency": "monthly", "is_recurring": True},
        ]
        changed = st.upsert_subscriptions(subs, billing, today=datetime.date(2026, 11, 25))
        self.assertFalse(changed)
        self.assertEqual(subs, [])

if __name__ == "__main__":
    unittest.main()
