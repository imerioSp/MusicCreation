import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from scripts.merge_state_json import (
    merge_opencode_proposals,
    merge_opencode_state,
    merge_seen_comments,
    merge_usage_log,
    resolve_git_conflict_for_state_file,
)


class TestGitSafePushStateMerge(unittest.TestCase):
    def test_merge_opencode_state_3way_preserves_both_deltas_and_latest_timestamps(self):
        base = {
            "initialized": True,
            "total_reviews": 5,
            "last_review_at": "2026-11-27T10:00:00+00:00",
            "model_stats": {
                "opencode/deepseek-v4.1-flash-free": {
                    "runs": 2,
                    "successes": 2,
                    "failures": 0,
                    "tests_passed": 2,
                    "avg_duration_s": 40.0,
                    "last_used_at": "2026-11-27T10:00:00+00:00",
                    "last_error_at": "",
                }
            },
        }
        remote = {
            "initialized": True,
            "total_reviews": 6,
            "last_review_at": "2026-11-27T12:00:00+00:00",
            "model_used": "opencode/glm-5.3-flash-free",
            "model_stats": {
                "opencode/deepseek-v4.1-flash-free": {
                    "runs": 3,
                    "successes": 3,
                    "failures": 0,
                    "tests_passed": 3,
                    "avg_duration_s": 50.0,
                    "last_used_at": "2026-11-27T12:00:00+00:00",
                    "last_error_at": "",
                }
            },
        }
        local = {
            "initialized": True,
            "total_reviews": 5,
            "last_review_at": "2026-11-27T10:00:00+00:00",
            "last_conflict_check_at": "2026-11-27T12:05:00+00:00",
            "model_stats": {
                "opencode/deepseek-v4.1-flash-free": {
                    "runs": 3,
                    "successes": 2,
                    "failures": 1,
                    "tests_passed": 2,
                    "avg_duration_s": 30.0,
                    "last_used_at": "2026-11-27T12:05:00+00:00",
                    "last_error_at": "2026-11-27T12:05:00+00:00",
                    "last_error": "timeout",
                }
            },
        }

        merged = merge_opencode_state(base, remote, local)
        self.assertEqual(merged["total_reviews"], 6)
        self.assertEqual(merged["last_review_at"], "2026-11-27T12:00:00+00:00")
        self.assertEqual(merged["last_conflict_check_at"], "2026-11-27T12:05:00+00:00")
        self.assertEqual(merged["model_used"], "opencode/glm-5.3-flash-free")
        ds = merged["model_stats"]["opencode/deepseek-v4.1-flash-free"]
        self.assertEqual(ds["runs"], 4)
        self.assertEqual(ds["successes"], 3)
        self.assertEqual(ds["failures"], 1)
        self.assertEqual(ds["tests_passed"], 3)
        self.assertEqual(ds["last_used_at"], "2026-11-27T12:05:00+00:00")
        self.assertEqual(ds["last_error"], "timeout")

    def test_merge_opencode_proposals_prefers_applied_over_pending(self):
        rem = [{"id": "oc_1", "status": "pending", "title": "A"}, {"id": "oc_2", "status": "pending", "title": "B"}]
        loc = [{"id": "oc_1", "status": "applied", "applied_at": "2026-11-27T12:00:00Z", "title": "A"}]
        out = merge_opencode_proposals(rem, loc)
        by_id = {x["id"]: x for x in out}
        self.assertEqual(by_id["oc_1"]["status"], "applied")
        self.assertEqual(by_id["oc_2"]["status"], "pending")

    def test_merge_opencode_state_without_base_uses_max_not_sum(self):
        remote = {
            "initialized": True,
            "total_reviews": 3,
            "model_stats": {
                "m": {
                    "runs": 3,
                    "successes": 3,
                    "failures": 0,
                    "tests_passed": 3,
                    "avg_duration_s": 10.0,
                    "last_used_at": "2026-11-27T10:00:00+00:00",
                }
            },
        }
        local = {
            "initialized": False,
            "total_reviews": 2,
            "model_stats": {
                "m": {
                    "runs": 2,
                    "successes": 1,
                    "failures": 1,
                    "tests_passed": 1,
                    "avg_duration_s": 20.0,
                    "last_used_at": "2026-11-27T11:00:00+00:00",
                }
            },
        }
        merged = merge_opencode_state(None, remote, local)
        self.assertEqual(merged["total_reviews"], 3)
        self.assertTrue(merged["initialized"])
        self.assertEqual(merged["model_stats"]["m"]["runs"], 3)
        self.assertEqual(merged["model_stats"]["m"]["successes"], 3)
        self.assertEqual(merged["model_stats"]["m"]["failures"], 1)

    def test_merge_seen_comments_deduplicates_and_keeps_latest_keys(self):
        merged = merge_seen_comments({"ids": ["1", "2"], "updated_at": "old"}, {"ids": [2, "3"], "updated_at": "new"})
        self.assertEqual(merged["ids"], ["1", "2", "3"])
        self.assertEqual(merged["updated_at"], "new")

    def test_merge_usage_log_dedupes_and_sorts(self):
        remote = [{"timestamp": "2026-11-27T10:00:00Z", "script": "a", "cost": 1}]
        local = [
            {"timestamp": "2026-11-27T09:00:00Z", "script": "b", "cost": 2},
            {"timestamp": "2026-11-27T10:00:00Z", "script": "a", "cost": 1},
        ]
        out = merge_usage_log(remote, local)
        self.assertEqual([row["script"] for row in out], ["b", "a"])

    def test_resolve_git_conflict_rejects_unsupported_file(self):
        self.assertFalse(resolve_git_conflict_for_state_file("unrelated_config.json"))

    def test_git_safe_push_auto_resolves_opencode_state_rebase_conflict(self):
        repo_root = Path(__file__).resolve().parents[1]
        safe_push_script = repo_root / "scripts" / "git_safe_push.sh"
        merge_py_script = repo_root / "scripts" / "merge_state_json.py"

        def _git(cwd: Path, *args: str):
            proc = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, f"git {' '.join(args)} failed: {proc.stderr or proc.stdout}")
            return proc.stdout

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            bare = t / "origin.git"
            w1 = t / "w1"
            w2 = t / "w2"
            bare.mkdir()
            _git(bare, "init", "--bare", "-b", "main")

            # Clone w1 e crea commit iniziale con opencode_review_state.json + scripts
            _git(t, "clone", str(bare), str(w1))
            _git(w1, "config", "user.name", "Tester")
            _git(w1, "config", "user.email", "tester@example.com")
            (w1 / "scripts").mkdir()
            (w1 / "scripts" / "git_safe_push.sh").write_text(safe_push_script.read_text(encoding="utf-8"), encoding="utf-8")
            (w1 / "scripts" / "merge_state_json.py").write_text(merge_py_script.read_text(encoding="utf-8"), encoding="utf-8")
            initial_state = {
                "initialized": True,
                "total_reviews": 1,
                "last_review_at": "2026-11-27T08:00:00+00:00",
                "model_stats": {"opencode/glm-5.3-flash-free": {"runs": 1, "successes": 1, "failures": 0, "tests_passed": 1, "avg_duration_s": 20.0, "last_used_at": "2026-11-27T08:00:00+00:00", "last_error_at": ""}},
            }
            (w1 / "opencode_review_state.json").write_text(json.dumps(initial_state, indent=2) + "\n", encoding="utf-8")
            _git(w1, "add", "-A")
            _git(w1, "commit", "-m", "init")
            _git(w1, "push", "-u", "origin", "main")

            # Clone w2 allo stesso commit iniziale
            _git(t, "clone", str(bare), str(w2))
            _git(w2, "config", "user.name", "Tester")
            _git(w2, "config", "user.email", "tester@example.com")

            # w1 aggiorna opencode_review_state.json e pusha su origin/main (simulando workflow concorrente)
            rem_state = json.loads(json.dumps(initial_state))
            rem_state["total_reviews"] = 2
            rem_state["last_review_at"] = "2026-11-27T09:00:00+00:00"
            rem_state["model_stats"]["opencode/glm-5.3-flash-free"]["runs"] = 2
            rem_state["model_stats"]["opencode/glm-5.3-flash-free"]["successes"] = 2
            (w1 / "opencode_review_state.json").write_text(json.dumps(rem_state, indent=2) + "\n", encoding="utf-8")
            _git(w1, "add", "opencode_review_state.json")
            _git(w1, "commit", "-m", "remote update")
            _git(w1, "push", "origin", "main")

            # w2 aggiorna lo stesso file localmente (creando conflitto sicuro) e chiama git_safe_push.sh
            loc_state = json.loads(json.dumps(initial_state))
            loc_state["last_conflict_check_at"] = "2026-11-27T09:05:00+00:00"
            loc_state["model_stats"]["opencode/glm-5.3-flash-free"]["runs"] = 2
            loc_state["model_stats"]["opencode/glm-5.3-flash-free"]["failures"] = 1
            loc_state["model_stats"]["opencode/glm-5.3-flash-free"]["last_error_at"] = "2026-11-27T09:05:00+00:00"
            (w2 / "opencode_review_state.json").write_text(json.dumps(loc_state, indent=2) + "\n", encoding="utf-8")
            _git(w2, "add", "opencode_review_state.json")

            proc = subprocess.run(
                ["bash", "scripts/git_safe_push.sh", "Update OpenCode model stats after PR conflict check [skip ci]"],
                cwd=w2,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, f"git_safe_push.sh failed:\n{proc.stdout}\n{proc.stderr}")

            # Verifica che il risultato finale pushato contenga ENTRAMBI gli aggiornamenti senza marker
            final_data = json.loads((w2 / "opencode_review_state.json").read_text(encoding="utf-8"))
            self.assertEqual(final_data["total_reviews"], 2)
            self.assertEqual(final_data["last_conflict_check_at"], "2026-11-27T09:05:00+00:00")
            self.assertEqual(final_data["model_stats"]["opencode/glm-5.3-flash-free"]["runs"], 3)
            self.assertEqual(final_data["model_stats"]["opencode/glm-5.3-flash-free"]["successes"], 2)
            self.assertEqual(final_data["model_stats"]["opencode/glm-5.3-flash-free"]["failures"], 1)


if __name__ == "__main__":
    unittest.main()
