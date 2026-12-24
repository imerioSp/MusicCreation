import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from scripts.merge_state_json import (
    merge_drive_social_history,
    merge_drive_social_proposals,
)


class TestDriveSocialHistoryMerge(unittest.TestCase):
    def test_merges_concurrent_platforms_and_proposals_without_conflict(self):
        remote_h = {
            "suno_viral_agent_song_a": {
                "title": "Song A",
                "published": {"tiktok": {"at": "2026-11-29T18:00:00+00:00", "detail": "OK"}},
            }
        }
        local_h = {
            "suno_viral_agent_song_a": {
                "title": "Song A",
                "published": {"instagram": {"at": "2026-11-29T19:00:00+00:00", "detail": "OK"}},
            },
            "suno_viral_agent_song_b": {
                "title": "Song B",
                "published": {"youtube_short": {"at": "2026-11-29T19:05:00+00:00", "detail": "OK"}},
            },
        }
        merged_h = merge_drive_social_history(remote_h, local_h)
        self.assertIn("tiktok", merged_h["suno_viral_agent_song_a"]["published"])
        self.assertIn("instagram", merged_h["suno_viral_agent_song_a"]["published"])
        self.assertIn("suno_viral_agent_song_b", merged_h)

        remote_p = [{"id": "ds1", "dedup_key": "k1", "title": "Song A", "status": "pending"}]
        local_p = [{"id": "ds1", "dedup_key": "k1", "title": "Song A", "status": "applied"}]
        merged_p = merge_drive_social_proposals(remote_p, local_p)
        self.assertEqual(len(merged_p), 1)
        self.assertEqual(merged_p[0]["status"], "applied")

    def test_history_keeps_latest_publish_and_extra_fields(self):
        remote = {
            "song": {
                "title": "Old",
                "folder": "f1",
                "published": {"tiktok": {"at": "2026-11-29T18:00:00+00:00", "detail": "OLD"}},
            },
            "invalid": "not-a-dict",
        }
        local = {
            "song": {
                "title": "New",
                "published": {
                    "tiktok": {"at": "2026-11-29T20:00:00+00:00", "detail": "NEW"},
                    "instagram": {"at": "2026-11-29T19:00:00+00:00", "detail": "OK"},
                },
            }
        }
        merged = merge_drive_social_history(remote, local)
        self.assertEqual(merged["song"]["title"], "New")
        self.assertEqual(merged["song"]["folder"], "f1")
        self.assertEqual(merged["song"]["published"]["tiktok"]["detail"], "NEW")
        self.assertIn("instagram", merged["song"]["published"])
        self.assertNotIn("invalid", merged)

    def test_history_tolerates_malformed_published(self):
        merged = merge_drive_social_history(
            {"song": {"title": "A", "published": ["not", "a", "dict"]}},
            {"song": {"title": "A", "published": None}},
        )
        self.assertEqual(merged["song"]["published"], {})

    def test_proposals_prefers_most_advanced_status(self):
        remote = [
            {"id": "p1", "dedup_key": "k1", "status": "pending"},
            {"id": "p2", "dedup_key": "k2", "status": "skipped"},
            {"id": "p3", "dedup_key": "k3", "status": "applied"},
        ]
        local = [
            {"id": "p1", "dedup_key": "k1", "status": "applied"},
            {"id": "p2", "dedup_key": "k2", "status": "pending"},
            {"id": "p3", "dedup_key": "k3", "status": "pending"},
        ]
        merged = {item["dedup_key"]: item["status"] for item in merge_drive_social_proposals(remote, local)}
        self.assertEqual(merged, {"k1": "applied", "k2": "skipped", "k3": "applied"})


class TestGitSafePushDriveSocialRebase(unittest.TestCase):
    def test_git_safe_push_resolves_drive_social_history_rebase_conflict(self):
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

            _git(t, "clone", str(bare), str(w1))
            _git(w1, "config", "user.name", "Tester")
            _git(w1, "config", "user.email", "tester@example.com")
            (w1 / "scripts").mkdir()
            (w1 / "scripts" / "git_safe_push.sh").write_text(safe_push_script.read_text(encoding="utf-8"), encoding="utf-8")
            (w1 / "scripts" / "merge_state_json.py").write_text(merge_py_script.read_text(encoding="utf-8"), encoding="utf-8")
            initial = {
                "song_a": {
                    "title": "Song A",
                    "published": {"tiktok": {"at": "2026-11-29T18:00:00+00:00", "detail": "OK"}},
                }
            }
            (w1 / "drive_social_history.json").write_text(json.dumps(initial, indent=2) + "\n", encoding="utf-8")
            _git(w1, "add", "-A")
            _git(w1, "commit", "-m", "init")
            _git(w1, "push", "-u", "origin", "main")

            _git(t, "clone", str(bare), str(w2))
            _git(w2, "config", "user.name", "Tester")
            _git(w2, "config", "user.email", "tester@example.com")

            rem = json.loads(json.dumps(initial))
            rem["song_a"]["published"]["instagram"] = {"at": "2026-11-29T19:00:00+00:00", "detail": "OK"}
            (w1 / "drive_social_history.json").write_text(json.dumps(rem, indent=2) + "\n", encoding="utf-8")
            _git(w1, "add", "drive_social_history.json")
            _git(w1, "commit", "-m", "remote update")
            _git(w1, "push", "origin", "main")

            loc = json.loads(json.dumps(initial))
            loc["song_a"]["published"]["youtube_short"] = {"at": "2026-11-29T19:05:00+00:00", "detail": "OK"}
            loc["song_b"] = {"title": "Song B", "published": {"tiktok": {"at": "2026-11-29T19:10:00+00:00", "detail": "OK"}}}
            (w2 / "drive_social_history.json").write_text(json.dumps(loc, indent=2) + "\n", encoding="utf-8")
            _git(w2, "add", "drive_social_history.json")

            proc = subprocess.run(
                ["bash", "scripts/git_safe_push.sh", "chore(social): persist drive_social_history.json [skip ci]"],
                cwd=w2,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, f"git_safe_push.sh failed:\n{proc.stdout}\n{proc.stderr}")

            final_data = json.loads((w2 / "drive_social_history.json").read_text(encoding="utf-8"))
            published = final_data["song_a"]["published"]
            self.assertIn("tiktok", published)
            self.assertIn("instagram", published)
            self.assertIn("youtube_short", published)
            self.assertIn("song_b", final_data)


if __name__ == "__main__":
    unittest.main()
