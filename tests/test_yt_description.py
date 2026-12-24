import time
import unittest

from yt_description import (
    AI_DISCLOSURE_NOTE,
    has_ai_disclosure,
    sanitize_youtube_description,
)


class TestStripNewUrls(unittest.TestCase):
    def test_keeps_original_links_and_drops_invented_ones(self):
        from yt_audit.description import strip_new_urls

        orig = "Ascolta: https://open.spotify.com/track/abc123"
        text = (
            "Ascolta: https://open.spotify.com/track/abc123\n"
            "Scarica: https://evil.example/payload"
        )
        out = strip_new_urls(text, orig)
        self.assertIn("https://open.spotify.com/track/abc123", out)
        self.assertNotIn("evil.example", out)

    def test_drops_all_links_when_original_has_none(self):
        from yt_audit.description import strip_new_urls

        out = strip_new_urls("Testo https://evil.example/x fine", "")
        self.assertEqual(out, "Testo  fine")

    def test_ignores_trailing_punctuation_when_comparing(self):
        from yt_audit.description import strip_new_urls

        url = "https://a.com/1"
        out = strip_new_urls(f"Ascolta {url}.", f"Orig {url}")
        self.assertEqual(out, f"Ascolta {url}.")

    def test_detects_uppercase_scheme(self):
        from yt_audit.description import strip_new_urls

        out = strip_new_urls("Vedi HTTPS://evil.example/x fine", "")
        self.assertNotIn("evil.example", out)

    def test_detects_bare_www_domain(self):
        from yt_audit.description import strip_new_urls

        out = strip_new_urls("Vedi www.evil.example/x fine", "")
        self.assertNotIn("evil.example", out)

    def test_detects_bare_domain_without_www(self):
        from yt_audit.description import strip_new_urls

        out = strip_new_urls("Vedi evil.example/x fine", "")
        self.assertNotIn("evil.example", out)

    def test_keeps_bare_domain_present_in_original(self):
        from yt_audit.description import strip_new_urls

        orig = "Ascolta open.spotify.com/track/a"
        out = strip_new_urls("Ascolta open.spotify.com/track/a e evil.example/x", orig)
        self.assertIn("open.spotify.com/track/a", out)
        self.assertNotIn("evil.example", out)

    def test_keeps_honorific_and_filename(self):
        from yt_audit.description import strip_new_urls

        text = "Sig.Rossi suona bene, Cover file.jpg pronta"
        self.assertEqual(strip_new_urls(text, ""), text)

    def test_keeps_unknown_tld_without_path(self):
        from yt_audit.description import strip_new_urls

        text = "Il file report.notatld resta"
        self.assertEqual(strip_new_urls(text, ""), text)

    def test_hides_bare_ipv4(self):
        from yt_audit.description import strip_new_urls

        out = strip_new_urls("Server 192.168.1.10:8080/x e 10.0.0.1 fine", "")
        self.assertNotIn("192.168.1.10", out)
        self.assertNotIn("10.0.0.1", out)
        self.assertIn("Server", out)
        self.assertIn("fine", out)

    def test_pathological_input_stays_fast(self):
        from yt_audit.description import strip_new_urls

        # Input non fidato che prima della correzione impiegava secondi:
        # "a." ripetuto fa riprovare la regex da ogni posizione interna.
        cases = ("a." * 2500, "a." * 2500 + "/", "a." * 2000 + "com")
        for text in cases:
            with self.subTest(length=len(text), tail=text[-4:]):
                start = time.monotonic()
                strip_new_urls(text, "")
                elapsed = time.monotonic() - start
                # Oggi ~6 ms a 5000 caratteri; la versione quadratica dava 8,4 s.
                self.assertLess(elapsed, 0.5)

    def test_domain_after_punctuation_or_uppercase_is_still_removed(self):
        from yt_audit.description import strip_new_urls

        for prefix in ("", " ", "(", ",", ":", "vai su "):
            with self.subTest(prefix=prefix):
                out = strip_new_urls(f"{prefix}evil.example.com fine", "")
                self.assertNotIn("evil.example", out)
        out = strip_new_urls("Evil.Example.COM fine", "")
        self.assertNotIn("Evil.Example.COM", out)

    def test_accented_label_before_domain_is_removed(self):
        from yt_audit.description import strip_new_urls

        out = strip_new_urls("caffè.example.com", "")
        self.assertEqual(out, "")

    def test_port_alone_is_a_link_signal(self):
        from yt_audit.description import strip_new_urls

        out = strip_new_urls("server evil.top:8080 attivo", "")
        self.assertNotIn("evil.top", out)

    def test_documents_tld_allowlist_limits(self):
        from yt_audit.description import strip_new_urls

        # Limite noto: TLD reale fuori allowlist e senza path/porta resta.
        self.assertEqual(strip_new_urls("evil.tech", ""), "evil.tech")
        # Limite noto: i TLD corti nell'allowlist tagliano parole come "Music.Me".
        self.assertNotIn("Music.Me", strip_new_urls("Music.Me", ""))

    def test_keeps_original_uppercase_and_bare_links(self):
        from yt_audit.description import strip_new_urls

        orig = "HTTPS://good.example/a e www.good.example/b"
        out = strip_new_urls(
            "HTTPS://good.example/a e www.good.example/b e https://evil.example/x",
            orig,
        )
        self.assertIn("HTTPS://good.example/a", out)
        self.assertIn("www.good.example/b", out)
        self.assertNotIn("evil.example", out)


class TestSanitizeYoutubeDescription(unittest.TestCase):
    def test_removes_angle_brackets_and_strips(self):
        out = sanitize_youtube_description("  <b>Testo</b> >  ")
        self.assertEqual(out, "bTesto/b")

    def test_preserves_original_links_when_missing(self):
        orig = "Ascolta: https://open.spotify.com/track/abc123\nAltro"
        out = sanitize_youtube_description(
            "Nuova descrizione SEO", original_description=orig
        )
        self.assertIn("https://open.spotify.com/track/abc123", out)
        self.assertTrue(out.startswith("Nuova descrizione SEO"))

    def test_does_not_duplicate_links_already_present(self):
        url = "https://open.spotify.com/track/abc123"
        out = sanitize_youtube_description(
            f"Descrizione con {url}", original_description=f"Ascolta {url}"
        )
        self.assertEqual(out.count(url), 1)

    def test_preserves_link_that_is_prefix_of_another_url(self):
        short = "https://a.com/1"
        long = "https://a.com/12"
        out = sanitize_youtube_description(
            f"Ascolta {long}", original_description=f"{short} {long}"
        )
        self.assertIn(long, out)
        self.assertTrue(out.endswith(short))

    def test_does_not_duplicate_link_followed_by_punctuation(self):
        url = "https://a.com/1"
        out = sanitize_youtube_description(
            f"Ascolta {url}.", original_description=f"Orig {url}"
        )
        self.assertNotIn("Links:", out)
        self.assertEqual(out, f"Ascolta {url}.")

    def test_ai_disclosure_added_and_idempotent(self):
        once = sanitize_youtube_description("Brano.", ensure_ai_disclosure=True)
        self.assertIn(AI_DISCLOSURE_NOTE, once)
        twice = sanitize_youtube_description(
            f"{once}\n\nCTA", ensure_ai_disclosure=True
        )
        self.assertEqual(twice.lower().count("intelligenza artificiale"), 1)
        self.assertIn("CTA", twice)

    def test_ai_disclosure_skipped_when_already_present(self):
        desc = "Contenuto creato con IA."
        out = sanitize_youtube_description(desc, ensure_ai_disclosure=True)
        self.assertEqual(out, desc)
        self.assertTrue(has_ai_disclosure(desc))

    def test_respects_max_chars_while_keeping_disclosure(self):
        long_desc = "Dettagli brano. " * 1000
        out = sanitize_youtube_description(long_desc, ensure_ai_disclosure=True)
        self.assertLessEqual(len(out), 5000)
        self.assertTrue(out.endswith("(AI)."))
        self.assertIn("intelligenza artificiale", out.lower())

    def test_respects_max_chars_with_links_and_disclosure(self):
        orig = " ".join(f"https://example.com/track/{i}" for i in range(200))
        out = sanitize_youtube_description(
            "Descrizione " * 1000,
            original_description=orig,
            ensure_ai_disclosure=True,
        )
        self.assertLessEqual(len(out), 5000)
        self.assertIn(AI_DISCLOSURE_NOTE, out)

    def test_combines_links_and_disclosure_keeping_body(self):
        url = "https://open.spotify.com/track/abc123"
        out = sanitize_youtube_description(
            "Nuova descrizione SEO",
            original_description=f"Ascolta {url}",
            ensure_ai_disclosure=True,
        )
        self.assertTrue(out.startswith("Nuova descrizione SEO"))
        self.assertIn(url, out)
        self.assertIn(AI_DISCLOSURE_NOTE, out)
        self.assertLessEqual(len(out), 5000)

    def test_preserves_link_truncated_out_of_body(self):
        url = "https://open.spotify.com/track/abc123"
        long_desc = ("A" * 4980) + " " + url
        out = sanitize_youtube_description(
            long_desc, original_description=f"Ascolta {url}", max_chars=1000
        )
        self.assertIn(url, out)
        self.assertLessEqual(len(out), 1000)

    def test_preserve_links_false_ignores_original_links(self):
        url = "https://open.spotify.com/track/abc123"
        out = sanitize_youtube_description(
            "Nuova descrizione", original_description=f"Ascolta {url}",
            preserve_links=False,
        )
        self.assertNotIn(url, out)
        self.assertEqual(out, "Nuova descrizione")

    def test_links_are_deduplicated_in_original_order(self):
        orig = "https://a.com/1 https://a.com/2 https://a.com/1"
        out = sanitize_youtube_description("Nuovo", original_description=orig)
        self.assertEqual(out.count("https://a.com/1"), 1)
        self.assertLess(out.index("https://a.com/1"), out.index("https://a.com/2"))

    def test_custom_max_chars(self):
        out = sanitize_youtube_description("x" * 100, max_chars=10)
        self.assertEqual(len(out), 10)

    def test_zero_max_chars_is_clamped_to_one(self):
        out = sanitize_youtube_description("x" * 100, max_chars=0)
        self.assertEqual(len(out), 1)

    def test_invalid_max_chars_falls_back_to_default(self):
        out = sanitize_youtube_description("x" * 100, max_chars="")
        self.assertEqual(out, "x" * 100)

    def test_empty_description_with_disclosure_returns_note(self):
        out = sanitize_youtube_description("", ensure_ai_disclosure=True)
        self.assertEqual(out, AI_DISCLOSURE_NOTE)

    def test_disclosure_never_lost_when_links_block_overflows(self):
        orig = " ".join(f"https://example.com/track/{i}" for i in range(50))
        out = sanitize_youtube_description(
            "Brano creato con IA. " + ("testo " * 200),
            original_description=orig,
            ensure_ai_disclosure=True,
            max_chars=120,
        )
        self.assertLessEqual(len(out), 120)
        self.assertTrue(has_ai_disclosure(out))

    def test_has_ai_disclosure_handles_markers_and_empty_values(self):
        self.assertFalse(has_ai_disclosure(""))
        self.assertFalse(has_ai_disclosure(None))
        self.assertTrue(has_ai_disclosure("Contenuto creato con AI"))
        self.assertTrue(has_ai_disclosure("Contenuto AI-GENERATED"))


if __name__ == "__main__":
    unittest.main()
