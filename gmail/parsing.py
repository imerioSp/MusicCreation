"""Utility di parsing per le email Gmail (senza I/O di rete)."""
import base64
import html
import json
import re
import urllib.parse


def parse_json_text(text, expect_array=False):
    """Estrae JSON da una risposta AI, tollerando code fence e testo attorno."""
    cleaned = str(text or "").strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pattern = r"\[.*\]" if expect_array else r"\{.*\}"
        match = re.search(pattern, cleaned, re.S)
        if not match:
            raise
        return json.loads(match.group(0))


def build_gmail_url(account_email, message_id):
    """Costruisce il link diretto alla mail sul web Gmail."""
    return f"https://mail.google.com/mail/?authuser={urllib.parse.quote(account_email)}#all/{message_id}"


def parse_unsubscribe_headers(headers):
    """Estrae URL/mailto e flag one-click dagli header List-Unsubscribe."""
    raw_unsub = headers.get("list-unsubscribe", "")
    raw_post = headers.get("list-unsubscribe-post", "")
    if not raw_unsub:
        return None
    urls = re.findall(r"<(https?://[^>]+)>", raw_unsub, re.IGNORECASE)
    mailtos = re.findall(r"<(mailto:[^>]+)>", raw_unsub, re.IGNORECASE)
    if not urls and not mailtos:
        return None
    return {
        "unsubscribe_url": urls[0] if urls else "",
        "unsubscribe_mailto": mailtos[0] if mailtos else "",
        "one_click": "one-click" in raw_post.lower() and bool(urls),
    }


def extract_body_and_attachments(payload):
    """Estrae testo pulito, link Spotify e allegati da un payload Gmail."""
    plain_text = ""
    html_text = ""
    html_spotify_links = []
    attachments = []

    def walk(part):
        nonlocal plain_text, html_text
        mime = part.get("mimeType", "")
        filename = part.get("filename", "")
        body = part.get("body", {})
        if filename and body.get("attachmentId"):
            attachments.append({
                "filename": filename,
                "attachment_id": body["attachmentId"],
                "mime_type": mime,
            })
        elif mime == "text/plain" and body.get("data") and not plain_text:
            plain_text = base64.urlsafe_b64decode(body["data"]).decode("utf-8", errors="ignore")
        elif mime == "text/html" and body.get("data"):
            raw_html = base64.urlsafe_b64decode(body["data"]).decode("utf-8", errors="ignore")
            for href in re.findall(r'href=["\'](https?://[^"\']+)["\']', raw_html, flags=re.IGNORECASE):
                u = html.unescape(href).strip()
                parsed = urllib.parse.urlparse(u)
                if (
                    parsed.scheme in {"http", "https"}
                    and parsed.hostname == "open.spotify.com"
                    and u not in html_spotify_links
                ):
                    html_spotify_links.append(u)
            if not html_text:
                cleaned_h = re.sub(r"</?(?:br|p|div|li|tr|h[1-6])[^>]*>", "\n", raw_html, flags=re.IGNORECASE)
                html_text = re.sub(r"<[^>]+>", " ", cleaned_h)
        for sub in part.get("parts", []):
            walk(sub)

    walk(payload)
    body_text = plain_text or html_text
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in body_text.splitlines()]
    clean_body = "\n".join(ln for ln in lines if ln)
    missing_links = [u for u in html_spotify_links if u not in clean_body]
    if missing_links:
        clean_body = f"{clean_body}\n" + "\n".join(missing_links)
    return clean_body.strip(), attachments


def collect_unsubscribe_candidates(all_emails, pending_unsubs):
    """Raccoglie mittenti con List-Unsubscribe non ancora gestiti."""
    decided = {
        (
            str(u.get("account") or "").strip().lower(),
            str(u.get("sender_email") or "").strip().lower(),
        )
        for u in pending_unsubs
        if u.get("status") in ("pending", "approved", "unsubscribed", "manual_link_sent", "kept")
    }
    candidates = {}
    for e in all_emails:
        uinfo = e.get("unsubscribe_info")
        account = e.get("account", "")
        sender_email = e.get("sender_email", "")
        if not uinfo or not sender_email or not account:
            continue
        # Normalizza chiave e confronto: mittenti con case/spazi diversi non devono
        # generare candidati duplicati rispetto a quelli già decisi.
        key = (str(account).strip().lower(), str(sender_email).strip().lower())
        if key in decided:
            continue
        if key not in candidates:
            candidates[key] = {
                "account": account,
                "sender_email": sender_email,
                "sender_name": e.get("sender_name") or sender_email,
                "sample_subject": e.get("subject", "")[:120],
                "count_24h": 1,
                **uinfo,
            }
        else:
            candidates[key]["count_24h"] += 1
    return list(candidates.values())


def find_pdf_for_billing_item(item, all_emails):
    """Trova l'email con allegato PDF più pertinente per una voce billing."""
    acc = str(item.get("account", "")).strip().lower()
    service_tokens = [
        t for t in re.findall(r"[a-z0-9]{3,}", str(item.get("service", "")).lower())
        if t not in ("fattura", "bolletta", "linea", "fissa", "abbonamento", "ricevuta", "mensile", "annuale")
    ]
    best = None
    best_score = -1

    for e in all_emails:
        if acc and str(e.get("account") or "").strip().lower() != acc:
            continue
        pdfs = [
            a for a in (e.get("attachments") or [])
            if str(a.get("filename") or "").lower().endswith(".pdf")
            or str(a.get("mime_type") or "").lower() == "application/pdf"
        ]
        if not pdfs:
            continue

        haystack = f"{e.get('from', '')} {e.get('subject', '')} {pdfs[0].get('filename', '')}".lower()
        score = sum(2 for tok in service_tokens if tok in haystack)
        if any(k in haystack for k in ("fattur", "bollett", "invoice", "receipt", "scadenz")):
            score += 1
        if score > best_score:
            best_score = score
            best = (e, pdfs[0])

    return best if best_score >= 1 else None
