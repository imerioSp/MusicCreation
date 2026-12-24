"""Tracciamento degli abbonamenti, importi e rinnovi."""

import calendar
import datetime
import html
import re
import time

try:
    from babel.core import UnknownLocaleError
    from babel.numbers import NumberFormatError, parse_decimal
    BABEL_AVAILABLE = True
except ImportError:  # pragma: no cover - dipendenza opzionale
    UnknownLocaleError = LookupError
    NumberFormatError = ValueError
    parse_decimal = None
    BABEL_AVAILABLE = False

NON_SUBSCRIPTION_KEYWORDS = (
    "estratto conto",
    "domiciliazione bancaria",
    "addebito diretto",
    "notifica bonifico",
)

ANOMALY_MIN_ABS_EUR = 0.50
ANOMALY_MIN_PCT = 5.0


def add_months(d, months):
    month = d.month - 1 + months
    year = d.year + month // 12
    month = month % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return datetime.date(year, month, day)


def _detect_amount_locale(s):
    if "," in s and "." in s:
        # L'ultimo separatore e' quello decimale: "1.234,56" (it) vs "1,234.56" (en).
        return "it_IT" if s.rfind(",") > s.rfind(".") else "en_US"
    if "," in s:
        if s.count(",") > 1 or len(s) - s.rfind(",") - 1 == 3:
            return "en_US"
        return "it_IT"
    if s.count(".") > 1:
        return "it_IT"
    return "en_US"


def _parse_amount_eur_heuristic(s):
    if "," in s and "." in s:
        # L'ultimo separatore e' quello decimale: "1.234,56" e "1,234.56" valgono entrambi 1234.56.
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        if s.count(",") > 1 or len(s) - s.rfind(",") - 1 == 3:
            s = s.replace(",", "")
        else:
            s = s.replace(",", ".")
    elif s.count(".") > 1:
        s = s.replace(".", "")
    try:
        return round(float(s), 2)
    except (ValueError, OverflowError):
        m = re.search(r"(\d+(?:\.\d{1,2})?)", s)
        return round(float(m.group(1)), 2) if m else 0.0


def parse_amount_eur(val, locale=None):
    if isinstance(val, bool):
        return 0.0
    if isinstance(val, (int, float)):
        return round(float(val), 2)
    s = re.sub(r"[^\d,.\-]", "", str(val or "").strip())
    if not re.search(r"\d", s):
        return 0.0
    if BABEL_AVAILABLE and parse_decimal is not None:
        try:
            return round(float(parse_decimal(s, locale=locale or _detect_amount_locale(s))), 2)
        except (NumberFormatError, UnknownLocaleError, ValueError, ArithmeticError, TypeError):
            pass
    return _parse_amount_eur_heuristic(s)


def normalize_frequency(freq):
    f = str(freq or "").strip().lower()
    if any(k in f for k in ("year", "annu", "anno", "12m")):
        return "yearly"
    if any(k in f for k in ("quarter", "trimestr", "3m")):
        return "quarterly"
    if any(k in f for k in ("week", "settiman")):
        return "weekly"
    if any(k in f for k in ("month", "mensil", "mese", "30d")):
        return "monthly"
    return "one_off"


def parse_iso_date(date_str):
    if not date_str:
        return None
    m = re.search(r"(\d{4}-\d{2}-\d{2})", str(date_str))
    if not m:
        return None
    try:
        return datetime.date.fromisoformat(m.group(1))
    except ValueError:
        return None


def make_sub_key(account, service):
    slug = re.sub(r"[^a-z0-9]+", "_", f"{account}_{service}".lower()).strip("_")
    return slug[:40]


def monthly_cost_eur(sub):
    amt = float(sub.get("amount_eur") or 0.0)
    # Normalizza il valore salvato: frequenze come "Monthly"/"YEARLY" non devono
    # essere interpretate come una tantum (costo mensile 0).
    freq = normalize_frequency(sub.get("frequency", "monthly"))
    if freq == "yearly":
        return amt / 12.0
    if freq == "quarterly":
        return amt / 3.0
    if freq == "weekly":
        return amt * 4.33
    if freq == "monthly":
        return amt
    return 0.0


def compute_totals(subscriptions):
    active = [s for s in subscriptions if isinstance(s, dict) and s.get("status") == "active"]
    monthly = round(sum(monthly_cost_eur(s) for s in active), 2)
    yearly = round(monthly * 12.0, 2)
    return len(active), monthly, yearly



_SUB_STOPWORDS = {
    "auto", "linea", "fissa", "abbonamento", "fattura", "bolletta", "polizza",
    "rinnovo", "piano", "servizio", "service", "italia", "italy", "com", "it",
}


def _service_tokens(service: str) -> set[str]:
    toks = {t for t in re.findall(r"[a-z0-9]{3,}", str(service or "").lower()) if t not in _SUB_STOPWORDS}
    return toks or set(re.findall(r"[a-z0-9]{2,}", str(service or "").lower()))


def _matches_existing_subscription(existing: dict, account: str, service: str, amount: float, next_date_iso: str) -> bool:
    if str(existing.get("account", "")).strip().lower() != account:
        return False
    if existing.get("key") == make_sub_key(account, service):
        return True
    tok_a = _service_tokens(existing.get("service", ""))
    tok_b = _service_tokens(service)
    inter = tok_a & tok_b
    if not inter:
        return False
    union = tok_a | tok_b
    jaccard = len(inter) / max(1, len(union))
    if len(inter) >= 2 and jaccard >= 0.5:
        return True
    old_amt = float(existing.get("amount_eur") or 0.0)
    same_date = bool(next_date_iso and existing.get("next_renewal_date") == next_date_iso)
    same_amt = old_amt > 0 and amount > 0 and abs(old_amt - amount) <= 0.05
    if same_date and same_amt and any(len(t) >= 4 for t in inter):
        return True
    return False


def deduplicate_subscriptions(subscriptions):
    """Unisce eventuali duplicati attivi dello stesso abbonamento archiviando le copie ridondanti."""
    changed = False
    kept_active = []
    ts = int(time.time())
    for sub in subscriptions or []:
        if not isinstance(sub, dict) or sub.get("status") != "active":
            continue
        acc = str(sub.get("account", "")).strip().lower()
        svc = str(sub.get("service", "")).strip()
        amt = float(sub.get("amount_eur") or 0.0)
        nd = str(sub.get("next_renewal_date") or "")
        dup_of = next(
            (k for k in kept_active if _matches_existing_subscription(k, acc, svc, amt, nd)),
            None,
        )
        if dup_of is not None:
            if sub.get("last_alerted_for") and not dup_of.get("last_alerted_for"):
                dup_of["last_alerted_for"] = sub["last_alerted_for"]
            if amt > 0 and float(dup_of.get("amount_eur") or 0.0) <= 0:
                dup_of["amount_eur"] = amt
            sub["status"] = "archived_duplicate"
            sub["duplicate_of"] = dup_of.get("id", "")
            sub["updated_at"] = ts
            changed = True
        else:
            kept_active.append(sub)
    return changed


def cleanup_non_subscriptions(subscriptions):
    """Archivia vecchi record spurii (estratti conto / domiciliazioni generiche) per mantenere pulito lo scadenzario."""
    changed = False
    for sub in subscriptions or []:
        if not isinstance(sub, dict) or sub.get("status") != "active":
            continue
        svc = str(sub.get("service") or "").lower()
        if any(kw in svc for kw in NON_SUBSCRIPTION_KEYWORDS):
            sub["status"] = "archived_non_sub"
            sub["updated_at"] = int(time.time())
            changed = True
    return changed


def _record_amount_history(sub, amount, date_iso):
    if amount <= 0:
        return
    hist = sub.setdefault("amount_history", [])
    if not isinstance(hist, list):
        hist = []
        sub["amount_history"] = hist
    if hist and hist[-1].get("date") == date_iso and float(hist[-1].get("amount_eur", 0)) == amount:
        return
    hist.append({"date": date_iso, "amount_eur": round(float(amount), 2)})
    if len(hist) > 6:
        sub["amount_history"] = hist[-6:]


def _detect_amount_anomaly(existing, new_amount, new_freq, notes="", today_iso=""):
    """Rileva una variazione anomala di importo (>= 0.50 EUR e >= 5% oppure >= 2.00 EUR) rispetto al ciclo precedente."""
    old_amount = round(float(existing.get("amount_eur") or 0.0), 2)
    if old_amount <= 0 or new_amount <= 0:
        return None
    old_freq = normalize_frequency(existing.get("frequency", "monthly"))
    if old_freq != new_freq:
        return {
            "id": existing.get("id", ""),
            "service": existing.get("service", ""),
            "account": existing.get("account", ""),
            "kind": "frequency_change",
            "old_amount": old_amount,
            "new_amount": new_amount,
            "old_frequency": old_freq,
            "new_frequency": new_freq,
            "delta_eur": round(new_amount - old_amount, 2),
            "delta_pct": round(((new_amount - old_amount) / old_amount) * 100.0, 1),
            "notes": str(notes or existing.get("notes") or "")[:200],
            "detected_at": today_iso,
        }

    delta_eur = round(new_amount - old_amount, 2)
    abs_delta = abs(delta_eur)
    delta_pct = round((delta_eur / old_amount) * 100.0, 1)
    if abs_delta < ANOMALY_MIN_ABS_EUR or (abs(delta_pct) < ANOMALY_MIN_PCT and abs_delta < 2.0):
        return None

    return {
        "id": existing.get("id", ""),
        "service": existing.get("service", ""),
        "account": existing.get("account", ""),
        "kind": "increase" if delta_eur > 0 else "decrease",
        "old_amount": old_amount,
        "new_amount": new_amount,
        "old_frequency": old_freq,
        "new_frequency": new_freq,
        "delta_eur": delta_eur,
        "delta_pct": delta_pct,
        "notes": str(notes or existing.get("notes") or "")[:200],
        "detected_at": today_iso,
    }


def upsert_subscriptions(subscriptions, billing_items, today=None, anomalies_out=None):
    """Aggiorna o inserisce abbonamenti ricorrenti estratti dalle email, rilevando eventuali anomalie di prezzo."""
    today = today or datetime.date.today()
    today_iso = today.isoformat()
    changed = False
    ts = int(time.time())

    by_key = {s.get("key"): s for s in subscriptions if s.get("key")}

    for item in billing_items or []:
        service = str(item.get("service", "")).strip()
        if not service:
            continue
        if any(kw in service.lower() for kw in NON_SUBSCRIPTION_KEYWORDS):
            continue
        if "is_recurring" in item and item["is_recurring"] is False:
            continue

        freq = normalize_frequency(item.get("frequency"))
        is_rec = bool(item.get("is_recurring")) or freq in ("monthly", "quarterly", "yearly", "weekly")
        if not is_rec:
            continue

        account = str(item.get("account", "account1@example.com")).strip().lower()
        amount = parse_amount_eur(item.get("amount_eur", item.get("amount")))
        next_date = parse_iso_date(item.get("next_renewal_date"))

        if not next_date:
            if freq == "yearly":
                next_date = add_months(today, 12)
            elif freq == "quarterly":
                next_date = add_months(today, 3)
            elif freq == "weekly":
                next_date = today + datetime.timedelta(days=7)
            else:
                next_date = add_months(today, 1)

        key = make_sub_key(account, service)
        existing = by_key.get(key)
        if existing is None:
            existing = next(
                (
                    s for s in subscriptions
                    if isinstance(s, dict)
                    and s.get('status') == 'active'
                    and _matches_existing_subscription(s, account, service, amount, next_date.isoformat())
                ),
                None,
            )

        if existing:
            if existing.get("status") in ("cancelled", "archived_non_sub"):
                continue
            anomaly = _detect_amount_anomaly(existing, amount, freq, notes=item.get("notes", ""), today_iso=today_iso)
            if anomaly:
                existing["previous_amount_eur"] = anomaly["old_amount"]
                existing["last_delta_eur"] = anomaly["delta_eur"]
                existing["last_delta_pct"] = anomaly["delta_pct"]
                existing["last_anomaly_date"] = today_iso
                if isinstance(anomalies_out, list):
                    anomalies_out.append(anomaly)
            if amount > 0:
                existing["amount_eur"] = amount
                _record_amount_history(existing, amount, today_iso)
            existing["frequency"] = freq
            existing["next_renewal_date"] = next_date.isoformat()
            if item.get("notes"):
                existing["notes"] = str(item["notes"])[:200]
            existing["updated_at"] = ts
            changed = True
        else:
            sub_id = f"s_{ts}_{len(subscriptions) + 1}"
            rec = {
                "id": sub_id,
                "key": key,
                "status": "active",
                "account": account,
                "service": service,
                "amount_eur": amount,
                "frequency": freq,
                "next_renewal_date": next_date.isoformat(),
                "notes": str(item.get("notes", ""))[:200],
                "last_alerted_for": "",
                "amount_history": [{"date": today_iso, "amount_eur": amount}] if amount > 0 else [],
                "created_at": ts,
                "updated_at": ts,
            }
            subscriptions.append(rec)
            by_key[key] = rec
            changed = True

    return changed


def notify_price_anomalies(anomalies, send_telegram_fn):
    """Invia un alert Telegram per ogni variazione anomala di prezzo o frequenza rilevata."""
    if not anomalies or not send_telegram_fn:
        return 0
    sent = 0
    freq_it = {
        "monthly": "mensile",
        "yearly": "annuale",
        "quarterly": "trimestrale",
        "weekly": "settimanale",
    }
    for an in anomalies:
        kind = an.get("kind", "increase")
        delta = float(an.get("delta_eur") or 0.0)
        pct = float(an.get("delta_pct") or 0.0)
        freq = an.get("new_frequency", "monthly")
        mult = 12.0 if freq == "monthly" else (4.0 if freq == "quarterly" else (52.0 if freq == "weekly" else 1.0))
        yearly_impact = round(delta * mult, 2)

        if kind == "frequency_change":
            header = "🔄 <b>Cambio Piano / Frequenza Abbonamento</b>"
            diff_line = (
                f"💶 <b>Prima:</b> {an['old_amount']:.2f} € ({freq_it.get(an.get('old_frequency', ''), an.get('old_frequency', ''))})\n"
                f"💶 <b>Ora:</b> {an['new_amount']:.2f} € ({freq_it.get(freq, freq)})"
            )
        elif kind == "increase":
            header = "🚨 <b>Anomalia Abbonamento: Rincaro Rilevato!</b>"
            diff_line = (
                f"📈 <b>Variazione:</b> {an['old_amount']:.2f} € → <b>{an['new_amount']:.2f} €</b> "
                f"(<b>+{delta:.2f} €</b> / +{pct:.1f}%)\n"
                f"📆 <b>Impatto annuo stimato:</b> +{yearly_impact:.2f} €/anno"
            )
        else:
            header = "📉 <b>Variazione Abbonamento: Importo Ridotto</b>"
            diff_line = (
                f"💶 <b>Variazione:</b> {an['old_amount']:.2f} € → <b>{an['new_amount']:.2f} €</b> "
                f"(<b>{delta:.2f} €</b> / {pct:.1f}%)"
            )

        note_line = f"\n📝 <b>Note:</b> {html.escape(an['notes'])}" if an.get("notes") else ""
        msg = (
            f"{header}\n"
            f"🏷️ <b>Servizio:</b> {html.escape(an.get('service', ''))}\n"
            f"📥 <b>Account:</b> <code>{html.escape(an.get('account', ''))}</code>\n"
            f"{diff_line}{note_line}"
        )
        kb = None
        if an.get("id"):
            kb = {
                "inline_keyboard": [[
                    {"text": "✅ Mantieni attivo", "callback_data": f"sub_keep:{an['id']}"},
                    {"text": "❌ Disdetto / Archivia", "callback_data": f"sub_cancel:{an['id']}"},
                ]]
            }
        send_telegram_fn(msg, reply_markup=kb)
        sent += 1
    return sent


def advance_expired_renewals(subscriptions, today=None):
    """Avanza automaticamente al ciclo successivo gli abbonamenti attivi con scadenza già superata."""
    today = today or datetime.date.today()
    changed = False
    for sub in subscriptions:
        if not isinstance(sub, dict):
            continue
        if sub.get("status") != "active":
            continue
        dt = parse_iso_date(sub.get("next_renewal_date"))
        if not dt or dt >= today:
            continue
        freq = normalize_frequency(sub.get("frequency", "monthly"))
        while dt < today:
            if freq == "yearly":
                dt = add_months(dt, 12)
            elif freq == "quarterly":
                dt = add_months(dt, 3)
            elif freq == "weekly":
                dt = dt + datetime.timedelta(days=7)
            else:
                dt = add_months(dt, 1)
        sub["next_renewal_date"] = dt.isoformat()
        sub["last_alerted_for"] = ""
        changed = True
    return changed


def check_upcoming_renewals(subscriptions, send_telegram_fn, days_ahead=5, today=None):
    """Invia alert Telegram 0..days_ahead giorni prima del rinnovo (una volta per ciclo)."""
    today = today or datetime.date.today()
    changed = False
    active_count, tot_m, tot_y = compute_totals(subscriptions)

    freq_it = {
        "monthly": "mensile",
        "yearly": "annuale",
        "quarterly": "trimestrale",
        "weekly": "settimanale",
    }

    for sub in subscriptions:
        if not isinstance(sub, dict):
            continue
        if sub.get("status") != "active":
            continue
        dt = parse_iso_date(sub.get("next_renewal_date"))
        if not dt:
            continue
        delta = (dt - today).days
        if not (0 <= delta <= days_ahead):
            continue
        if sub.get("last_alerted_for") == dt.isoformat():
            continue

        when_txt = "OGGI" if delta == 0 else ("domani" if delta == 1 else f"tra {delta} giorni")
        amt = float(sub.get("amount_eur") or 0.0)
        amt_txt = f"{amt:.2f} €" if amt > 0 else "importo da verificare"
        freq = normalize_frequency(sub.get("frequency", "monthly"))
        note_line = f"\n📝 <b>Note:</b> {html.escape(sub['notes'])}" if sub.get("notes") else ""

        msg = (
            f"⏰ <b>Rinnovo Abbonamento in Scadenza ({when_txt})</b>\n"
            f"🏷️ <b>Servizio:</b> {html.escape(str(sub.get('service') or 'Servizio'))}\n"
            f"💶 <b>Importo:</b> {amt_txt} ({freq_it.get(freq, 'ricorrente')})\n"
            f"📅 <b>Data rinnovo:</b> <code>{dt.strftime('%d/%m/%Y')}</code>\n"
            f"📥 <b>Account:</b> <code>{html.escape(sub.get('account', ''))}</code>"
            f"{note_line}\n\n"
            f"📊 <b>Totale abbonamenti attivi ({active_count}):</b> ~{tot_m:.2f} €/mese (~{tot_y:.2f} €/anno)"
        )
        sub_id = str(sub.get("id") or "")
        kb = {
            "inline_keyboard": [[
                {"text": "✅ Mantieni attivo", "callback_data": f"sub_keep:{sub_id}"},
                {"text": "❌ Disdetto / Archivia", "callback_data": f"sub_cancel:{sub_id}"},
            ]]
        }
        send_telegram_fn(msg, reply_markup=kb)
        sub["last_alerted_for"] = dt.isoformat()
        changed = True

    return changed
