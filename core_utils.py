import json
import os
import tempfile
from pathlib import Path

YT_QUOTA_COSTS = {
    "videos.list": 1,
    "videos.update": 50,
    "thumbnails.set": 50,
    "captions.insert": 400,
    "channels.update": 50,
    "playlists.insert": 50,
    "playlistItems.insert": 50,
    "commentThreads.insert": 50,
}


def load_json_safe(path: str | os.PathLike, default):
    """Legge un JSON in modo sicuro restituendo `default` se assente o corrotto."""
    p = Path(path)
    if not p.is_file():
        return default
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def atomic_write_json(path: str | os.PathLike, data) -> None:
    """Scrive un JSON in modo atomico (temp file + fsync + os.replace) per evitare corruzioni parziali."""
    target = Path(path)
    parent = target.parent if str(target.parent) not in ("", ".") else Path(".")
    parent.mkdir(parents=True, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(parent),
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as tf:
            tmp_path = tf.name
            json.dump(data, tf, indent=2, ensure_ascii=False)
            tf.flush()
            try:
                os.fsync(tf.fileno())
            except OSError:
                pass
        os.replace(tmp_path, str(target))
        tmp_path = None
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


class YouTubeQuotaGuard:
    """Contatore locale della quota stimata YouTube Data API v3 per prevenire errori quotaExceeded."""

    def __init__(self, max_units: int | None = None):
        if max_units is None:
            try:
                max_units = int(os.environ.get("YT_DAILY_QUOTA_BUDGET", "8500"))
            except ValueError:
                max_units = 8500
        self.max_units = max(100, int(max_units))
        self.used_units = 0
        self.ops: list[tuple[str, int]] = []

    def estimate_proposal_cost(self, proposal: dict, mode: str) -> int:
        if not isinstance(proposal, dict):
            return 50
        if proposal.get("kind") == "channel_meta":
            return YT_QUOTA_COSTS["channels.update"] + 2

        cost = 0
        if mode in ("all", "meta"):
            cost += YT_QUOTA_COSTS["videos.list"] + YT_QUOTA_COSTS["videos.update"]
            missing_srt = ((proposal.get("drive_context") or {}).get("missing_srt")) or []
            if missing_srt:
                cost += YT_QUOTA_COSTS["captions.insert"] * len(missing_srt)
        if mode in ("all", "thumb") and proposal.get("preview_thumb_path"):
            cost += YT_QUOTA_COSTS["thumbnails.set"]
        return max(cost, 50)

    def remaining(self) -> int:
        return max(0, self.max_units - self.used_units)

    def can_afford(self, units: int) -> bool:
        return (self.used_units + max(0, int(units))) <= self.max_units

    def consume(self, units: int, label: str = "") -> int:
        u = max(0, int(units))
        self.used_units += u
        if label:
            self.ops.append((label, u))
        return self.used_units
