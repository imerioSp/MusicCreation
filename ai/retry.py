"""Helper condivisi per il retry delle chiamate verso API/AI.

Molti moduli del repo ripetevano lo stesso ciclo di retry (tentativi, backoff,
messaggio finale). Questo modulo centralizza la logica lasciando ai chiamanti
la personalizzazione di logging e messaggio d'errore.
"""
import time

DEFAULT_DELAYS = (5, 15, 30)


def call_with_retry(
    fn,
    retries=3,
    delays=DEFAULT_DELAYS,
    on_error=None,
    on_retry=None,
    error_message=None,
):
    """Esegue ``fn`` fino a ``retries`` volte applicando il backoff.

    - ``on_error(attempt, retries, exc)`` viene chiamato a ogni errore.
    - ``on_retry(attempt, retries, wait, exc)`` solo prima di un nuovo tentativo.
    - ``error_message`` può essere una stringa con i placeholder ``{retries}`` e
      ``{error}`` oppure un callable che riceve l'ultima eccezione.
    """
    last_err = None
    for attempt in range(retries):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 - il chiamante decide il messaggio
            last_err = exc
            if on_error is not None:
                on_error(attempt, retries, exc)
            if attempt < retries - 1:
                wait = delays[min(attempt, len(delays) - 1)]
                if on_retry is not None:
                    on_retry(attempt, retries, wait, exc)
                time.sleep(wait)

    if callable(error_message):
        message = error_message(last_err)
    elif error_message is not None:
        message = error_message.format(retries=retries, error=last_err)
    else:
        message = f"Operazione fallita dopo {retries} tentativi: {last_err}"
    raise RuntimeError(message) from last_err
