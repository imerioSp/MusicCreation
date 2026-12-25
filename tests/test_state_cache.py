import json
import os
import re
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml
from cryptography.fernet import Fernet

from tests.support._test_env import install_test_env

install_test_env()

import state_cache
import state_paths
from scripts import migrate_personal_state


class StateCacheTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.key = Fernet.generate_key().decode()
        self._env = patch.dict(os.environ, {state_cache.KEY_ENV: self.key})
        self._env.start()
        self.addCleanup(self._env.stop)

    def _write(self, name, content):
        path = self.root / name
        path.write_text(content, encoding="utf-8")
        return path

    def _encrypt_document(self, document, name="state.enc"):
        blob = self.root / name
        blob.write_bytes(Fernet(self.key.encode()).encrypt(json.dumps(document).encode()))
        return blob

    def test_roundtrip_restores_files(self):
        self._write("subscriptions.json", '{"items": [1]}')
        self._write("distrokid_processed.json", '[{"title": "a"}]')
        blob = self.root / "state.enc"

        packed = state_cache.pack(
            [self.root / "subscriptions.json", self.root / "distrokid_processed.json"], blob
        )
        self.assertEqual(packed, ["distrokid_processed.json", "subscriptions.json"])

        dest = self.root / "restored"
        written = state_cache.unpack(blob, dest)
        self.assertEqual(written, ["distrokid_processed.json", "subscriptions.json"])
        self.assertEqual((dest / "subscriptions.json").read_text(encoding="utf-8"), '{"items": [1]}')

    def test_pack_merges_with_existing_blob(self):
        self._write("subscriptions.json", '{"items": [1]}')
        self._write("distrokid_processed.json", "[]")
        blob = self.root / "state.enc"

        state_cache.pack([self.root / "subscriptions.json"], blob)
        state_cache.pack([self.root / "distrokid_processed.json"], blob)

        dest = self.root / "restored"
        self.assertEqual(state_cache.unpack(blob, dest), ["distrokid_processed.json", "subscriptions.json"])

    def test_ciphertext_does_not_contain_personal_data(self):
        self._write("distrokid_processed.json", '[{"note": "real.person@example.org"}]')
        blob = self.root / "state.enc"
        state_cache.pack([self.root / "distrokid_processed.json"], blob)

        raw = blob.read_bytes()
        self.assertNotIn(b"real.person@example.org", raw)
        self.assertNotIn(b"note", raw)

    def test_missing_key_fails_closed(self):
        self._write("subscriptions.json", "{}")
        blob = self.root / "state.enc"
        with patch.dict(os.environ, {state_cache.KEY_ENV: ""}):
            with self.assertRaises(state_cache.StateCryptoError):
                state_cache.pack([self.root / "subscriptions.json"], blob)
        self.assertFalse(blob.exists())

        state_cache.pack([self.root / "subscriptions.json"], blob)
        with patch.dict(os.environ, {state_cache.KEY_ENV: ""}):
            with self.assertRaises(state_cache.StateCryptoError):
                state_cache.unpack(blob, self.root / "restored")

    def test_wrong_key_or_tampered_blob_is_rejected(self):
        self._write("subscriptions.json", "{}")
        blob = self.root / "state.enc"
        state_cache.pack([self.root / "subscriptions.json"], blob)

        with patch.dict(os.environ, {state_cache.KEY_ENV: Fernet.generate_key().decode()}):
            with self.assertRaises(state_cache.StateCryptoError):
                state_cache.unpack(blob, self.root / "restored")

        token = bytearray(blob.read_bytes())
        token[-5] = (token[-5] + 1) % 256
        blob.write_bytes(bytes(token))
        with self.assertRaises(state_cache.StateCryptoError):
            state_cache.unpack(blob, self.root / "restored")

    def test_missing_blob_is_a_noop(self):
        self.assertEqual(state_cache.unpack(self.root / "absent.enc", self.root / "restored"), [])
        self.assertFalse((self.root / "restored").exists())

    def test_pack_skips_missing_files_and_never_writes_empty_blob(self):
        blob = self.root / "state.enc"
        self.assertEqual(state_cache.pack([self.root / "subscriptions.json"], blob), [])
        self.assertFalse(blob.exists())

    def test_pack_rejects_unknown_state_file(self):
        rogue = self._write("not_state.json", "{}")
        with self.assertRaises(state_cache.StateCryptoError):
            state_cache.pack([rogue], self.root / "state.enc")

    def test_unpack_rejects_unsafe_or_unknown_names(self):
        for name in ("../evil.json", "evil.json", "/tmp/evil.json"):
            blob = self._encrypt_document(
                {"version": state_cache.BLOB_VERSION, "files": {name: "{}"}},
                name=f"bad-{abs(hash(name))}.enc",
            )
            with self.subTest(name=name):
                with self.assertRaises(state_cache.StateCryptoError):
                    state_cache.unpack(blob, self.root / "restored")

    def test_unpack_validates_all_names_before_writing(self):
        blob = self._encrypt_document(
            {
                "version": state_cache.BLOB_VERSION,
                "files": {"subscriptions.json": "{}", "evil.json": "{}"},
            }
        )
        dest = self.root / "restored"
        with self.assertRaises(state_cache.StateCryptoError):
            state_cache.unpack(blob, dest)
        self.assertFalse((dest / "subscriptions.json").exists(), "nessun ripristino parziale")

    def test_unpack_rejects_old_version(self):
        blob = self._encrypt_document({"version": state_cache.BLOB_VERSION - 1, "files": {}})
        with self.assertRaises(state_cache.StateCryptoError):
            state_cache.unpack(blob, self.root / "restored")

    def test_unpack_respects_state_dir(self):
        self._write("subscriptions.json", "{}")
        blob = self.root / "state.enc"
        state_cache.pack([self.root / "subscriptions.json"], blob)

        private = self.root / "private-state"
        with patch.dict(os.environ, {"STATE_DIR": str(private)}):
            self.assertEqual(state_cache.unpack(blob), ["subscriptions.json"])

        self.assertTrue((private / "subscriptions.json").exists())
        self.assertFalse((Path.cwd() / "subscriptions.json").exists())

    def test_restored_files_are_private(self):
        self._write("subscriptions.json", "{}")
        blob = self.root / "state.enc"
        state_cache.pack([self.root / "subscriptions.json"], blob)
        dest = self.root / "restored"
        state_cache.unpack(blob, dest)
        self.assertEqual(stat.S_IMODE((dest / "subscriptions.json").stat().st_mode), 0o600)

    def test_is_encryption_configured(self):
        self.assertTrue(state_cache.is_encryption_configured())
        with patch.dict(os.environ, {state_cache.KEY_ENV: "not-a-fernet-key"}):
            self.assertFalse(state_cache.is_encryption_configured())

    def test_validate_reads_blob_without_writing(self):
        self._write("subscriptions.json", "{}")
        blob = self.root / "state.enc"
        state_cache.pack([self.root / "subscriptions.json"], blob)
        dest = self.root / "restored"
        self.assertEqual(state_cache.validate(blob), ["subscriptions.json"])
        self.assertFalse(dest.exists())

        bad = self.root / "bad.enc"
        bad.write_bytes(b"not-a-token")
        with self.assertRaises(state_cache.StateCryptoError):
            state_cache.validate(bad)


class MigrationTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.key = Fernet.generate_key().decode()

    def test_copies_without_deleting_and_can_encrypt(self):
        source = self.root / "repo"
        source.mkdir()
        personal = source / "subscriptions.json"
        personal.write_text('[{"to_email": "third.party@example.org"}]', encoding="utf-8")

        dest = self.root / "private"
        blob = self.root / "state.enc"
        with patch.dict(os.environ, {state_cache.KEY_ENV: self.key}), \
                patch.object(migrate_personal_state, "TRACKED_PERSONAL_STATE", ("subscriptions.json",)):
            migrated = migrate_personal_state.migrate(source, dest, blob)

        self.assertEqual(migrated, ["subscriptions.json"])
        self.assertTrue(personal.exists(), "l'originale non deve essere cancellato")
        self.assertIn("third.party@example.org", (dest / "subscriptions.json").read_text(encoding="utf-8"))
        self.assertNotIn(b"third.party@example.org", blob.read_bytes())
        self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((dest / "subscriptions.json").stat().st_mode), 0o600)

        # Una seconda migrazione non sovrascrive la copia privata più aggiornata.
        personal.write_text("[]", encoding="utf-8")
        with patch.object(migrate_personal_state, "TRACKED_PERSONAL_STATE", ("subscriptions.json",)):
            migrate_personal_state.migrate(source, dest)
        self.assertIn("third.party", (dest / "subscriptions.json").read_text(encoding="utf-8"))


class RepositoryHygieneTest(unittest.TestCase):
    def setUp(self):
        self.repo = Path(__file__).resolve().parents[1]

    def _workflow(self, name):
        return yaml.safe_load((self.repo / ".github/workflows" / name).read_text(encoding="utf-8"))

    def test_personal_state_is_gitignored(self):
        ignored = (self.repo / ".gitignore").read_text(encoding="utf-8").splitlines()
        for name in ("subscriptions.json", "distrokid_processed.json"):
            self.assertIn(name, ignored)

    def test_env_example_matches_repo_secret_reality(self):
        text = (self.repo / ".env.example").read_text(encoding="utf-8")
        block = text[text.index("# STATE_ENCRYPTION_KEY"):text.index("STATE_ENCRYPTION_KEY=")]
        self.assertIn("secret di repository", block)
        self.assertIn("Per isolarla", block)
        self.assertIn("environment:", block)


if __name__ == "__main__":
    unittest.main()
