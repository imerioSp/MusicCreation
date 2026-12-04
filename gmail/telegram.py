"""Utility per la formattazione e suddivisione dei messaggi Telegram.

Modulo intenzionale del package ``gmail``: centralizza sanitizzazione HTML e
chunking usati dai flussi Gmail/Telegram. Non è un duplicato da eliminare;
mantenerlo separato evita dipendenze circolari e facilita il riuso.
"""
import re


def sanitize_telegram_html(text):
    """Pulisce i tag HTML non supportati da Telegram preservando <b>, <i>, <code> e <a href>."""
    s = re.sub(r"<br\s*/?>", "\n", str(text or ""), flags=re.IGNORECASE)
    s = re.sub(r"</?(?:p|div|ul|ol|li|h[1-6])[^>]*>", "\n", s, flags=re.IGNORECASE)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def handle_drivesocial_command(update=None, context=None):
    """Gestisce il comando /drivesocial di Telegram.

    Verifica e pubblica i contenuti social, inclusi i video YouTube,
    dandone priorità ai file di tipo traduzioni.
    """
    try:
        from drive_social_apply import run_drive_social_apply
        result = run_drive_social_apply(prioritize_translations=True, include_youtube=True)
        return result
    except Exception as e:
        return f"Errore durante l'esecuzione di /drivesocial: {e}"


def split_telegram_chunks(text, max_len=3900):
    """Divide il testo rispettando i ritorni a capo per non spezzare tag HTML."""
    if len(text) <= max_len:
        return [text]
    chunks, current = [], []
    cur_len = 0
    for line in text.splitlines(keepends=True):
        if cur_len + len(line) > max_len and current:
            chunks.append("".join(current))
            current, cur_len = [], 0
        if len(line) > max_len:
            for i in range(0, len(line), max_len):
                chunks.append(line[i:i + max_len])
        else:
            current.append(line)
            cur_len += len(line)
    if current:
        chunks.append("".join(current))
    return chunks
