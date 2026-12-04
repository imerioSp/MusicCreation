from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
import importlib
import json
import logging
from pathlib import Path
from typing import Any, Protocol, TypedDict

logger = logging.getLogger(__name__)


class AIUsageLogEntry(TypedDict):
    timestamp: str
    module_name: str
    model_name: str
    prompt_tokens: int
    completion_tokens: int
    estimated_cost: float


class AIBudgetThresholdConfig(TypedDict):
    daily_token_limit: int
    monthly_token_limit: int
    fallback_to_free_router: bool
    pause_non_critical_crons: bool


class BudgetExceededError(RuntimeError):
    """Eccezione sollevata al superamento del budget AI senza fallback consentito."""

    def __init__(
        self,
        message: str,
        *,
        module_name: str,
        period: str,
        current_tokens: int,
        limit_tokens: int,
        paused: bool = False,
    ) -> None:
        super().__init__(message)
        self.module_name = module_name
        self.period = period
        self.current_tokens = current_tokens
        self.limit_tokens = limit_tokens
        self.paused = paused


class AlertNotifier(Protocol):
    def send_alert(
        self,
        subject: str,
        message: str,
        metadata: dict[str, Any] | None = None,
    ) -> bool:
        ...


class DefaultAlertNotifier:
    """Dispatcher di alert configurabile per email/Telegram senza segreti hardcoded."""

    def __init__(
        self,
        email_sender: Callable[[str, str, dict[str, Any] | None], bool] | None = None,
        telegram_sender: Callable[[str, dict[str, Any] | None], bool] | None = None,
    ) -> None:
        self.email_sender = email_sender
        self.telegram_sender = telegram_sender

    def send_alert(
        self,
        subject: str,
        message: str,
        metadata: dict[str, Any] | None = None,
    ) -> bool:
        sent = False
        if self.email_sender is not None:
            try:
                sent = bool(self.email_sender(subject, message, metadata)) or sent
            except Exception:
                logger.exception("Errore invio alert email per %s", subject)
        if self.telegram_sender is not None:
            try:
                sent = bool(self.telegram_sender(f"{subject}: {message}", metadata)) or sent
            except Exception:
                logger.exception("Errore invio alert Telegram per %s", subject)
        if self.email_sender is None and self.telegram_sender is None:
            logger.warning("AI Budget Alert [%s]: %s", subject, message)
            sent = True
        return sent


def _parse_utc_timestamp(raw_ts: str) -> datetime | None:
    if not raw_ts:
        return None
    try:
        dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _normalize_entry(raw_entry: dict[str, Any]) -> list[AIUsageLogEntry]:
    """Normalizza sia le nuove entry AIUsageLogEntry sia il formato storico di ai_usage_log.json."""
    timestamp = str(raw_entry.get("timestamp", ""))
    if "module_name" in raw_entry and "prompt_tokens" in raw_entry:
        return [
            {
                "timestamp": timestamp,
                "module_name": str(raw_entry["module_name"]),
                "model_name": str(raw_entry.get("model_name", "unknown")),
                "prompt_tokens": int(raw_entry.get("prompt_tokens", 0)),
                "completion_tokens": int(raw_entry.get("completion_tokens", 0)),
                "estimated_cost": float(raw_entry.get("estimated_cost", 0.0)),
            }
        ]

    module_name = str(raw_entry.get("script", "unknown"))
    by_model = raw_entry.get("by_model")
    if isinstance(by_model, dict) and by_model:
        normalized: list[AIUsageLogEntry] = []
        for model_name, details in by_model.items():
            if not isinstance(details, dict):
                continue
            normalized.append(
                {
                    "timestamp": timestamp,
                    "module_name": module_name,
                    "model_name": str(model_name),
                    "prompt_tokens": int(details.get("in_tokens", 0)),
                    "completion_tokens": int(details.get("out_tokens", 0)),
                    "estimated_cost": float(details.get("cost_usd", 0.0)),
                }
            )
        if normalized:
            return normalized

    return [
        {
            "timestamp": timestamp,
            "module_name": module_name,
            "model_name": str(raw_entry.get("model_name", "unknown")),
            "prompt_tokens": int(raw_entry.get("input_tokens", 0)),
            "completion_tokens": int(raw_entry.get("output_tokens", 0)),
            "estimated_cost": float(raw_entry.get("cost_usd", 0.0)),
        }
    ]


class AIUsageTracker:
    """Traccia i consumi AI su file JSON mantenendo la retrocompatibilità storica."""

    def __init__(self, log_path: str | Path = "ai_usage_log.json") -> None:
        self.log_path = Path(log_path)

    def _read_raw_entries(self) -> list[dict[str, Any]]:
        if not self.log_path.exists():
            return []
        try:
            content = self.log_path.read_text(encoding="utf-8").strip()
        except OSError:
            logger.exception("Impossibile leggere il file di log %s", self.log_path)
            return []
        if not content:
            return []
        raw_data: Any = json.loads(content)
        if not isinstance(raw_data, list):
            raise ValueError(f"Il file {self.log_path} deve contenere una lista JSON.")
        return [item for item in raw_data if isinstance(item, dict)]

    def _write_raw_entries(self, entries: list[dict[str, Any]]) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.log_path.write_text(
            json.dumps(entries, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    def log_usage(
        self,
        module_name: str,
        prompt_tokens: int,
        completion_tokens: int,
        model_name: str,
        cost: float,
    ) -> None:
        if not module_name.strip():
            raise ValueError("module_name non può essere vuoto.")
        if prompt_tokens < 0 or completion_tokens < 0:
            raise ValueError("I token non possono essere negativi.")
        if cost < 0:
            raise ValueError("Il costo stimato non può essere negativo.")

        entry: AIUsageLogEntry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "module_name": module_name,
            "model_name": model_name,
            "prompt_tokens": int(prompt_tokens),
            "completion_tokens": int(completion_tokens),
            "estimated_cost": round(float(cost), 6),
        }
        entries = self._read_raw_entries()
        entries.append(dict(entry))
        self._write_raw_entries(entries)

    def _filter_entries_by_period(
        self,
        entries: list[AIUsageLogEntry],
        period: str,
        reference_time: datetime,
    ) -> list[AIUsageLogEntry]:
        normalized_period = period.strip().lower()
        if normalized_period == "all":
            return entries

        target_day = reference_time.date().isoformat()
        target_month = reference_time.strftime("%Y-%m")

        filtered: list[AIUsageLogEntry] = []
        for entry in entries:
            dt = _parse_utc_timestamp(entry["timestamp"])
            if dt is None:
                continue
            if normalized_period == "daily":
                if dt.date().isoformat() == target_day:
                    filtered.append(entry)
            elif normalized_period == "
