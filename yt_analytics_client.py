"""Wrapper retrocompatibile per il client YouTube Analytics.

L'implementazione vive in :mod:`yt_audit.analytics_client`; questo modulo root è
mantenuto intenzionalmente per preservare gli import storici
``import yt_analytics_client as ytac`` usati da entrypoint, workflow e test.
Non accorparlo né rimuoverlo senza aggiornare tutti i riferimenti.
"""

from yt_audit.analytics_client import *  # noqa: F401,F403
from yt_audit.analytics_client import (  # noqa: F401
    ANALYTICS_METRICS,
    _is_permission_or_api_error,
    diagnose_video_bottleneck,
    enrich_catalog_with_analytics,
    fetch_all_channels_analytics,
    fetch_video_analytics_by_channel,
    get_youtube_analytics_service,
)
