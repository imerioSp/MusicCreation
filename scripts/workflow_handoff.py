"""
Utility riutilizzabile (0 token AI) per continuità automatica tra run GitHub Actions:
- Soft time budget controllato tra fasi/iterazioni (`budget.check("fase")`).
- Hard safety net via SIGALRM (su POSIX) per interrompere anche singole chiamate lente
  prima del `timeout-minutes` di GitHub Actions.
- Persistenza atomica di checkpoint JSON con scadenza automatica (TTL).
- Scrittura di `needs_continue`, `next_hop` e `extra_outputs` in `GITHUB_OUTPUT` con cap anti-loop.
"""
from __future__ import annotations

import os
import signal
import time
from pathlib import Path
from typing import Any

from core_utils import atomic_write_json, load_json_safe


class TimeBudgetExceeded(Exception):
    """Sollevata quando il workflow raggiunge il budget temporale e deve passare il testimone."""

    def __init__(self, phase: str, elapsed_s: float, *, hard: bool = False):
        self.phase = str(phase or "unknown")
        self.elapsed_s = round(float(elapsed_s), 1)
        self.hard = bool(hard)
        kind = "hard-alarm" if self.hard else "soft-budget"
        super().__init__(f"Time budget raggiunto ({kind}) nella fase '{self.phase}' dopo {self.elapsed_s}s")


def get_continuation_hop(env_name: str = "CONTINUATION_HOP") -> int:
    try:
        return max(0, int(str(os.environ.get(env_name, "0")).strip() or "0"))
    except (TypeError, ValueError):
        return 0


def get_max_continuation_hops(env_name: str = "MAX_CONTINUATION_HOPS", default: int = 4) -> int:
    try:
        return max(1, int(str(os.environ.get(env_name, str(default))).strip() or str(default)))
    except (TypeError, ValueError):
        return default


def resolve_budget_seconds(
    soft_env: str,
    hard_env: str,
    *,
    default_soft_s: float = 420.0,
    default_hard_s: float = 600.0,
) -> tuple[float, float]:
    """In TESTING=1 i budget sono 0 (disattivati) salvo override esplicito in env."""
    is_testing = os.environ.get("TESTING", "").strip() == "1"
    raw_soft = os.environ.get(soft_env, "").strip()
    raw_hard = os.environ.get(hard_env, "").strip()

    def _parse(raw: str, fallback: float) -> float:
        if not raw:
            return 0.0 if is_testing else float(fallback)
        try:
            return max(0.0, float(raw))
        except (TypeError, ValueError):
            return 0.0 if is_testing else float(fallback)

    soft_s = _parse(raw_soft, default_soft_s)
    hard_s = _parse(raw_hard, default_hard_s)
    if soft_s > 0 and hard_s > 0 and hard_s < soft_s:
        hard_s = soft_s + 30.0
    return soft_s, hard_s


class BudgetGuard:
    """Monitora il tempo trascorso e arma un SIGALRM opzionale prima del kill del runner."""

    def __init__(self, *, soft_budget_s: float = 0.0, hard_budget_s: float = 0.0):
        self.soft_budget_s = max(0.0, float(soft_budget_s or 0.0))
        self.hard_budget_s = max(0.0, float(hard_budget_s or 0.0))
        self.start_ts = time.monotonic()
        self.current_phase = "init"
        self._prev_handler: Any = None
        self._alarm_armed = False

    def elapsed_s(self) -> float:
        return max(0.0, time.monotonic() - self.start_ts)

    def check(self, phase: str) -> None:
        self.current_phase = str(phase or self.current_phase)
        if self.soft_budget_s > 0.0 and self.elapsed_s() >= self.soft_budget_s:
            raise TimeBudgetExceeded(self.current_phase, self.elapsed_s(), hard=False)

    def _on_alarm(self, _signum: int, _frame: Any) -> None:
        raise TimeBudgetExceeded(self.current_phase, self.elapsed_s(), hard=True)

    def __enter__(self) -> "BudgetGuard":
        self.start_ts = time.monotonic()
        if self.hard_budget_s > 0.0 and hasattr(signal, "SIGALRM"):
            try:
                self._prev_handler = signal.getsignal(signal.SIGALRM)
                signal.signal(signal.SIGALRM, self._on_alarm)
                signal.alarm(max(1, int(self.hard_budget_s)))
                self._alarm_armed = True
            except Exception:
                self._alarm_armed = False
        return self

    def __exit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        if self._alarm_armed and hasattr(signal, "SIGALRM"):
            try:
                signal.alarm(0)
                if self._prev_handler is not None:
                    signal.signal(signal.SIGALRM, self._prev_handler)
            except Exception:
                pass
            self._alarm_armed = False


def load_checkpoint(path: str | Path, *, max_age_s: float = 6 * 3600.0) -> dict[str, Any]:
    """Carica un checkpoint valido e non scaduto; altrimenti ritorna dict vuoto."""
    p = Path(path)
    if not p.is_file():
        return {}
    data = load_json_safe(p, {})
    if not isinstance(data, dict) or not data.get("in_progress"):
        return {}
    updated_at = float(data.get("updated_at") or 0.0)
    if updated_at > 0 and (time.time() - updated_at) > float(max_age_s):
        return {}
    return data


def save_checkpoint(path: str | Path, state: dict[str, Any]) -> None:
    payload = dict(state)
    payload["in_progress"] = True
    payload["updated_at"] = round(time.time(), 2)
    atomic_write_json(path, payload)


def clear_checkpoint(path: str | Path) -> None:
    p = Path(path)
    try:
        if p.is_file():
            p.unlink()
    except OSError:
        pass


def write_github_handoff_outputs(
    *,
    needs_continue: bool,
    next_hop: int = 0,
    phase: str = "",
    extra_outputs: dict[str, Any] | None = None,
    output_path: str | None = None,
) -> None:
    """Scrive gli output per GitHub Actions (`GITHUB_OUTPUT`) in modo sicuro."""
    target = output_path if output_path is not None else os.environ.get("GITHUB_OUTPUT", "").strip()
    if not target:
        return
    clean_phase = " ".join(str(phase or "").split())[:80]
    lines = [
        f"needs_continue={'true' if needs_continue else 'false'}\n",
        f"next_hop={int(next_hop)}\n",
        f"paused_phase={clean_phase}\n",
    ]
    for k, v in (extra_outputs or {}).items():
        clean_k = "".join(ch for ch in str(k) if ch.isalnum() or ch == "_")
        clean_v = " ".join(str(v).split())[:120]
        if clean_k:
            lines.append(f"{clean_k}={clean_v}\n")
    try:
        with open(target, "a", encoding="utf-8") as fh:
            fh.writelines(lines)
    except OSError as exc:
        print(f"[!] Impossibile scrivere GITHUB_OUTPUT ({target}): {exc}")
