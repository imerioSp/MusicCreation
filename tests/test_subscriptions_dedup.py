import datetime
import unittest

import subscriptions_tracker as st


class TestSubscriptionsDedup(unittest.TestCase):
    def test_deduplicate_merges_fuzzy_same_policy_entries(self):
        subs = [
            {
                "id": "s1",
                "key": "account1_example_com_assicurazione_tesla_f",
                "status": "active",
                "account": "account1@example.com",
                "service": "Assicurazione Tesla (Facile.it)",
                "amount_eur": 303.48,
                "frequency": "yearly",
                "next_renewal_date": "2026-11-28",
                "last_alerted_for": "2026-11-28",
            },
            {
                "id": "s2",
                "key": "account1_example_com_facile_it_assicurazio",
                "status": "active",
                "account": "account1@example.com",
                "service": "Facile.it (Assicurazione Tesla)",
                "amount_eur": 303.48,
                "frequency": "yearly",
                "next_renewal_date": "2026-11-28",
                "last_alerted_for": "",
            },
            {
                "id": "s3",
                "key": "account1_example_com_octopus_energy",
                "status": "active",
                "account": "account1@example.com",
                "service": "Octopus Energy",
                "amount_eur": 23.51,
                "frequency": "monthly",
                "next_renewal_date": "2026-12-16",
                "last_alerted_for": "",
            },
        ]
        changed = st.deduplicate_subscriptions(subs)
        self.assertTrue(changed)
        active = [s for s in subs if s["status"] == "active"]
        self.assertEqual(len(active), 2)
        self.assertEqual(subs[1]["status"], "archived_duplicate")

    def test_upsert_does_not_create_duplicate_on_wording_variation(self):
        subs = [{
            "id": "s1",
            "key": "account1_example_com_assicurazione_tesla_f",
            "status": "active",
            "account": "account1@example.com",
            "service": "Assicurazione Tesla (Facile.it)",
            "amount_eur": 303.48,
            "frequency": "yearly",
            "next_renewal_date": "2026-11-28",
        }]
        st.upsert_subscriptions(
            subs,
            [{
                "account": "account1@example.com",
                "service": "Facile.it (Assicurazione Auto Tesla)",
                "amount_eur": 303.48,
                "frequency": "yearly",
                "next_renewal_date": "2026-11-28",
                "is_recurring": True,
            }],
            today=datetime.date(2026, 11, 27),
        )
        self.assertEqual(len(subs), 1)


if __name__ == "__main__":
    unittest.main()
