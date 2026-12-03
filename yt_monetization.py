"""
Gestione monetizzazione e compliance YouTube (primo caricamento + audit):
1) Dichiara esplicitamente `paidProductPlacementDetails.hasPaidProductPlacement = False` (spec Data API v3 Nov 2026).
2) Se il canale dispone di account CMS / Content ID (`YT_CONTENT_OWNER_ID` + `YT_MONETIZATION_POLICY_ID`),
   attiva la monetizzazione tramite YouTube Partner API v1 (assets -> ownership -> claims).
3) Sui canali creator YPP standard (dove la Data API v3 non consente il toggle), restituisce il link diretto
   a YouTube Studio per l'attivazione 1-tap.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any

from googleapiclient.discovery import build


def studio_monetization_url(video_id: str) -> str:
    vid = str(video_id or "").strip()
    return f"https://studio.youtube.com/video/{vid}/monetization" if vid else ""


def _resolve_partner_config(channel_key: str = "") -> tuple[str, str]:
    ch = str(channel_key or "").strip().upper()
    owner_id = (
        os.environ.get(f"YT_CONTENT_OWNER_ID_{ch}", "").strip()
        or os.environ.get("YT_CONTENT_OWNER_ID", "").strip()
    )
    policy_id = (
        os.environ.get(f"YT_MONETIZATION_POLICY_ID_{ch}", "").strip()
        or os.environ.get("YT_MONETIZATION_POLICY_ID", "").strip()
    )
    return owner_id, policy_id


def set_no_paid_product_placement(youtube, video_id: str) -> bool:
    """Imposta paidProductPlacementDetails.hasPaidProductPlacement=False (non bloccante)."""
    if youtube is None or not video_id:
        return False
    try:
        youtube.videos().update(
            part="paidProductPlacementDetails",
            body={
                "id": video_id,
                "paidProductPlacementDetails": {"hasPaidProductPlacement": False},
            },
        ).execute()
        return True
    except Exception as exc:
        print(f"[warn][yt_monetization] paidProductPlacementDetails non aggiornato su {video_id}: {str(exc)[:120]}")
        return False


def _enable_via_partner_api(
    youtube,
    video_id: str,
    title: str,
    content_owner_id: str,
    policy_id: str,
    *,
    partner_service=None,
) -> tuple[bool, str]:
    """Attiva la monetizzazione tramite YouTube Content ID / Partner API v1 (solo account CMS)."""
    svc = partner_service
    if svc is None:
        creds = getattr(getattr(youtube, "_http", None), "credentials", None)
        if creds is None:
            return False, "credenziali OAuth non disponibili per youtubePartner"
        svc = build("youtubePartner", "v1", credentials=creds, cache_discovery=False)

    asset = svc.assets().insert(
        onBehalfOfContentOwner=content_owner_id,
        body={
            "type": "web",
            "metadata": {
                "title": str(title or video_id)[:100],
                "customId": video_id,
            },
        },
    ).execute()
    asset_id = str((asset or {}).get("id") or "").strip()
    if not asset_id:
        return False, "asset_id vuoto da Partner API"

    svc.ownership().update(
        assetId=asset_id,
        onBehalfOfContentOwner=content_owner_id,
        body={
            "general": [
                {
                    "owner": content_owner_id,
                    "ratio": 100,
                    "type": "exclude",
                }
            ]
        },
    ).execute()

    svc.claims().insert(
        onBehalfOfContentOwner=content_owner_id,
        body={
            "assetId": asset_id,
            "videoId": video_id,
            "policy": {"id": policy_id},
            "contentType": "audiovisual",
        },
    ).execute()
    return True, f"partner_claim:{asset_id}"


def ensure_video_monetization(
    youtube,
    video_id: str,
    *,
    title: str = "",
    channel_key: str = "",
    set_paid_placement: bool = True,
    partner_service=None,
) -> dict[str, Any]:
    """
    Tenta l'attivazione automatica della monetizzazione (Partner API se configurata)
    e imposta il flag no-paid-product-placement. Non solleva mai eccezioni bloccanti.
    """
    studio_url = studio_monetization_url(video_id)
    placement_ok = set_no_paid_product_placement(youtube, video_id) if set_paid_placement else False

    owner_id, policy_id = _resolve_partner_config(channel_key)
    if owner_id and policy_id:
        try:
            ok, detail = _enable_via_partner_api(
                youtube,
                video_id,
                title or video_id,
                owner_id,
                policy_id,
                partner_service=partner_service,
            )
            if ok:
                print(f"-> 💰 Monetizzazione attivata via Partner API su {video_id} ({detail})")
                return {
                    "enabled": True,
                    "mode": "partner_api",
                    "detail": detail,
                    "paid_placement_cleared": placement_ok,
                    "studio_url": studio_url,
                }
            print(f"[!] Monetizzazione Partner API non riuscita su {video_id}: {detail}")
        except Exception as exc:
            print(f"[!] Errore Partner API monetizzazione su {video_id}: {str(exc)[:140]}")

    print(
        f"-> ℹ️ Monetizzazione via Data API v3 non disponibile per account YPP standard ({video_id}). "
        f"Attivazione 1-tap: {studio_url}"
    )
    return {
        "enabled": False,
        "mode": "studio_manual",
        "detail": "YouTube Data API v3 non supporta il toggle monetizzazione senza account CMS/Partner",
        "paid_placement_cleared": placement_ok,
        "studio_url": studio_url,
    }


_YT_ID_RE = re.compile(
    r"(?:youtu\.be/|youtube\.com/(?:shorts/|watch\?(?:[^\s&]*&)*v=))([A-Za-z0-9_-]{6,20})"
)


def extract_youtube_video_ids_from_text(text: str) -> list[str]:
    """Estrae in ordine i video_id YouTube unici da youtube_links.txt o testo libero."""
    seen: set[str] = set()
    out: list[str] = []
    for m in _YT_ID_RE.finditer(str(text or "")):
        vid = m.group(1).strip()
        if vid and vid not in seen:
            seen.add(vid)
            out.append(vid)
    return out


def format_studio_monetization_links_text(video_ids: list[str]) -> str:
    """Genera il blocco testuale con i link 1-tap di YouTube Studio per Telegram."""
    vids = [str(v).strip() for v in (video_ids or []) if str(v).strip()]
    if not vids:
        return ""
    lines = ["💰 Monetizzazione 1-tap (YouTube Studio):"]
    for idx, vid in enumerate(vids):
        lbl = "Video" if idx == 0 else ("Short" if idx == 1 else f"Video {idx + 1}")
        lines.append(f"• {lbl}: {studio_monetization_url(vid)}")
    return "\n".join(lines)


def build_run_agent_reply_markup(
    rate_id: str,
    video_ids: list[str],
    *,
    include_launch_all: bool = True,
) -> str:
    """Costruisce il JSON inline_keyboard per run_agent.yml con pulsanti URL 1-tap di monetizzazione."""
    rid = str(rate_id or "track")[:48]
    rows: list[list[dict[str, str]]] = [
        [
            {"text": "🔥 Audio/Cover Top", "callback_data": f"rate_top:{rid}"},
            {"text": "👎 Qualità bassa", "callback_data": f"rate_low:{rid}"},
        ]
    ]
    if include_launch_all:
        rows.append([{"text": "🚀 Approva & Schedula Tutto", "callback_data": f"launch_all:{rid}"}])

    mon_row: list[dict[str, str]] = []
    for idx, vid in enumerate([str(v).strip() for v in (video_ids or []) if str(v).strip()][:2]):
        lbl = "💰 Monetizza Video" if idx == 0 else "💰 Monetizza Short"
        mon_row.append({"text": lbl, "url": studio_monetization_url(vid)})
    if mon_row:
        rows.append(mon_row)

    return json.dumps({"inline_keyboard": rows}, ensure_ascii=False, separators=(",", ":"))
