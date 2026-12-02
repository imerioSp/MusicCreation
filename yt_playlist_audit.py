import audit_cooldown
from pathlib import Path
import html
import json
import os
import time
from datetime import datetime, timedelta, timezone
try:
    from google import genai
except ImportError:
    genai = None
try:
    from google.genai import types
except ImportError:
    types = None
try:
    from pydantic import BaseModel, Field
except ImportError:
    class BaseModel:
        def __init__(self, **kwargs):
            for k, v in kwargs.items():
                setattr(self, k, v)
        def model_dump(self):
            return dict(self.__dict__)
        def dict(self):
            return dict(self.__dict__)
    def Field(default=None, **kwargs):
        return default

import ai_config
import prompt_registry
from ai.retry import call_with_retry as _shared_call_with_retry
import yt_audit_common as yac
from core_utils import clip_text
from state_paths import state_path
from usage_tracker import RunUsageTracker

GOOGLE_API_KEY = os.environ.get("GOOGLE_API_KEY", "").strip()
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

PLAYLIST_PROPOSALS_FILE = state_path("yt_playlist_proposals.json")
TEXT_MODEL = ai_config.TEXT_MODEL
MAX_OPS_PER_CHANNEL = 20

client = genai.Client(api_key=GOOGLE_API_KEY, http_options={"api_version": "v1beta"}) if (genai is not None and GOOGLE_API_KEY) else None
_UT = RunUsageTracker("yt_playlist_audit.py")


class NewPlaylistItem(BaseModel):
    title: str
    description: str
    video_ids: list[str] = Field(default_factory=list)


class ExistingPlaylistAdd(BaseModel):
    playlist_id: str
    video_ids: list[str] = Field(default_factory=list)
    reason: str = ""


class ExistingPlaylistRemove(BaseModel):
    playlist_id: str
    video_ids: list[str] = Field(default_factory=list)
    reason: str = ""


class PlaylistAuditPlan(BaseModel):
    rationale: str
    new_playlists: list[NewPlaylistItem] = Field(default_factory=list)
    add_to_existing: list[ExistingPlaylistAdd] = Field(default_factory=list)
    remove_from_existing: list[ExistingPlaylistRemove] = Field(default_factory=list)


def _call_with_retry(fn, retries=3, delays=(5, 15, 30)):
    return _shared_call_with_retry(
        fn,
        retries=retries,
        delays=delays,
        error_message="Chiamata Gemini fallita dopo {retries} tentativi: {error}",
    )


def fetch_channel_videos_and_playlists(youtube) -> tuple[list[dict], list[dict]]:
    """Scarica fino a 100 video pubblici del canale e tutte le playlist con i relativi elementi."""
    ch_resp = youtube.channels().list(part="contentDetails", mine=True).execute()
    items = ch_resp.get("items", [])
    if not items:
        return [], []
    uploads_id = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]

    video_ids = []
    next_page = None
    while len(video_ids) < 100:
        pl_resp = youtube.playlistItems().list(
            part="contentDetails",
            playlistId=uploads_id,
            maxResults=50,
            pageToken=next_page,
        ).execute()
        for it in pl_resp.get("items", []):
            vid = it.get("contentDetails", {}).get("videoId")
            if vid:
                video_ids.append(vid)
        next_page = pl_resp.get("nextPageToken")
        if not next_page:
            break

    videos = []
    for i in range(0, len(video_ids), 50):
        batch = video_ids[i : i + 50]
        v_resp = youtube.videos().list(part="snippet,statistics,status", id=",".join(batch)).execute()
        for v in v_resp.get("items", []):
            if v.get("status", {}).get("privacyStatus") != "public":
                continue
            videos.append({
                "video_id": v["id"],
                "title": v.get("snippet", {}).get("title", ""),
                "views": int(v.get("statistics", {}).get("viewCount", 0)),
            })

    playlists = []
    pl_list = youtube.playlists().list(part="snippet,status,contentDetails", mine=True, maxResults=50).execute()
    for pl in pl_list.get("items", []):
        pl_id = pl["id"]
        pl_items = []
        p_tok = None
        while len(pl_items) < 200:
            pi_resp = youtube.playlistItems().list(
                part="snippet,status,contentDetails",
                playlistId=pl_id,
                maxResults=50,
                pageToken=p_tok,
            ).execute()
            for pit in pi_resp.get("items", []):
                pl_items.append({
                    "playlist_item_id": pit["id"],
                    "video_id": pit.get("contentDetails", {}).get("videoId", ""),
                    "title": pit.get("snippet", {}).get("title", ""),
                    "privacy": pit.get("status", {}).get("privacyStatus", ""),
                })
            p_tok = pi_resp.get("nextPageToken")
            if not p_tok:
                break

        playlists.append({
            "playlist_id": pl_id,
            "title": pl.get("snippet", {}).get("title", ""),
            "description": (pl.get("snippet", {}).get("description", "") or "")[:300],
            "privacy": pl.get("status", {}).get("privacyStatus", "public"),
            "items": pl_items,
        })

    return videos, playlists


def sanitize_and_cap_plan(plan: PlaylistAuditPlan, videos: list[dict], playlists: list[dict], max_ops: int = MAX_OPS_PER_CHANNEL) -> dict:
    """Valida gli ID reali, evita duplicati, risolve i playlist_item_id per le rimozioni e applica il tetto di quota."""
    valid_vids = {v["video_id"]: v["title"] for v in videos}
    pl_by_id = {p["playlist_id"]: p for p in playlists}
    ops_left = max_ops

    # 1) Rileva automaticamente duplicati e video rimossi/privati nelle playlist esistenti
    removals_out = []
    seen_remove_item_ids = set()
    deleted_removed_count = 0

    for p in playlists:
        seen_vids_in_pl = set()
        for it in p["items"]:
            if ops_left <= 0:
                break
            vid = it["video_id"]
            pid = it["playlist_item_id"]
            is_deleted_item = it.get("privacy") in ("private", "privacyStatusUnspecified") or it.get("title") in ("Deleted video", "Private video")
            if is_deleted_item and deleted_removed_count < 8:
                removals_out.append({
                    "playlist_id": p["playlist_id"],
                    "playlist_title": p["title"],
                    "playlist_item_id": pid,
                    "video_id": vid,
                    "video_title": it.get("title") or vid,
                    "reason": "Video privato/eliminato",
                })
                seen_remove_item_ids.add(pid)
                deleted_removed_count += 1
                ops_left -= 1
            elif vid in seen_vids_in_pl:
                removals_out.append({
                    "playlist_id": p["playlist_id"],
                    "playlist_title": p["title"],
                    "playlist_item_id": pid,
                    "video_id": vid,
                    "video_title": it.get("title") or vid,
                    "reason": "Duplicato nella playlist",
                })
                seen_remove_item_ids.add(pid)
                ops_left -= 1
            else:
                seen_vids_in_pl.add(vid)

    # 2) Rimozioni suggerite da Gemini (video fuori tema)
    for rem in plan.remove_from_existing:
        if ops_left <= 0:
            break
        pl = pl_by_id.get(rem.playlist_id)
        if not pl:
            continue
        for vid in rem.video_ids:
            if ops_left <= 0:
                break
            match_item = next((it for it in pl["items"] if it["video_id"] == vid and it["playlist_item_id"] not in seen_remove_item_ids), None)
            if not match_item:
                continue
            removals_out.append({
                "playlist_id": pl["playlist_id"],
                "playlist_title": pl["title"],
                "playlist_item_id": match_item["playlist_item_id"],
                "video_id": vid,
                "video_title": match_item.get("title") or valid_vids.get(vid, vid),
                "reason": (rem.reason or "Fuori tema")[:100],
            })
            seen_remove_item_ids.add(match_item["playlist_item_id"])
            ops_left -= 1

    # 3) Aggiunte a playlist esistenti (solo video validi e non gia presenti)
    adds_out = []
    for add in plan.add_to_existing:
        if ops_left <= 0:
            break
        pl = pl_by_id.get(add.playlist_id)
        if not pl:
            continue
        existing_vids = {it["video_id"] for it in pl["items"]}
        chosen = []
        for vid in add.video_ids:
            if ops_left <= 0:
                break
            if vid in valid_vids and vid not in existing_vids and vid not in chosen:
                chosen.append(vid)
                existing_vids.add(vid)
                ops_left -= 1
        if chosen:
            adds_out.append({
                "playlist_id": pl["playlist_id"],
                "playlist_title": pl["title"],
                "video_ids": chosen,
                "video_titles": [valid_vids[v] for v in chosen],
                "reason": (add.reason or "Coerente con tema/genere della playlist")[:120],
            })

    # 4) Nuove playlist (almeno 2 video validi e titolo non duplicato)
    existing_titles_low = {p["title"].strip().lower() for p in playlists}
    new_pl_out = []
    for np in plan.new_playlists:
        if ops_left < 3:  # 1 creazione + almeno 2 video
            break
        clean_title = yac.sanitize_title(np.title)
        if not clean_title or clean_title.lower() in existing_titles_low:
            continue
        unique_vids = []
        for vid in np.video_ids:
            if vid in valid_vids and vid not in unique_vids:
                unique_vids.append(vid)
        max_vids_for_new = min(len(unique_vids), ops_left - 1)
        if max_vids_for_new < 2:
            continue
        chosen_vids = unique_vids[:max_vids_for_new]
        new_pl_out.append({
            "title": clean_title,
            "description": yac.sanitize_description(np.description)[:1000],
            "video_ids": chosen_vids,
            "video_titles": [valid_vids[v] for v in chosen_vids],
        })
        existing_titles_low.add(clean_title.lower())
        ops_left -= (1 + len(chosen_vids))

    total_ops = (
        len(removals_out)
        + sum(len(a["video_ids"]) for a in adds_out)
        + sum(1 + len(n["video_ids"]) for n in new_pl_out)
    )

    return {
        "rationale": plan.rationale.strip()[:400],
        "new_playlists": new_pl_out,
        "add_to_existing": adds_out,
        "remove_from_existing": removals_out,
        "total_ops": total_ops,
    }


def generate_playlist_plan(channel_key: str, videos: list[dict], playlists: list[dict]) -> PlaylistAuditPlan:
    if client is None:
        raise RuntimeError("Client Gemini non inizializzato (verifica GOOGLE_API_KEY e google-genai).")

    # Prioritizza i video non ancora presenti in alcuna playlist cosi non restano tagliati fuori
    categorized_ids = {it.get("video_id") for p in playlists for it in (p.get("items") or []) if it.get("video_id")}
    uncategorized = [v for v in videos if v["video_id"] not in categorized_ids]
    categorized = [v for v in videos if v["video_id"] in categorized_ids]
    selected_vids = (uncategorized + categorized)[:80]
    visible_ids = {v["video_id"] for v in selected_vids}

    compact_videos = [{"id": v["video_id"], "t": v["title"][:68], "v": v["views"]} for v in selected_vids]
    compact_playlists = [
        {
            "id": p["playlist_id"],
            "t": p["title"][:60],
            "n": len(p["items"]),
            "vids": [it["video_id"] for it in p["items"] if it.get("video_id") in visible_ids],
        }
        for p in playlists
    ]

    channel_focus = (
        "ItPhonk: Italian Phonk, Brazilian Funk, Drift Phonk e meme musicali italiani."
        if channel_key == "itphonk"
        else "spim ai project: traduzioni/AI cover multilingua (IT, DE, CS, EN, RO...), remix Phonk/Dance e meme song."
    )

    prompt = (
        f"YouTube Channel Manager SEO per {channel_focus}\n"
        f"VIDEO(id,t=titolo,v=views):{json.dumps(compact_videos, ensure_ascii=False, separators=(',', ':'))}\n"
        f"PLAYLIST(id,t=titolo,n=tot_video,vids=id_visibili_gia_presenti):{json.dumps(compact_playlists, ensure_ascii=False, separators=(',', ':'))}\n"
        "COMPITO: 1) add_to_existing: aggiungi video pertinenti mancanti (SOLO id da VIDEO, motivo <=100 char). "
        "2) remove_from_existing: rimuovi SOLO video chiaramente fuori tema. "
        "3) new_playlists: 0-2 nuove playlist SEO SOLO se >=3 video affini non raggruppati (titolo ricercabile, desc 2 righe). "
        "4) rationale: sintesi strategica in 2 frasi in italiano. Max 15-18 operazioni totali."
    )

    def _call():
        cfg = ai_config.build_genai_config(
            system_instruction=prompt_registry.compose_system_prompt(
                "yt_playlist_audit.plan",
                variables={"channel_focus": channel_focus},
                model_id=TEXT_MODEL,
            ),
            response_schema=PlaylistAuditPlan,
            temperature=0.2,
            thinking_budget=0,
        )
        resp, used_m = ai_config.generate_with_fallback(client, TEXT_MODEL, prompt, config=cfg, fallback_model=TEXT_MODEL)
        _UT.record_response(ai_config.resolve_used_model(resp, used_m), resp, extra_kind="text")
        if resp.parsed is not None:
            return resp.parsed
        raw_txt = str(getattr(resp, "text", "") or "").strip()
        if raw_txt and hasattr(PlaylistAuditPlan, "model_validate_json"):
            return PlaylistAuditPlan.model_validate_json(raw_txt)
        raise ValueError("Risposta Gemini vuota (parsed=None).")

    return _call_with_retry(_call)


def build_proposal_message(proposal: dict) -> str:
    ch_label = "ItPhonk" if proposal["channel"] == "itphonk" else "spim ai project"
    plan = proposal["plan"]

    n_new = len(plan.get("new_playlists", []))
    n_add = sum(len(a.get("video_ids", [])) for a in plan.get("add_to_existing", []))
    n_rem = len(plan.get("remove_from_existing", []))

    lines = [
        f"📂 <b>AUDIT PLAYLIST — {html.escape(ch_label)}</b>",
        f"📊 ➕ {n_new} nuove | 📥 +{n_add} video | 🗑️ -{n_rem} video",
    ]
    if plan.get("rationale"):
        lines.append(f"💡 <b>Perché:</b> {html.escape(clip_text(plan['rationale'], 240))}")

    if plan.get("new_playlists"):
        lines.append("\n<b>➕ Nuove playlist:</b>")
        for np in plan["new_playlists"]:
            lines.append(f"• <b>{html.escape(clip_text(np['title'], 65))}</b> ({len(np['video_ids'])} video)")
            for vt in np.get("video_titles", [])[:5]:
                lines.append(f"  ↳ {html.escape(clip_text(vt, 55))}")
            extra = len(np.get("video_titles", [])) - 5
            if extra > 0:
                lines.append(f"  ↳ <i>… +{extra} altri</i>")

    if plan.get("add_to_existing"):
        lines.append("\n<b>📥 Aggiunte a playlist:</b>")
        for add in plan["add_to_existing"]:
            pl_url = f"https://www.youtube.com/playlist?list={add['playlist_id']}"
            pl_link = f'<a href="{html.escape(pl_url, quote=True)}">{html.escape(clip_text(add["playlist_title"], 50))}</a>'
            reason_s = f" — <i>{html.escape(clip_text(add['reason'], 85))}</i>" if add.get("reason") else ""
            lines.append(f"• {pl_link} (<b>+{len(add['video_ids'])}</b>){reason_s}")
            for vt in add.get("video_titles", [])[:5]:
                lines.append(f"  ↳ + {html.escape(clip_text(vt, 55))}")
            extra = len(add.get("video_titles", [])) - 5
            if extra > 0:
                lines.append(f"  ↳ <i>… +{extra} altri</i>")

    if plan.get("remove_from_existing"):
        lines.append("\n<b>🗑️ Rimozioni:</b>")
        for rem in plan["remove_from_existing"][:8]:
            pl_url = f"https://www.youtube.com/playlist?list={rem['playlist_id']}"
            pl_link = f'<a href="{html.escape(pl_url, quote=True)}">{html.escape(clip_text(rem["playlist_title"], 40))}</a>'
            lines.append(
                f"• Da {pl_link}: <b>{html.escape(clip_text(rem['video_title'], 48))}</b> "
                f"(<i>{html.escape(clip_text(rem.get('reason', 'Fuori tema'), 70))}</i>)"
            )
        extra_rem = len(plan["remove_from_existing"]) - 8
        if extra_rem > 0:
            lines.append(f"  <i>… +{extra_rem} altre rimozioni</i>")

    footer = f"\n⚙️ <b>Operazioni API:</b> {plan['total_ops']}"

    max_len = 3850 - len(footer)
    out = []
    cur_len = 0
    truncated = False
    for line in lines:
        add_len = len(line) + 1
        if cur_len + add_len > max_len:
            truncated = True
            break
        out.append(line)
        cur_len += add_len

    if truncated:
        out.append("<i>… (abbreviato per limite Telegram)</i>")
    out.append(footer)
    return "\n".join(out)


def send_proposal_to_telegram(proposal: dict):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        return
    msg = build_proposal_message(proposal)
    kb = {
        "inline_keyboard": [[
            {"text": "✅ Approva e Applica", "callback_data": f"ytpl_apply:{proposal['id']}"},
            {"text": "⏭️ Ignora", "callback_data": f"ytpl_ignore:{proposal['id']}"},
        ]]
    }
    yac.tg_post_safe(
        TELEGRAM_TOKEN,
        "sendMessage",
        payload={
            "chat_id": TELEGRAM_CHAT_ID,
            "text": msg,
            "parse_mode": "HTML",
            "reply_markup": kb,
            "disable_web_page_preview": True,
        },
    )


def expire_old_proposals(proposals: list[dict], max_pending_days: int = 14) -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(days=max_pending_days)
    expired = 0
    for pr in proposals:
        if pr.get("status") != "pending":
            continue
        try:
            dt = datetime.fromisoformat(str(pr.get("created_at", "")).replace("Z", "+00:00"))
            if dt < cutoff:
                pr["status"] = "expired"
                expired += 1
        except Exception:
            continue
    return expired


def _write_json_atomic(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def save_playlist_proposal_incremental(
    proposal: dict,
    *,
    proposals_file: str | Path = "yt_playlist_proposals.json",
) -> dict:
    """Salva o aggiorna immediatamente una singola proposta su disco in modo atomico."""
    if not isinstance(proposal, dict):
        return {}
    p_path = Path(proposals_file)
    existing: list = []
    if p_path.is_file():
        try:
            raw = json.loads(p_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                existing = [x for x in raw if isinstance(x, dict)]
        except Exception:
            existing = []

    rec = dict(proposal)
    rec.setdefault("status", "pending")
    pid = str(rec.get("proposal_id") or rec.get("id") or "").strip()
    ch = str(rec.get("channel") or "").strip().lower()
    vid = str(rec.get("video_id") or "").strip()

    match_idx = -1
    for idx, cur in enumerate(existing):
        cur_pid = str(cur.get("proposal_id") or cur.get("id") or "").strip()
        if pid and cur_pid == pid:
            match_idx = idx
            break
        if ch and vid and str(cur.get("channel") or "").strip().lower() == ch and str(cur.get("video_id") or "").strip() == vid:
            match_idx = idx
            break

    if match_idx >= 0:
        merged = dict(existing[match_idx])
        merged.update(rec)
        existing[match_idx] = merged
        rec = merged
    else:
        existing.append(rec)

    _write_json_atomic(p_path, existing)
    return rec


def main():
    proposals = yac.load_json(PLAYLIST_PROPOSALS_FILE, [])
    expire_old_proposals(proposals)

    ts = int(time.time())
    created_any = False

    try:
        for channel_key in ("itphonk", "spim"):
            if any(p.get("channel") == channel_key and p.get("status") == "pending" for p in proposals):
                print(f"[{channel_key}] Esiste gia una proposta playlist pending, salto.")
                continue

            try:
                youtube = yac.get_youtube_service(channel_key)
                if not youtube:
                    continue

                print(f"[{channel_key}] Scansione video e playlist YouTube...")
                videos, playlists = fetch_channel_videos_and_playlists(youtube)
                modified_vids = (
                    audit_cooldown.extract_modified_ids(proposals, id_keys=("video_id",), cooldown_days=7.0)
                    | audit_cooldown.load_cross_audit_modified_ids("youtube", cooldown_days=7.0)
                )
                if modified_vids and videos:
                    before_n = len(videos)
                    videos = [
                        v for v in videos
                        if str(v.get("video_id") or v.get("id") or "").strip() not in modified_vids
                    ]
                    skipped_n = before_n - len(videos)
                    if skipped_n:
                        print(f"[{channel_key}] Saltati {skipped_n} video gia modificati negli ultimi 7 giorni.")
                if not videos:
                    print(f"[{channel_key}] Nessun video idoneo (o tutti in cooldown 7gg), salto.")
                    continue

                raw_plan = generate_playlist_plan(channel_key, videos, playlists)
                clean_plan = sanitize_and_cap_plan(raw_plan, videos, playlists)

                if clean_plan["total_ops"] == 0:
                    print(f"[{channel_key}] Playlist gia ottimizzate (0 operazioni proposte).")
                    continue

                proposal = {
                    "id": f"pl_{ts}_{channel_key}",
                    "channel": channel_key,
                    "status": "pending",
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "plan": clean_plan,
                }
                save_playlist_proposal_incremental(proposal, proposals_file=PLAYLIST_PROPOSALS_FILE)
                proposals.append(proposal)
                send_proposal_to_telegram(proposal)
                created_any = True
                print(f"[{channel_key}] Inviata proposta playlist {proposal['id']} ({clean_plan['total_ops']} ops).")
            except Exception as e:
                print(f"[!] Errore audit playlist per {channel_key}: {e}")
    finally:
        if len(proposals) > 30:
            proposals = proposals[-30:]
        yac.save_json(PLAYLIST_PROPOSALS_FILE, proposals)
        _UT.log_and_persist()

    if not created_any:
        print("Nessuna nuova proposta playlist inviata.")


if __name__ == "__main__":
    main()
