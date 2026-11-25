import calendar
import datetime
import html
import re
import time

NON_SUBSCRIPTION_KEYWORDS = (
    "estratto conto",
    "domiciliazione bancaria",
    "addebito diretto",
    "notifica bonifico",
)


def add_months(d, months):
    month = d.month - 1 + months
    year = d.year + month // 12
    month = month % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return datetime.date(year, month, day)


def parse_amount_eur(val):
    if isinstance(val, (int, float)):
        return round(float(val), 2)
    s = str(val or "").replace(",", ".")
    m = re.search(r"(\d+(?:\.\d{1,2})?)", s)
    return round(float(m.group(1)), 2) if m else 0.0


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
    freq = sub.get("frequency", "monthly")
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
    active = [s for s in subscriptions if s.get("status") == "active"]
    monthly = round(sum(monthly_cost_eur(s) for s in active), 2)
    yearly = round(monthly * 12.0, 2)
    return len(active), monthly, yearly


def upsert_subscriptions(subscriptions, billing_items, today=None):
    """Aggiorna o inserisce abbonamenti ricorrenti estratti dalle email."""
    today = today or datetime.date.today()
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

        account = str(item.get("account", "imerio91@gmail.com")).strip().lower()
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

        if existing:
            if existing.get("status") == "cancelled":
                continue
            if amount > 0:
                existing["amount_eur"] = amount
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
                "created_at": ts,
                "updated_at": ts,
            }
            subscriptions.append(rec)
            by_key[key] = rec
            changed = True

    return changed


def advance_expired_renewals(subscriptions, today=None):
    """Avanza automaticamente al ciclo successivo gli abbonamenti attivi con scadenza già superata."""
    today = today or datetime.date.today()
    changed = False
    for sub in subscriptions:
        if sub.get("status") != "active":
            continue
        dt = parse_iso_date(sub.get("next_renewal_date"))
        if not dt or dt >= today:
            continue
        freq = sub.get("frequency", "monthly")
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
        note_line = f"\n📝 <b>Note:</b> {html.escape(sub['notes'])}" if sub.get("notes") else ""

        msg = (
            f"⏰ <b>Rinnovo Abbonamento in Scadenza ({when_txt})</b>\n"
            f"🏷️ <b>Servizio:</b> {html.escape(sub['service'])}\n"
            f"💶 <b>Importo:</b> {amt_txt} ({freq_it.get(sub.get('frequency', 'monthly'), 'ricorrente')})\n"
            f"📅 <b>Data rinnovo:</b> <code>{dt.strftime('%d/%m/%Y')}</code>\n"
            f"📥 <b>Account:</b> <code>{html.escape(sub.get('account', ''))}</code>"
            f"{note_line}\n\n"
            f"📊 <b>Totale abbonamenti attivi ({active_count}):</b> ~{tot_m:.2f} €/mese (~{tot_y:.2f} €/anno)"
        )
        kb = {
            "inline_keyboard": [[
                {"text": "✅ Mantieni attivo", "callback_data": f"sub_keep:{sub['id']}"},
                {"text": "❌ Disdetto / Archivia", "callback_data": f"sub_cancel:{sub['id']}"},
            ]]
        }
        send_telegram_fn(msg, reply_markup=kb)
        sub["last_alerted_for"] = dt.isoformat()
        changed = True

    return changed
