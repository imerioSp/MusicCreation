"""
Analytics Dashboard Module for Music Generation and Social Monitoring

Aggregates metrics from existing JSON sources and produces periodic reports.
Uses only standard library and existing dependencies.
No secrets are exposed; file access respects repository permissions.
"""

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional


# Data models (shared contracts)
GenerationMetric = Dict[str, Any]
ReleaseMetric = Dict[str, Any]
SocialAuditMetric = Dict[str, Any]
TokenUsageMetric = Dict[str, Any]


class AnalyticsDashboard:
    """Dashboard for aggregating music generation and social analytics."""

    def __init__(self, data_dir: Optional[str] = None) -> None:
        self.data_dir = data_dir or os.getenv("ANALYTICS_DATA_DIR", ".")
        self._ensure_data_dir()

    def _ensure_data_dir(self) -> None:
        """Ensure data directory exists."""
        if self.data_dir and not os.path.exists(self.data_dir):
            os.makedirs(self.data_dir, exist_ok=True)

    def load_json(self, filepath: str) -> Optional[List[Dict]]:
        """Load JSON data from a file."""
        path = Path(filepath)
        if not path.exists():
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, IOError):
            return None

    def aggregate_generation_metrics(self, raw_data: List[GenerationMetric]) -> Dict:
        """Aggregate generation metrics."""
        if not raw_data:
            return {
                "total_generations": 0,
                "successful_generations": 0,
                "success_rate": 0.0,
                "average_quality": 0.0,
                "total_tokens": 0,
            }

        total = len(raw_data)
        successful = sum(1 for m in raw_data if m.get("success"))
        quality_scores = [m.get("quality_score", 0.0) for m in raw_data]
        token_counts = [m.get("token_count", 0) for m in raw_data]

        return {
            "total_generations": total,
            "successful_generations": successful,
            "success_rate": round(successful / total, 2) if total > 0 else 0.0,
            "average_quality": round(sum(quality_scores) / len(quality_scores), 2) if quality_scores else 0.0,
            "total_tokens": sum(token_counts),
        }

    def aggregate_release_metrics(self, raw_data: List[ReleaseMetric]) -> Dict:
        """Aggregate release/distrokid metrics."""
        if not raw_data:
            return {
                "total_releases": 0,
                "successful_releases": 0,
                "success_rate": 0.0,
                "average_response_time": 0.0,
                "total_token_usage": 0,
            }

        total = len(raw_data)
        successful = sum(1 for m in raw_data if m.get("success"))
        response_times = [m.get("distrokid_response_time", 0.0) for m in raw_data]
        token_usages = [m.get("token_usage", 0) for m in raw_data]

        return {
            "total_releases": total,
            "successful_releases": successful,
            "success_rate": round(successful / total, 2) if total > 0 else 0.0,
            "average_response_time": round(sum(response_times) / len(response_times), 2) if response_times else 0.0,
            "total_token_usage": sum(token_usages),
        }

    def aggregate_social_audit_metrics(self, raw_data: List[SocialAuditMetric]) -> Dict:
        """Aggregate social audit metrics."""
        if not raw_data:
            return {
                "total_proposals": 0,
                "audit_results": {},
                "average_engagement": 0.0,
            }

        total = len(raw_data)
        audit_results: Dict[str, int] = {}
        for m in raw_data:
            result = m.get("audit_result", "unknown")
            audit_results[result] = audit_results.get(result, 0) + 1

        engagement_scores = [m.get("engagement_score", 0.0) for m in raw_data]

        return {
            "total_proposals": total,
            "audit_results": audit_results,
            "average_engagement": round(sum(engagement_scores) / len(engagement_scores), 2) if engagement_scores else 0.0,
        }

    def aggregate_token_usage(self, raw_data: List[TokenUsageMetric]) -> Dict:
        """Aggregate token usage metrics."""
        if not raw_data:
            return {
                "total_tokens_used": 0,
                "period_start": "",
                "period_end": "",
            }

        def _token_value(metric: TokenUsageMetric) -> int:
            for key in ("total_tokens_used", "token_count", "token_usage"):
                value = metric.get(key)
                if value is None:
                    continue
                try:
                    return int(value)
                except (TypeError, ValueError):
                    continue
            return 0

        total_tokens = sum(_token_value(m) for m in raw_data)

        all_starts = [str(m.get("period_start")) for m in raw_data if m.get("period_start")]
        all_ends = [str(m.get("period_end")) for m in raw_data if m.get("period_end")]

        period_start = min(all_starts) if all_starts else ""
        period_end = max(all_ends) if all_ends else ""

        return {
            "total_tokens_used": total_tokens,
            "period_start": period_start,
            "period_end": period_end,
        }

    def load_and_aggregate(self) -> Dict:
        """Load all data sources and aggregate metrics."""
        results: Dict = {}

        # Load ai_quality_history.json
        ai_data = self.load_json(os.path.join(self.data_dir, "ai_quality_history.json"))
        if ai_data:
            results["generation"] = self.aggregate_generation_metrics(ai_data)
        else:
            results["generation"] = self.aggregate_generation_metrics([])

        # Load social_audit_proposals.json
        social_data = self.load_json(os.path.join(self.data_dir, "social_audit_proposals.json"))
        if social_data:
            results["social"] = self.aggregate_social_audit_metrics(social_data)
        else:
            results["social"] = self.aggregate_social_audit_metrics([])

        # Load distrokid releases
        distrokid_data = self.load_json(os.path.join(self.data_dir, "distrokid_releases.json"))
        if distrokid_data:
            results["releases"] = self.aggregate_release_metrics(distrokid_data)
        else:
            results["releases"] = self.aggregate_release_metrics([])

        # Token usage from all sources
        token_data: List[Dict] = []
        if ai_data:
            token_data.extend(ai_data)
        if social_data:
            token_data.extend(social_data)
        if distrokid_data:
            token_data.extend(distrokid_data)

        results["token_usage"] = self.aggregate_token_usage(token_data)

        return results

    def generate_report(self) -> str:
        """Generate a readable text report."""
        metrics = self.load_and_aggregate()

        lines = [
            "=" * 60,
            "MUSIC GENERATION & SOCIAL ANALYTICS DASHBOARD",
            "=" * 60,
            f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
            "",
            "--- GENERATION METRICS ---",
            f"Total Generations: {metrics['generation']['total_generations']}",
            f"Successful Generations: {metrics['generation']['successful_generations']}",
            f"Success Rate: {metrics['generation']['success_rate'] * 100:.1f}%",
            f"Average Quality Score: {metrics['generation']['average_quality']}",
            f"Total Tokens Used: {metrics['generation']['total_tokens']}",
            "",
            "--- DISTROKID RELEASE METRICS ---",
            f"Total Releases: {metrics['releases']['total_releases']}",
            f"Successful Releases: {metrics['releases']['successful_releases']}",
            f"Success Rate: {metrics['releases']['success_rate'] * 100:.1f}%",
            f"Average Response Time: {metrics['releases']['average_response_time']}s",
            f"Total Token Usage: {metrics['releases']['total_token_usage']}",
            "",
            "--- SOCIAL AUDIT METRICS ---",
            f"Total Audit Proposals: {metrics['social']['total_proposals']}",
            f"Average Engagement Score: {metrics['social']['average_engagement']}",
            f"Audit Results Distribution: {metrics['social']['audit_results']}",
            "",
            "--- TOKEN USAGE (PERIOD) ---",
            f"Total Tokens Used: {metrics['token_usage']['total_tokens_used']}",
            f"Period: {metrics['token_usage']['period_start']} to {metrics['token_usage']['period_end']}",
            "",
            "=" * 60,
            "END OF REPORT",
            "=" * 60,
        ]

        return "\n".join(lines)


    def format_telegram_summary(self, ai_logs: Optional[List[Dict[str, Any]]] = None) -> str:
        """Restituisce una riga sintetica HTML per Weekly Pulse / Telegram sui token aggregati."""
        rows = ai_logs if ai_logs is not None else (self.load_json(os.path.join(self.data_dir, "ai_usage_log.json")) or [])
        if not isinstance(rows, list) or not rows:
            return ""
        normalized = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            ts = str(r.get("timestamp") or "")[:10]
            normalized.append({
                "total_tokens_used": r.get("total_tokens", r.get("total_tokens_used", 0)),
                "period_start": r.get("period_start") or ts,
                "period_end": r.get("period_end") or ts,
            })
        agg = self.aggregate_token_usage(normalized)
        if not agg.get("total_tokens_used"):
            return ""
        period = f" ({agg['period_start']} → {agg['period_end']})" if agg.get("period_start") else ""
        return f"• Totale storico log: <b>{agg['total_tokens_used']:,}</b> token{period}"


def main() -> None:
    """CLI entry point."""
    import sys

    data_dir = sys.argv[1] if len(sys.argv) > 1 else "."

    dashboard = AnalyticsDashboard(data_dir)
    report = dashboard.generate_report()
    print(report)


if __name__ == "__main__":
    main()
