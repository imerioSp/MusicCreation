"""Pure/stateless helpers extracted from webhook.py for testability and reuse."""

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
    return "ItPhonk" if "itphonk" in raw else "spim ai project"


def is_translation_idea(idea):
    channel = str(idea.get("channel") or "").lower()
    return "traduz" in channel or "translat" in channel


def gh_get_json_content(url, http_get, gh_headers, timeout=10):
    r = http_get(url, headers=gh_headers(), timeout=timeout)
    r.raise_for_status()
    return json.loads(base64.b64decode(r.json()["content"]).decode("utf-8"))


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
        r.raise_for_status()
        data = r.json()
        sha = data["sha"]
        items = json.loads(base64.b64decode(data["content"]).decode("utf-8"))
        result, changed = mutator_fn(items)
        if not changed:
            return result
        encoded = base64.b64encode(
            json.dumps(items, indent=2, ensure_ascii=False).encode("utf-8")
        ).decode("utf-8")
        put_r = http_put(
            url,
            headers=gh_headers(),
            json={"message": commit_msg, "content": encoded, "sha": sha, "branch": "main"},
            timeout=timeout,
        )
        if put_r.status_code == 409 and attempt < retries - 1:
            sleep_fn(0.6 * (attempt + 1))
            continue
        put_r.raise_for_status()
        clear_read_cache()
        return result
    raise RuntimeError("Conflitto persistente su GitHub dopo 3 tentativi.")
