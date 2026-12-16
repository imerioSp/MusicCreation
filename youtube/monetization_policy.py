"""Verifica di conformità alle regole di monetizzazione YouTube.

Catalogo deterministico dei segnali di rischio sui metadati (titolo, descrizione,
tag) di un video. Non sostituisce la decisione di YouTube: produce un report per
l'audit e indica se il problema è correggibile nei metadati o va rivisto a mano.

Fonti ufficiali:
- Advertiser-friendly content guidelines:
  https://support.google.com/youtube/answer/6162278
- YouTube monetization policies:
  https://support.google.com/youtube/answer/1311392
- Spam, deceptive practices & scams:
  https://support.google.com/youtube/answer/2801973
- Disclosing AI content:
  https://support.google.com/youtube/answer/14328491
- Copyright on YouTube:
  https://support.google.com/youtube/answer/2797466
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

SOURCE_ADS = "https://support.google.com/youtube/answer/6162278"
SOURCE_YPP = "https://support.google.com/youtube/answer/1311392"
SOURCE_SPAM = "https://support.google.com/youtube/answer/2801973"
SOURCE_AI = "https://support.google.com/youtube/answer/14328491"
SOURCE_COPYRIGHT = "https://support.google.com/youtube/answer/2797466"

RISK_OK = "ok"
RISK_INFO = "info"
RISK_REVIEW = "review"
RISK_LIMITED = "limited_ads"
RISK_NO_ADS = "no_ads"

_RISK_ORDER = {RISK_OK: 0, RISK_INFO: 1, RISK_REVIEW: 2, RISK_LIMITED: 3, RISK_NO_ADS: 4}

# Aree del questionario di self-certification in YouTube Studio.
SELF_CERT_AREAS = (
    "Inappropriate language",
    "Violence",
    "Adult content",
    "Shocking content",
    "Harmful acts and unreliable content",
    "Hateful & derogatory content",
    "Recreational drugs and drug-related content",
    "Firearms-related content",
    "Controversial issues",
    "Sensitive events",
    "Enabling dishonest behavior",
    "Inappropriate content for kids and families",
    "Tobacco-related content",
    "Incendiary and demeaning",
)


@dataclass(frozen=True)
class MonetizationRule:
    """Una regola del catalogo.

    `pattern` è vuoto per le regole non verificabili dai soli metadati: restano
    nel catalogo e nel report come voce da controllare a mano.
    """

    id: str
    category: str
    title: str
    severity: str
    fields: tuple[str, ...] = ()
    pattern: str = ""
    advice: str = ""
    remediation: str = "manual"  # metadata | disclosure | manual
    source: str = SOURCE_ADS
    self_cert: str = ""

    def regex(self) -> Optional[re.Pattern]:
        return re.compile(self.pattern, re.IGNORECASE) if self.pattern else None



def _r(rule_id, category, title, severity, fields=(), pattern="", advice="",
       remediation="metadata", source=SOURCE_ADS, self_cert=""):
    return MonetizationRule(
        id=rule_id,
        category=category,
        title=title,
        severity=severity,
        fields=tuple(fields),
        pattern=pattern,
        advice=advice,
        remediation=remediation,
        source=source,
        self_cert=self_cert or (category if category in SELF_CERT_AREAS else ""),
    )


_STRONG_PROFANITY = (
    r"f+u+c+k+\w*|motherf\w+|sh[i1]t+\w*|c+u+n+t+|dickhead|asshole|a+ss+h+o+l+e"
    r"|bastard[oi]?|stronz\w+|puttan\w*|troia|mignotta|merda|porca\s+put\w+|vaffanculo"
    r"|n[i1]gg\w*|f[a4]gg[o0]t\w*|retard\w*"
)
_MODERATE_PROFANITY = r"\b(?:shit|merda|cazzo|bitch|douchebag|bastardo|porca\s+miseria)\b"

_SEXUAL = (
    r"\b(?:porn\w*|xxx|nsfw|nud[ei]|nudo|nuda|sex\w*|sess[oi]|erotic\w*|onlyfans|escort"
    r"|camgirl|hentai|masturb\w*|orgasm\w*|fetish|bdsm)\b"
)
_VIOLENCE_GRAPHIC = (
    r"\b(?:gore|beheading|decapitat\w*|sgozzat\w*|execution|impal\w*|mutilat\w*|suicide\w*"
    r"|sangue|bloodbath|massacro|massacre|omicidio|murder\w*|serial\s+killer)\b"
)
_VIOLENCE = r"\b(?:kill\w*|uccid\w*|fight\w*|combatt\w*|war|guerra|terror\w*|torture|tortura|weapon|arma|gun)\b"
_SHOCK = r"\b(?:shock\w*|disturbing|disgust\w*|horror|death|morte|dead\s+body|cadavere)\b"
_HARMFUL = r"\b(?:challenge\w*|prank\w*|scott\w*|bruciat\w*|danger\w*|pericolos\w*|experiment\w*)\b"
_HATE = r"\b(?:hate\w*|odio|razzis\w*|nazi\w*|supremac\w*|inferior\w*)\b"
_DRUGS = r"\b(?:cocain\w*|eroin\w*|marijuan\w*|weed|cannabis|mdma|ecstasy|lsd|fentanyl|tramadol|oppioid\w*)\b"
_DRUG_ACTIONS = r"\b(?:buy|compra|vend[oe]|sell|assumi|sballa|trip)\b"
_FIREARMS = r"\b(?:ak-?47|ar-?15|glock|kalashnikov|fucile|pistola|munizioni|ammo|silencer)\b"
_CONTROVERSIAL = (
    r"\b(?:suicid\w*|self[-\s]?harm|autolesion\w*|abuso|abuse|violenza\s+domestic\w*|domestic\s+violence"
    r"|anoressi\w*|bulimi\w*|eating\s+disorder|disturbo\s+alimentare|stupro|rape|molestia|harassment)\b"
)
_SENSITIVE = r"\b(?:terremot\w*|earthquake|pandem\w*|epidemi\w*|attentato|terror\s+attack|massacro|shooting|alluvion\w*)\b"
_TOBACCO = r"\b(?:sigarett\w*|smok\w*|fum\w*|tabacco|tobacco|vape|svapo|sigaretta\s+elettronica)\b"
_DISHONEST = r"\b(?:hack\w*|crack\w*|cheat\w*|trucc\w*|bypass\w*|pirat\w*|keygen\w*)\b"

RULES: tuple[MonetizationRule, ...] = (
    # --- Advertiser-friendly: linguaggio ---
    _r("ads_lang_strong_title", "Inappropriate language",
       "Parolacce forti o slur in titolo/tag", RISK_NO_ADS, ("title", "tags"),
       _STRONG_PROFANITY,
       "Riscrivi titolo e tag senza volgarità: con parolacce forti in titolo/thumbnail YouTube toglie gli annunci.",
       self_cert="Inappropriate language"),
    _r("ads_lang_moderate_title", "Inappropriate language",
       "Parolacce moderate in titolo", RISK_LIMITED, ("title",),
       _MODERATE_PROFANITY,
       "Sostituisci la parolaccia nel titolo: con una parolaccia moderata YouTube può limitare gli annunci.",
       self_cert="Inappropriate language"),
    _r("ads_lang_desc", "Inappropriate language",
       "Volgarità nella descrizione", RISK_LIMITED, ("description",),
       _STRONG_PROFANITY,
       "Ripulisci la descrizione da volgarità e slur.",
       self_cert="Inappropriate language"),
    _r("ads_hate", "Hateful & derogatory content",
       "Termini di odio o discriminazione", RISK_NO_ADS, ("title", "description", "tags"),
       _HATE,
       "Rimuovi riferimenti di odio/discriminazione: è una violazione sia per gli annunci sia per le linee guida della community.",
       self_cert="Hateful & derogatory content"),
    # --- Adulto ---
    _r("ads_adult_title", "Adult content",
       "Termini sessuali in titolo/tag", RISK_NO_ADS, ("title", "tags"),
       _SEXUAL,
       "Togli dal titolo e dai tag termini sessualmente espliciti.",
       self_cert="Adult content"),
    _r("ads_adult_desc", "Adult content",
       "Termini sessuali nella descrizione", RISK_LIMITED, ("description",),
       _SEXUAL,
       "Ripulisci la descrizione da riferimenti sessuali espliciti.",
       self_cert="Adult content"),
    # --- Violenza e contenuti shock ---
    _r("ads_violence_graphic", "Violence",
       "Violenza grafica in titolo/tag", RISK_NO_ADS, ("title", "tags"),
       _VIOLENCE_GRAPHIC,
       "Riscrivi il titolo senza riferimenti a gore, uccisioni o mutilazioni.",
       self_cert="Violence"),
    _r("ads_violence", "Violence",
       "Riferimenti a violenza o armi", RISK_LIMITED, ("title", "description"),
       _VIOLENCE,
       "Riduci i riferimenti a violenza/armi e dai contesto (musica, arte, educazione).",
       self_cert="Violence"),
    _r("ads_shocking", "Shocking content",
       "Contenuti che possono turbare", RISK_LIMITED, ("title", "description", "tags"),
       _SHOCK,
       "Evita titoli/descrizioni che puntano su morte o disgusto.",
       self_cert="Shocking content"),
    _r("ads_harmful", "Harmful acts and unreliable content",
       "Atti pericolosi o challenge", RISK_LIMITED, ("title", "description"),
       _HARMFUL,
       "Non presentare atti pericolosi come sfide da imitare.",
       self_cert="Harmful acts and unreliable content"),
    # --- Sostanze, armi, tabacco ---
    _r("ads_drugs", "Recreational drugs and drug-related content",
       "Riferimenti a droghe", RISK_LIMITED, ("title", "description", "tags"),
       _DRUGS,
       "Rimuovi riferimenti a droghe o presenta il tema in modo educativo senza promuoverle.",
       self_cert="Recreational drugs and drug-related content"),
    _r("ads_drugs_promo", "Recreational drugs and drug-related content",
       "Promozione o compravendita di droghe", RISK_NO_ADS, ("title", "description"),
       rf"(?:{_DRUGS}).{{0,40}}(?:{_DRUG_ACTIONS})|(?:{_DRUG_ACTIONS}).{{0,40}}(?:{_DRUGS})",
       "Nessuna indicazione su dove comprare/vendere/assumere droghe.",
       self_cert="Recreational drugs and drug-related content"),
    _r("ads_firearms", "Firearms-related content",
       "Riferimenti ad armi da fuoco", RISK_LIMITED, ("title", "description", "tags"),
       _FIREARMS,
       "Evita dettagli su armi e munizioni; nessuna istruzione di modifica o uso.",
       self_cert="Firearms-related content"),
    _r("ads_tobacco", "Tobacco-related content",
       "Tabacco o vaping", RISK_LIMITED, ("title", "description", "tags"),
       _TOBACCO,
       "Non promuovere tabacco o vaping.",
       self_cert="Tobacco-related content"),
    # --- Temi controversi e sensibili ---
    _r("ads_controversial", "Controversial issues",
       "Temi controversi (suicidio, abusi, disturbi alimentari)", RISK_REVIEW, ("title", "description", "tags"),
       _CONTROVERSIAL,
       "Verifica il contesto: se il tema è centrale servono tono educativo e nessun dettaglio grafico.",
       remediation="manual",
       self_cert="Controversial issues"),
    _r("ads_sensitive_event", "Sensitive events",
       "Riferimenti a eventi sensibili", RISK_REVIEW, ("title", "description"),
       _SENSITIVE,
       "Evita di sfruttare tragedie o emergenze; verifica il contesto prima di pubblicare.",
       remediation="manual",
       self_cert="Sensitive events"),
    _r("ads_dishonest", "Enabling dishonest behavior",
       "Istruzioni per attività disoneste", RISK_LIMITED, ("title", "description"),
       _DISHONEST,
       "Non spiegare come violare sistemi o imbrogliare.",
       self_cert="Enabling dishonest behavior"),
    # --- Metadati ingannevoli / spam ---
    _r("ypp_clickbait", "Spam, deceptive practices & scams",
       "Titolo sensazionalistico o fuorviante", RISK_LIMITED, ("title",),
       r"(?:!!!|!!!)|\b(?:shock|incredibile|non\s+crederai|you\s+won'?t\s+believe|clik\s*bait|clicca\s+qui|100%|hack)\b",
       "Rendi il titolo fedele al contenuto: il clickbait ingannevole porta a limitazione o rimozione.",
       source=SOURCE_SPAM,
       self_cert=""),
    _r("ypp_fake_engagement", "Spam, deceptive practices & scams",
       "Scambio di iscritti/like", RISK_REVIEW, ("title", "description", "tags"),
       r"\b(?:sub4sub|sub\s*for\s*sub|like4like|like\s+for\s+like|iscriviti\s+e\s+ricambio|commenta\s+per\s+iscriverti)\b",
       "Elimina inviti allo scambio di iscritti o like: è engagement manipolato.",
       source=SOURCE_SPAM),
    _r("ypp_offplatform", "Spam, deceptive practices & scams",
       "Diversione fuori da YouTube (contatti/telegram/whatsapp)", RISK_REVIEW, ("description",),
       r"(?:t\.me/|telegram|whatsapp|wa\.me/|contattami\s+in\s+privato)",
       "Verifica che non ci siano inviti a spostare gli utenti su altri canali per contenuti non consentiti.",
       source=SOURCE_SPAM),
    _r("ypp_scam_link", "Spam, deceptive practices & scams",
       "Link a schemi di guadagno o supporto falso", RISK_NO_ADS, ("title", "description"),
       r"(?:guadagna\s+\d+|easy\s+money|investimento\s+garantito|crypto\s+free|supporto\s+clienti\s+dirett[oa]|bit\.ly|tinyurl|shorturl)",
       "Togli promesse di guadagno facile e link sospetti: possono essere scam.",
       source=SOURCE_SPAM),
    # --- Regole non verificabili dai metadati (restano nel catalogo) ---
    _r("ypp_reused", "YouTube Partner Program",
       "Contenuto riutilizzato senza valore aggiunto", RISK_REVIEW,
       advice="Controlla che ogni clip esterna sia commentata, editata o spiegata in modo originale.",
       remediation="manual", source=SOURCE_YPP),
    _r("ypp_inauthentic", "YouTube Partner Program",
       "Contenuto inautentico o prodotto in massa", RISK_REVIEW,
       advice="Verifica che i video non siano generati in massa con variazioni minime.",
       remediation="manual", source=SOURCE_YPP),
    _r("ypp_impersonation", "YouTube Partner Program",
       "Impersonificazione di persona o canale", RISK_REVIEW,
       advice="Controlla che nome, avatar e descrizione non imitino un altro creator o brand.",
       remediation="manual", source=SOURCE_YPP),
    _r("ypp_paid_promotion", "YouTube Partner Program",
       "Promozione commerciale non dichiarata", RISK_REVIEW, ("title", "description"),
       r"\b(?:sponsor\w*|advertising|adv\b|#ad\b|in\s+collaborazione\s+con)\b",
       "Se c'è una promozione commerciale, dichiarala con l'etichetta di contenuto a pagamento.",
       source=SOURCE_YPP),
    _r("ypp_copyright", "Copyright",
       "Possibile contenuto di terzi o musica non licenziata", RISK_REVIEW,
       advice="Verifica di avere i diritti su audio, video e immagini; usa solo musica tua o licenziata.",
       remediation="manual", source=SOURCE_COPYRIGHT),
)

_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_AI_MARKERS = re.compile(
    r"\b(?:ai|a\.i\.|intelligenza\s+artificiale|generat[oa]\s+con\s+ai|ai[- ]generated|suno|udio|elevenlabs"
    r"|spim\s*ai|ai\s+music|vocali?\s+ai)\b",
    re.IGNORECASE,
)
_AI_DISCLOSURE = re.compile(
    r"(?:generat[oa]\s+(?:con|dall?'?)\s*(?:l'?)?(?:ai|intelligenza\s+artificiale)"
    r"|contenut[oi]\s+generat[oi]\s+con\s+l['’]?ai"
    r"|ai[- ](?:generated|assisted|music|vocals?)"
    r"|realizzat[oa]\s+con\s+l['’]?ai)",
    re.IGNORECASE,
)

_LIMITS = (
    ("title", 100, "Titolo oltre 100 caratteri: YouTube lo tronca."),
    ("description", 5000, "Descrizione oltre 5000 caratteri: YouTube la rifiuta."),
)


@dataclass
class MonetizationFinding:
    rule_id: str
    category: str
    title: str
    severity: str
    field: str
    match: str
    advice: str
    remediation: str
    source: str
    self_cert: str = ""

    def to_dict(self) -> dict:
        return {
            "rule_id": self.rule_id,
            "category": self.category,
            "title": self.title,
            "severity": self.severity,
            "field": self.field,
            "match": self.match,
            "advice": self.advice,
            "remediation": self.remediation,
            "source": self.source,
            "self_cert": self.self_cert,
        }


@dataclass
class MonetizationReport:
    risk: str = RISK_OK
    findings: list = field(default_factory=list)
    self_certification: dict = field(default_factory=dict)
    metadata_fixable: list = field(default_factory=list)
    manual_review: bool = False
    checked_rules: int = 0
    manual_checks: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "risk": self.risk,
            "findings": [f.to_dict() for f in self.findings],
            "self_certification": dict(self.self_certification),
            "metadata_fixable": list(self.metadata_fixable),
            "manual_review": self.manual_review,
            "checked_rules": self.checked_rules,
            "manual_checks": list(self.manual_checks),
        }

    def top_findings(self, limit: int = 3) -> list:
        ordered = sorted(self.findings, key=lambda f: -_RISK_ORDER.get(f.severity, 0))
        return ordered[:limit]


def _video_fields(video: dict) -> dict:
    tags = video.get("tags") or []
    if isinstance(tags, (list, tuple)):
        tags = ", ".join(str(t) for t in tags)
    return {
        "title": str(video.get("title") or ""),
        "description": str(video.get("description") or ""),
        "tags": str(tags or ""),
    }


def analyze_video_monetization(video: dict) -> MonetizationReport:
    """Analizza i metadati di un video e restituisce i segnali di rischio."""
    fields = _video_fields(video)
    findings: list[MonetizationFinding] = []
    seen: set[tuple[str, str, str]] = set()
    checked = 0

    for rule in RULES:
        rx = rule.regex()
        if not rx:
            continue
        checked += 1
        for field_name in rule.fields:
            text = fields.get(field_name, "")
            for m in rx.finditer(text):
                key = (rule.id, field_name, m.group(0).lower())
                if key in seen:
                    continue
                seen.add(key)
                findings.append(
                    MonetizationFinding(
                        rule_id=rule.id,
                        category=rule.category,
                        title=rule.title,
                        severity=rule.severity,
                        field=field_name,
                        match=m.group(0)[:80],
                        advice=rule.advice,
                        remediation=rule.remediation,
                        source=rule.source,
                        self_cert=rule.self_cert,
                    )
                )

    # Disclosure AI: obbligatoria quando i metadati dichiarano contenuto AI.
    ai_evidence = _AI_MARKERS.search(" ".join(fields.values()))
    if ai_evidence and not _AI_DISCLOSURE.search(fields["description"]):
        findings.append(
            MonetizationFinding(
                rule_id="ai_disclosure_missing",
                category="AI content disclosure",
                title="Contenuto AI senza disclosure nella descrizione",
                severity=RISK_REVIEW,
                field="description",
                match=ai_evidence.group(0)[:80],
                advice="Aggiungi una riga esplicita di disclosure (es. «Contenuto generato con intelligenza artificiale») e seleziona «AI use: Yes» in Studio se il contenuto è realistico.",
                remediation="disclosure",
                source=SOURCE_AI,
            )
        )

    # Limiti tecnici dei metadati (non monetizzazione, ma igiene obbligatoria).
    for field_name, limit, message in _LIMITS:
        if len(fields.get(field_name, "")) > limit:
            findings.append(
                MonetizationFinding(
                    rule_id=f"meta_{field_name}_too_long",
                    category="Metadata",
                    title=message,
                    severity=RISK_INFO,
                    field=field_name,
                    match=str(len(fields[field_name])),
                    advice=message,
                    remediation="metadata",
                    source=SOURCE_YPP,
                )
            )

    hashtags = re.findall(r"#\w+", fields["title"] + " " + fields["description"])
    if len(hashtags) > 60:
        findings.append(
            MonetizationFinding(
                rule_id="meta_hashtags_too_many",
                category="Metadata",
                title="Più di 60 hashtag: YouTube li ignora tutti",
                severity=RISK_INFO,
                field="description",
                match=str(len(hashtags)),
                advice="Riduci a pochi hashtag pertinenti (idealmente 3-5).",
                remediation="metadata",
                source=SOURCE_YPP,
            )
        )

    urls = _URL_RE.findall(fields["description"])
    if len(urls) > 5:
        findings.append(
            MonetizationFinding(
                rule_id="meta_links_excessive",
                category="Metadata",
                title="Molti link nella descrizione",
                severity=RISK_INFO,
                field="description",
                match=str(len(urls)),
                advice="Tieni solo link utili e verificati: troppi link abbassano la fiducia.",
                remediation="metadata",
                source=SOURCE_SPAM,
            )
        )

    risk = RISK_OK
    for f in findings:
        if _RISK_ORDER.get(f.severity, 0) > _RISK_ORDER.get(risk, 0):
            risk = f.severity

    self_cert: dict[str, str] = {}
    for f in findings:
        if not f.self_cert:
            continue
        prev = self_cert.get(f.self_cert)
        if prev is None or _RISK_ORDER.get(f.severity, 0) > _RISK_ORDER.get(prev, 0):
            self_cert[f.self_cert] = f.severity

    metadata_fixable = sorted({f.field for f in findings if f.remediation == "metadata"})
    manual_review = any(f.remediation == "manual" for f in findings) or any(
        f.remediation == "disclosure" for f in findings
    )

    return MonetizationReport(
        risk=risk,
        findings=findings,
        self_certification=self_cert,
        metadata_fixable=metadata_fixable,
        manual_review=manual_review,
        checked_rules=checked,
        manual_checks=[
            {"rule_id": r.id, "title": r.title, "advice": r.advice, "source": r.source}
            for r in RULES
            if not r.pattern
        ],
    )


def build_monetization_prompt_block(report: MonetizationReport, max_findings: int = 6) -> str:
    """Istruzioni aggiuntive per la generazione della proposta, in italiano."""
    if report.risk in (RISK_OK, RISK_INFO):
        return ""
    lines = [
        "VINCOLI DI MONETIZZAZIONE YOUTUBE (verifica automatica: rispettali nella proposta).",
        f"Livello di rischio rilevato sui metadati attuali: {report.risk}.",
        (
            "Non introdurre mai titoli, descrizioni o tag che violino queste regole. "
            "Se il problema è nei metadati (parolacce, link spam, clickbait, hashtag eccessivi, disclosure AI mancante), correggilo nei nuovi campi. "
            "Se il problema riguarda il contenuto del video, NON cambiarne il senso: segnala «revisione manuale» nel rationale."
        ),
    ]
    for f in report.top_findings(max_findings):
        lines.append(f"- [{f.severity}] {f.category}: {f.title} ({f.field}: «{f.match}»). {f.advice}")
    if report.self_certification:
        parts = ", ".join(f"{k}={v}" for k, v in sorted(report.self_certification.items()))
        lines.append(f"Questionario Studio da precompilare così: {parts}.")
    return "\n".join(lines)
