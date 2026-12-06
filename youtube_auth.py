"""Shim CLI: la logica canonica è in vercel_bot/api/youtube_auth.py (inclusa nel bundle Vercel)."""
import os as _os
import sys as _sys

_ROOT = _os.path.dirname(_os.path.abspath(__file__))
_VERCEL_BOT = _os.path.join(_ROOT, "vercel_bot")
if _VERCEL_BOT not in _sys.path:
    _sys.path.insert(0, _VERCEL_BOT)

from api.youtube_auth import *  # noqa: F401,F403
from api.youtube_auth import (  # noqa: F401
    ALLOWED_YT_CHANNELS,
    SCOPES,
    YT_OAUTH_REDIRECT_URI_DEFAULT,
    YT_UPLOAD_SCOPE,
    _channel_identity,
    _get_env_or_prompt,
    _normalize_channel,
    _print_channel_identity,
    build_client_config,
    build_google_oauth_flow,
    build_web_client_config,
    env_name_for_channel_refresh_token,
    extract_refresh_token_from_code,
    is_allowed_channel,
    main,
    run_oauth_flow,
    verify_channel_identity,
    write_token_file,
)

if __name__ == "__main__":
    raise SystemExit(main())
