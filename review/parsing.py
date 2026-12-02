"""Parsing, validazione e normalizzazione del report JSON di review.

Le implementazioni pure vivono in ``opencode_review_utils`` (unica fonte di
verità); questo modulo mantiene i nomi storici e il percorso di default per
compatibilità con il package ``review``, ``opencode_reviewer`` e i test.
"""

from opencode_review_utils import (
    DEFAULT_REPORT_FILE,
    default_review_report,
    extract_report_json,
    normalize_review_report,
    parse_review_report,
)

DEFAULT_REPORT = default_review_report()

__all__ = [
    "DEFAULT_REPORT",
    "DEFAULT_REPORT_FILE",
    "default_review_report",
    "extract_report_json",
    "normalize_review_report",
    "parse_review_report",
]
