"""Pure/stateless helpers extracted from webhook.py for testability and reuse."""

from api import channels
import base64
import json
import time


def resolve_artist_name(idea):
    raw = str(
        idea.get("artist_name")
        or idea.get("artist")
        or idea.get("channel")
        or ""
    ).strip().lower()
    return channels.B() if channels.is_b(raw) else channels.A()


def is_translation_idea(idea):
    channel = str(idea.get("channel") or "").lower()
    return "traduz" in channel or "translat" in channel


def _decode_github_contents_payload(data: dict, *, http_get, gh_headers) -> str:
    """Decodifica il contenuto base64 da Contents API con fallback non-ricorsivo a Git Blobs API se > 1 MB."""
    raw_content = str(data.get("content") or "").strip()
    if raw_content:
        return base64.b64decode(raw_content).decode("utf-8")

    headers = gh_headers() if callable(gh_headers) else gh_headers
    git_url = str(data.get("git_url") or "").strip()
    if git_url:
        br = http_get(git_url, headers=headers, timeout=15)
        br.raise_for_status()
        bdata = br.json() if hasattr(br, "json") else {}
        blob_content = str((bdata or {}).get("content") or "").strip()
        if blob_content:
            encoding = str((bdata or {}).get("encoding") or "base64").strip().lower()
            if encoding == "base64":
                return base64.b64decode(blob_content).decode("utf-8")
            return blob_content

    download_url = str(data.get("download_url") or "").strip()
    if download_url:
        dr = http_get(download_url, headers=headers, timeout=15)
        dr.raise_for_status()
        return dr.text

    raise ValueError("GitHub file payload privo di content/git_url/download_url")


def gh_get_json_content(url, http_get, gh_headers, timeout=10):
    if "api.github.com/repos//" in url:
        return []  # stato privato senza STATE_REPO: nessun dato, nessuna richiesta
    r = http_get(url, headers=gh_headers(), timeout=timeout)
    if getattr(r, "status_code", 200) == 404:
        return []  # file di stato non ancora creato
    r.raise_for_status()
    return json.loads(_decode_github_contents_payload(r.json(), http_get=http_get, gh_headers=gh_headers))


def mutate_github_json_with_retry(
    url,
    mutator_fn,
    commit_msg,
    *,
    http_get,
    http_put,
    gh_headers,
    clear_read_cache,
    retries=3,
    timeout=10,
    sleep_fn=time.sleep,
):
    for attempt in range(retries):
        r = http_get(url, headers=gh_headers(), timeout=timeout)
        if getattr(r, "status_code", 200) == 404:
            sha, items = None, []  # file di stato non ancora creato
        else:
            r.raise_for_status()
            data = r.json()
            sha = data["sha"]
            items = json.loads(_decode_github_contents_payload(data, http_get=http_get, gh_headers=gh_headers))
        result, changed = mutator_fn(items)
        if not changed:
            return result
        encoded = base64.b64encode(
            json.dumps(items, indent=2, ensure_ascii=False).encode("utf-8")
        ).decode("utf-8")
        put_r = http_put(
            url,
            headers=gh_headers(),
            json={"message": commit_msg, "content": encoded, "branch": "main", **({"sha": sha} if sha else {})},
            timeout=timeout,
        )
        if put_r.status_code == 409:
            if attempt < retries - 1:
                sleep_fn(0.6 * (attempt + 1))
                continue
            break
        put_r.raise_for_status()
        clear_read_cache()
        return result
    raise RuntimeError(f"Conflitto persistente su GitHub dopo {retries} tentativi.")
