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

import gmail_accounts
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
        self._write("curators_history.json", '[{"to_email": "a@example.com"}]')
        blob = self.root / "state.enc"

        packed = state_cache.pack(
            [self.root / "subscriptions.json", self.root / "curators_history.json"], blob
        )
        self.assertEqual(packed, ["curators_history.json", "subscriptions.json"])

        dest = self.root / "restored"
        written = state_cache.unpack(blob, dest)
        self.assertEqual(written, ["curators_history.json", "subscriptions.json"])
        self.assertEqual((dest / "subscriptions.json").read_text(encoding="utf-8"), '{"items": [1]}')

    def test_pack_merges_with_existing_blob(self):
        self._write("subscriptions.json", '{"items": [1]}')
        self._write("pending_emails.json", "[]")
        blob = self.root / "state.enc"

        state_cache.pack([self.root / "subscriptions.json"], blob)
        state_cache.pack([self.root / "pending_emails.json"], blob)

        dest = self.root / "restored"
        self.assertEqual(state_cache.unpack(blob, dest), ["pending_emails.json", "subscriptions.json"])

    def test_ciphertext_does_not_contain_personal_data(self):
        self._write("curators_history.json", '[{"to_email": "real.person@example.org"}]')
        blob = self.root / "state.enc"
        state_cache.pack([self.root / "curators_history.json"], blob)

        raw = blob.read_bytes()
        self.assertNotIn(b"real.person@example.org", raw)
        self.assertNotIn(b"to_email", raw)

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


class GmailTokenAliasTest(unittest.TestCase):
    def _env(self, accounts, tokens):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GMAIL_REFRESH")}
        env["GMAIL_ACCOUNTS"] = json.dumps(accounts)
        env["GMAIL_TOKEN_ENV_ALIASES"] = json.dumps(
            {f"GMAIL_REFRESH_LEGACY{i}": f"GMAIL_REFRESH_ACCOUNT{i}" for i in range(1, 5)}
        )
        env.update(tokens)
        return env

    def test_legacy_token_env_reads_canonical_variable(self):
        accounts = [{"alias": "account3", "email": "a3@example.org", "token_env": "GMAIL_REFRESH_LEGACY3"}]
        with patch.dict(os.environ, self._env(accounts, {"GMAIL_REFRESH_ACCOUNT3": "tok3"}), clear=True):
            self.assertEqual(gmail_accounts.token_for("account3"), "tok3")

    def test_canonical_token_env_reads_legacy_variable(self):
        accounts = [{"alias": "account4", "email": "a4@example.org", "token_env": "GMAIL_REFRESH_ACCOUNT4"}]
        with patch.dict(os.environ, self._env(accounts, {"GMAIL_REFRESH_LEGACY4": "tok4"}), clear=True):
            self.assertEqual(gmail_accounts.token_for("ip"), "tok4")


class MigrationTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.key = Fernet.generate_key().decode()

    def test_copies_without_deleting_and_can_encrypt(self):
        source = self.root / "repo"
        source.mkdir()
        personal = source / "curators_history.json"
        personal.write_text('[{"to_email": "third.party@example.org"}]', encoding="utf-8")

        dest = self.root / "private"
        blob = self.root / "state.enc"
        with patch.dict(os.environ, {state_cache.KEY_ENV: self.key}):
            migrated = migrate_personal_state.migrate(source, dest, blob)

        self.assertEqual(migrated, ["curators_history.json"])
        self.assertTrue(personal.exists(), "l'originale non deve essere cancellato")
        self.assertIn("third.party@example.org", (dest / "curators_history.json").read_text(encoding="utf-8"))
        self.assertNotIn(b"third.party@example.org", blob.read_bytes())
        self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((dest / "curators_history.json").stat().st_mode), 0o600)

        # Una seconda migrazione non sovrascrive la copia privata più aggiornata.
        personal.write_text("[]", encoding="utf-8")
        migrate_personal_state.migrate(source, dest)
        self.assertIn("third.party", (dest / "curators_history.json").read_text(encoding="utf-8"))


class RepositoryHygieneTest(unittest.TestCase):
    def setUp(self):
        self.repo = Path(__file__).resolve().parents[1]

    def _workflow(self, name):
        return yaml.safe_load((self.repo / ".github/workflows" / name).read_text(encoding="utf-8"))

    def test_personal_state_is_gitignored(self):
        ignored = (self.repo / ".gitignore").read_text(encoding="utf-8").splitlines()
        for name in ("curators_history.json", "subscriptions.json", "distrokid_processed.json",
                     "gmail_digest_checkpoint.json", "pending_emails.json", "pending_unsubscribes.json",
                     "gmail-digest-state.enc"):
            self.assertIn(name, ignored)

    def test_digest_workflow_caches_only_encrypted_blob(self):
        workflow = (self.repo / ".github/workflows/gmail_digest_cron.yml").read_text(encoding="utf-8")
        self.assertIn("path: gmail-digest-state.enc", workflow)
        self.assertIn("gmail-digest-state-v2-", workflow)
        # Nessun file personale elencato come path della cache.
        cache_block = workflow.split("uses: actions/cache@", 1)[1].split("- uses:", 1)[0]
        for name in ("subscriptions.json", "distrokid_processed.json", "curators_history.json",
                     "pending_emails.json", "pending_unsubscribes.json"):
            self.assertNotIn(name, cache_block)

    def test_workflow_pack_list_is_accepted_by_state_paths(self):
        """Riproduce il P1: ogni file passato a pack deve essere uno stato noto."""
        steps = self._workflow("gmail_digest_cron.yml")["jobs"]["digest"]["steps"]
        run = next(s["run"] for s in steps if s.get("name") == "Encrypt digest state for cache")
        names = re.findall(r"([A-Za-z0-9_]+\.json)", run)

        self.assertIn("gmail_digest_checkpoint.json", names)
        for name in names:
            with self.subTest(file=name):
                self.assertTrue(state_paths.is_state_file(name))

        # Esegue davvero il pack con l'esatta lista del workflow.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in names:
                (root / name).write_text("[]", encoding="utf-8")
            with patch.dict(os.environ, {state_cache.KEY_ENV: Fernet.generate_key().decode()}):
                packed = state_cache.pack([root / name for name in names], root / "state.enc")
        self.assertEqual(sorted(names), packed)

    def test_digest_commit_step_has_no_personal_files(self):
        steps = self._workflow("gmail_digest_cron.yml")["jobs"]["digest"]["steps"]
        run = next(s["run"] for s in steps if s.get("name") == "Commit updated state files")
        for name in ("curators_history.json", "pending_emails.json", "pending_unsubscribes.json",
                     "gmail_digest_checkpoint.json"):
            self.assertNotIn(name, run)

    def test_continuation_runs_even_after_pack_failure(self):
        steps = self._workflow("gmail_digest_cron.yml")["jobs"]["digest"]["steps"]
        pack = next(s for s in steps if s.get("name") == "Encrypt digest state for cache")
        cont = next(s for s in steps if s.get("name") == "Continue digest on fresh runner if paused")
        self.assertTrue(pack.get("continue-on-error"))
        self.assertIn("always()", str(cont.get("if")))

    def test_workflows_no_longer_export_personal_env_names(self):
        for wf in (self.repo / ".github/workflows").glob("*.yml"):
            text = wf.read_text(encoding="utf-8")
            for legacy in ("GMAIL_REFRESH_LEGACY1:", "GMAIL_REFRESH_LEGACY2:",
                           "GMAIL_REFRESH_LEGACY3:", "GMAIL_REFRESH_LEGACY4:"):
                with self.subTest(workflow=wf.name, legacy=legacy):
                    self.assertNotIn(f"\n          {legacy}", text)

    def test_all_gmail_workflows_share_the_cache_group(self):
        for name in ("gmail_digest_cron.yml", "send_curator_email.yml",
                     "unsubscribe_service.yml", "optimize_gmail_prompts.yml"):
            with self.subTest(workflow=name):
                self.assertEqual(self._workflow(name)["concurrency"]["group"], "gmail-personal-state")

    def test_shared_cache_workflows_only_touch_state_on_main(self):
        for name in ("send_curator_email.yml", "unsubscribe_service.yml", "optimize_gmail_prompts.yml"):
            steps = self._workflow(name)["jobs"]
            job = next(iter(steps.values()))
            by_name = {s.get("name"): s for s in job["steps"]}
            with self.subTest(workflow=name):
                for step_name in ("Restore encrypted Gmail state", "Decrypt Gmail state",
                                  "Encrypt Gmail state for cache"):
                    self.assertIn("refs/heads/main", str(by_name[step_name].get("if")))

    def test_send_marker_pack_is_fatal_but_optimizer_pack_is_not(self):
        for name in ("send_curator_email.yml", "unsubscribe_service.yml"):
            steps = next(iter(self._workflow(name)["jobs"].values()))["steps"]
            pack = next(s for s in steps if s.get("name") == "Encrypt Gmail state for cache")
            with self.subTest(workflow=name):
                self.assertFalse(pack.get("continue-on-error"))
        steps = next(iter(self._workflow("optimize_gmail_prompts.yml")["jobs"].values()))["steps"]
        pack = next(s for s in steps if s.get("name") == "Encrypt Gmail state for cache")
        self.assertTrue(pack.get("continue-on-error"))

    def test_digest_seed_is_validated_before_cache_write(self):
        steps = next(iter(self._workflow("gmail_digest_cron.yml")["jobs"].values()))["steps"]
        run = next(s["run"] for s in steps if s.get("name") == "Decrypt digest state")
        self.assertIn("gmail-digest-state.seed", run)
        self.assertIn("state_cache.py validate", run)
        self.assertLess(run.index("state_cache.py validate"), run.index("mv gmail-digest-state.seed"))
        self.assertIn("rm -f gmail-digest-state.seed", run)

    def test_env_example_matches_repo_secret_reality(self):
        text = (self.repo / ".env.example").read_text(encoding="utf-8")
        block = text[text.index("# STATE_ENCRYPTION_KEY"):text.index("STATE_ENCRYPTION_KEY=")]
        self.assertIn("secret di repository", block)
        self.assertIn("Per isolarla", block)
        self.assertIn("environment:", block)


if __name__ == "__main__":
    unittest.main()
