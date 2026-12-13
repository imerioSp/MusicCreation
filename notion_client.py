"""Adapter Python per il DB Notion «Metadati Video (YouTube/Drive)».

Contratto unico per script e agenti:
- ``upsert`` per chiave tecnica stabile (``Video ID`` = id proposta/video);
- ``query``/``get`` per leggere i metadati editoriali prima di generare testi;
- errori e retry controllati, mai il token nei log o nei messaggi.

Sicurezza: il token arriva solo da ``NOTION_TOKEN`` (env/Secret), mai da file
o chat. Se token o database non sono configurati l'adapter è inerte: gli
script continuano con i JSON locali, senza chiamate di rete.

Nessuna chiamata reale a Notion nei test: ``NotionClient`` accetta un client
HTTP iniettabile (mock) e il modulo non esegue richieste all'import.
"""
from __future__ import annotations

import os
import re
import time
from datetime import datetime, timezone
from typing import Any, Callable

import requests

import notion_mapping as nm

NOTION_API_BASE = "https://api.notion.com/v1"
NOTION_API_VERSION = "2022-06-28"
TOKEN_ENV = "NOTION_TOKEN"
DATABASE_ENV = "NOTION_DATABASE_ID"

# Campi editoriali che Notion può sovrascrivere nel repo (Notion vince).
EDITORIAL_FIELDS = ("title", "yt_title", "yt_description", "tags")

_RETRY_STATUS = {429, 500, 502, 503, 504}


class NotionError(RuntimeError):
    """Errore adapter Notion, con messaggio generico e senza segreti."""


def _clean(value: Any) -> str:
    return str(value or "").strip()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def is_configured(
    token: str | None = None,
    database_id: str | None = None,
) -> bool:
    """True se token e database sono entrambi disponibili."""
    tok = _clean(token if token is not None else os.environ.get(TOKEN_ENV))
    db = _clean(database_id if database_id is not None else os.environ.get(DATABASE_ENV))
    return bool(tok and db)


# ---------------------------------------------------------------------------
# Costruzione proprietà Notion
# ---------------------------------------------------------------------------

def _rich_text(value: Any, *, max_len: int = 2000) -> list[dict[str, Any]]:
    """Rich text Notion a blocchi da max 2000 caratteri (limite API)."""
    raw = _clean(value)
    if not raw:
        return []
    return [{"type": "text", "text": {"content": raw[i : i + max_len]}} for i in range(0, len(raw), max_len)]


def _title(value: Any) -> list[dict[str, Any]]:
    return _rich_text(value)


def _date(value: Any) -> dict[str, Any] | None:
    raw = _clean(value)
    if not raw:
        return None
    if not re.match(r"^\d{4}-\d{2}-\d{2}", raw):
        return None
    return {"start": raw}


def _url(value: Any) -> dict[str, Any] | None:
    raw = _clean(value)
    if not raw.startswith(("http://", "https://")):
        return None
    return {"url": raw}


def _select(value: Any) -> dict[str, Any] | None:
    raw = _clean(value)
    return {"name": raw} if raw else None


def _status(value: Any) -> dict[str, Any] | None:
    raw = _clean(value)
    return {"name": raw} if raw else None


def build_properties(record: dict[str, Any]) -> dict[str, Any]:
    """Record semantico -> proprietà Notion (solo campi valorizzati).

    Chiavi attese: name, video_id, title, description, tags, published_at,
    scheduled_at, youtube_url, drive_url, channel, language, monetization,
    note, publish_status.
    """
    props: dict[str, Any] = {}
    if _clean(record.get("name")):
        props["Name"] = {"title": _title(record["name"])}
    if _clean(record.get("video_id")):
        props["Video ID"] = {"rich_text": _rich_text(record["video_id"])}
    if _clean(record.get("title")):
        props["Titolo YouTube"] = {"rich_text": _rich_text(record["title"])}
    if _clean(record.get("description")):
        props["Descrizione"] = {"rich_text": _rich_text(record["description"])}
    tags = record.get("tags")
    if isinstance(tags, (list, tuple)):
        tags = ", ".join(_clean(t) for t in tags if _clean(t))
    if _clean(tags):
        props["Tag"] = {"rich_text": _rich_text(tags)}
    if _date(record.get("published_at")):
        props["Data Pubblicazione"] = {"date": _date(record["published_at"])}
    if _date(record.get("scheduled_at")):
        props["Data Programmazione"] = {"date": _date(record["scheduled_at"])}
    if _url(record.get("youtube_url")):
        props["Link YouTube"] = _url(record["youtube_url"])
    if _url(record.get("drive_url")):
        props["Link Drive"] = _url(record["drive_url"])
    if _select(record.get("channel")):
        props["Canale"] = {"select": _select(record["channel"])}
    if _select(record.get("language")):
        props["Lingua"] = {"select": _select(record["language"])}
    if _status(record.get("monetization")):
        props["Stato Monetizzazione"] = {"status": _status(record["monetization"])}
    if _clean(record.get("note")):
        props["Note"] = {"rich_text": _rich_text(record["note"])}
    if _status(record.get("publish_status")):
        props["Stato Pubblicazione"] = {"status": _status(record["publish_status"])}
    return props


def _plain_text(prop: dict[str, Any] | None) -> str:
    if not isinstance(prop, dict):
        return ""
    for key in ("rich_text", "title"):
        items = prop.get(key)
        if isinstance(items, list):
            return "".join(str((it or {}).get("plain_text") or (it or {}).get("text", {}).get("content") or "") for it in items).strip()
    if isinstance(prop.get("url"), str):
        return prop["url"]
    if isinstance(prop.get("select"), dict):
        return _clean(prop["select"].get("name"))
    if isinstance(prop.get("status"), dict):
        return _clean(prop["status"].get("name"))
    if isinstance(prop.get("date"), dict):
        return _clean(prop["date"].get("start"))
    return ""


def _extract_youtube_url(outcomes: dict[str, Any] | None) -> str:
    for value in (outcomes or {}).values():
        text = str(value or "")
        if not text.startswith("OK"):
            continue
        m = re.search(r"https://(?:www\.)?(?:youtube\.com|youtu\.be)/\S+", text)
        if m:
            return m.group(0).rstrip("),.;")
    return ""


def _tags_from_proposal(proposal: dict[str, Any]) -> list[str]:
    raw = proposal.get("tags")
    if isinstance(raw, (list, tuple)):
        return [_clean(t) for t in raw if _clean(t)]
    if isinstance(raw, str) and raw.strip():
        return [t.strip() for t in raw.split(",") if t.strip()]
    copies = proposal.get("copies") if isinstance(proposal.get("copies"), dict) else {}
    tags = copies.get("tags")
    if isinstance(tags, (list, tuple)):
        return [_clean(t) for t in tags if _clean(t)]
    if isinstance(tags, str) and tags.strip():
        return [t.strip() for t in tags.split(",") if t.strip()]
    return []


def proposal_record(
    proposal: dict[str, Any],
    *,
    publish_status: str | None = None,
    outcomes: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Mappa una proposta Drive nel record semantico Notion."""
    copies = proposal.get("copies") if isinstance(proposal.get("copies"), dict) else {}
    artist = _clean(proposal.get("artist"))
    channel = nm.channel_from_artist(artist)
    title = _clean(proposal.get("title"))
    yt_title = _clean(copies.get("yt_title") or copies.get("youtube") or title)
    yt_desc = _clean(copies.get("yt_description") or copies.get("description"))
    when = _clean(proposal.get("created_at") or proposal.get("applied_at") or _utc_now())
    status = publish_status or nm.publish_status_for(proposal.get("status"), outcomes)
    note_parts = []
    if _clean(proposal.get("folder")):
        note_parts.append(f"folder: {_clean(proposal.get('folder'))}")
    if outcomes:
        for plat, res in outcomes.items():
            note_parts.append(f"{plat}: {_clean(res)[:120]}")
    if _clean(proposal.get("suggested_social_label")):
        note_parts.append(f"slot social: {_clean(proposal.get('suggested_social_label'))}")
    if _clean(proposal.get("suggested_yt_label")):
        note_parts.append(f"slot YT: {_clean(proposal.get('suggested_yt_label'))}")
    return {
        "name": nm.build_record_name(channel, when, title),
        "video_id": _clean(proposal.get("id") or proposal.get("proposal_id")),
        "title": yt_title,
        "description": yt_desc,
        "tags": _tags_from_proposal(proposal),
        "published_at": _clean(proposal.get("applied_at")) if status == "Pubblicato" else "",
        "scheduled_at": _clean(proposal.get("suggested_yt_at") or proposal.get("suggested_social_at")),
        "youtube_url": _extract_youtube_url(outcomes),
        "drive_url": _clean(proposal.get("drive_direct_url")),
        "channel": nm.channel_to_notion(channel),
        "language": nm.language_to_notion(proposal.get("language") or "it"),
        "monetization": nm.monetization_to_notion(proposal.get("monetization")),
        "note": " · ".join(note_parts),
        "publish_status": status,
    }


# ---------------------------------------------------------------------------
# Client HTTP
# ---------------------------------------------------------------------------

class NotionClient:
    """Client minimale Notion con retry e messaggi d'errore senza segreti."""

    def __init__(
        self,
        token: str | None = None,
        database_id: str | None = None,
        *,
        http: Any = requests,
        timeout: float = 10.0,
        retries: int = 2,
        backoff_seconds: tuple[float, ...] = (1.0, 2.0, 4.0),
        sleep: Callable[[float], None] = time.sleep,
        api_version: str = NOTION_API_VERSION,
    ) -> None:
        self.token = _clean(token if token is not None else os.environ.get(TOKEN_ENV))
        self.database_id = _clean(database_id if database_id is not None else os.environ.get(DATABASE_ENV))
        self.http = http
        self.timeout = timeout
        self.retries = max(0, int(retries))
        self.backoff_seconds = backoff_seconds
        self.sleep = sleep
        self.api_version = api_version

    # -- trasporto ---------------------------------------------------------
    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.token}",
            "Notion-Version": self.api_version,
            "Content-Type": "application/json",
        }

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.token:
            raise NotionError("Notion non configurato (token mancante)")
        url = f"{NOTION_API_BASE}{path}"
        last_error = "errore sconosciuto"
        for attempt in range(self.retries + 1):
            try:
                response = self.http.request(
                    method,
                    url,
                    headers=self._headers(),
                    json=payload,
                    timeout=self.timeout,
                )
                status = int(getattr(response, "status_code", 0) or 0)
                if status in _RETRY_STATUS and attempt < self.retries:
                    delay = self.backoff_seconds[min(attempt, len(self.backoff_seconds) - 1)]
                    self.sleep(delay)
                    continue
                if status >= 400:
                    raise NotionError(f"Notion API HTTP {status}")
                try:
                    return response.json() or {}
                except Exception as exc:  # risposta non JSON
                    raise NotionError(f"Risposta Notion non valida ({type(exc).__name__})") from exc
            except NotionError:
                raise
            except Exception as exc:
                last_error = f"errore di rete ({type(exc).__name__})"
                if attempt < self.retries:
                    delay = self.backoff_seconds[min(attempt, len(self.backoff_seconds) - 1)]
                    self.sleep(delay)
                    continue
                raise NotionError(last_error) from exc
        raise NotionError(last_error)

    # -- API ---------------------------------------------------------------
    def query(self, filter_obj: dict[str, Any] | None = None, *, page_size: int = 10) -> list[dict[str, Any]]:
        if not self.database_id:
            raise NotionError("Notion non configurato (database mancante)")
        payload: dict[str, Any] = {"page_size": max(1, min(int(page_size), 100))}
        if filter_obj:
            payload["filter"] = filter_obj
        data = self._request("POST", f"/databases/{self.database_id}/query", payload)
        results = data.get("results")
        return [r for r in results if isinstance(r, dict)] if isinstance(results, list) else []

    def find_by_video_id(self, video_id: str) -> dict[str, Any] | None:
        key = _clean(video_id)
        if not key:
            return None
        results = self.query(
            {"property": "Video ID", "rich_text": {"equals": key}},
            page_size=1,
        )
        return results[0] if results else None

    def get_editorial(self, video_id: str) -> dict[str, Any]:
        """Titolo/descrizione/tag editoriali del record, se esiste."""
        page = self.find_by_video_id(video_id)
        if not page:
            return {}
        props = page.get("properties") if isinstance(page.get("properties"), dict) else {}
        tags_raw = _plain_text(props.get("Tag"))
        return {
            "title": _plain_text(props.get("Name")),
            "yt_title": _plain_text(props.get("Titolo YouTube")),
            "yt_description": _plain_text(props.get("Descrizione")),
            "tags": [t.strip() for t in tags_raw.split(",") if t.strip()],
            "page_id": _clean(page.get("id")),
        }

    def upsert(self, video_id: str, properties: dict[str, Any]) -> dict[str, Any]:
        """Crea o aggiorna la pagina con chiave ``Video ID``; ritorna azione e id."""
        key = _clean(video_id)
        if not key:
            raise NotionError("Video ID mancante per l'upsert")
        existing = self.find_by_video_id(key)
        if existing and _clean(existing.get("id")):
            page_id = _clean(existing["id"])
            self._request("PATCH", f"/pages/{page_id}", {"properties": properties})
            return {"action": "updated", "page_id": page_id}
        if not self.database_id:
            raise NotionError("Notion non configurato (database mancante)")
        data = self._request(
            "POST",
            "/pages",
            {"parent": {"database_id": self.database_id}, "properties": properties},
        )
        page_id = _clean(data.get("id"))
        if not page_id:
            raise NotionError("Notion non ha restituito l'id pagina")
        return {"action": "created", "page_id": page_id}


# ---------------------------------------------------------------------------
# Funzioni di alto livello usate dagli script (fail-open)
# ---------------------------------------------------------------------------

def _default_client() -> NotionClient | None:
    if not is_configured():
        return None
    return NotionClient()


def sync_proposal(
    proposal: dict[str, Any],
    *,
    publish_status: str | None = None,
    outcomes: dict[str, Any] | None = None,
    client: NotionClient | None = None,
) -> dict[str, Any]:
    """Upsert della proposta su Notion; ritorna metadati da salvare nel JSON.

    Fail-open: se Notion non è configurato ritorna ``{}`` (nessun rumore nei
    JSON); se la chiamata fallisce ritorna ``notion_sync_status='failed'``
    senza interrompere audit/publish.
    """
    cli = client or _default_client()
    if cli is None:
        return {}
    record = proposal_record(proposal, publish_status=publish_status, outcomes=outcomes)
    try:
        properties = build_properties(record)
        res = cli.upsert(str(record.get("video_id") or ""), properties)
        return {
            "notion_sync_status": "ok",
            "notion_sync_action": res.get("action"),
            "notion_page_id": res.get("page_id"),
            "notion_synced_at": _utc_now(),
        }
    except NotionError as exc:
        return {
            "notion_sync_status": "failed",
            "notion_sync_error": str(exc)[:200],
            "notion_synced_at": _utc_now(),
        }
    except Exception as exc:  # mai bloccare lo script per l'adapter
        return {
            "notion_sync_status": "failed",
            "notion_sync_error": f"errore adapter ({type(exc).__name__})",
            "notion_synced_at": _utc_now(),
        }


def apply_editorial_overrides(
    proposal: dict[str, Any],
    *,
    client: NotionClient | None = None,
) -> dict[str, Any]:
    """Applica al volo titolo/descrizione/tag da Notion (Notion vince).

    Ritorna una copia della proposta aggiornata; se Notion non è configurato
    o il record non esiste la proposta resta invariata.
    """
    cli = client or _default_client()
    if cli is None:
        return proposal
    key = _clean(proposal.get("id") or proposal.get("proposal_id"))
    if not key:
        return proposal
    try:
        editorial = cli.get_editorial(key)
    except NotionError:
        return proposal
    except Exception:
        return proposal
    if not editorial:
        return proposal
    updated = dict(proposal)
    if _clean(editorial.get("yt_title")):
        updated["title"] = editorial["yt_title"]
    elif _clean(editorial.get("title")):
        updated["title"] = editorial["title"]
    copies = dict(updated.get("copies") or {})
    if _clean(editorial.get("yt_title")):
        copies["yt_title"] = editorial["yt_title"]
    if _clean(editorial.get("yt_description")):
        copies["yt_description"] = editorial["yt_description"]
    if copies:
        updated["copies"] = copies
    if editorial.get("tags"):
        updated["tags"] = list(editorial["tags"])
    return updated
