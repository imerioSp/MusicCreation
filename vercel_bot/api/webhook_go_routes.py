"""Smart-links routes for webhook (split step 7)."""
from flask import Response, redirect, request

from api.smart_links import (
    find_track_by_slug,
    get_cached_public_catalog,
    is_safe_public_music_url,
    render_catalog_page,
    render_track_page,
)


def _wh():
    from api import webhook
    return webhook


def smart_links_catalog():
    wh = _wh()
    tracks = get_cached_public_catalog(lambda: wh._gh_get_json_content(wh.HISTORY_URL))
    return Response(render_catalog_page(tracks), status=200, mimetype="text/html")


def smart_links_track(slug):
    wh = _wh()
    tracks = get_cached_public_catalog(lambda: wh._gh_get_json_content(wh.HISTORY_URL))
    track = find_track_by_slug(tracks, slug)
    if not track:
        return Response(render_catalog_page(tracks), status=404, mimetype="text/html")
    dest = str(request.args.get("to") or "").strip().lower()
    if dest == "spotify" and is_safe_public_music_url(track.get("spotify_url", "")):
        return redirect(track["spotify_url"], code=302)
    if dest == "youtube" and is_safe_public_music_url(track.get("youtube_url", "")):
        return redirect(track["youtube_url"], code=302)
    return Response(render_track_page(track), status=200, mimetype="text/html")
