"""Helper condivisi per il retry delle chiamate verso API/AI.

Molti moduli del repo ripetevano lo stesso ciclo di retry (tentativi, backoff,
messaggio finale). Questo modulo centralizza la logica lasciando ai chiamanti
la personalizzazione di logging e messaggio d'errore.

Comportamento:

* ``fn`` viene eseguita al massimo ``retries`` volte;
* fra un tentativo e il successivo si attende il valore corrispondente in
  ``delays``: quando i tentativi superano la lunghezza della sequenza viene
  riusato l'ultimo ritardo disponibile (backoff progressivo e limitato, per non
  sovraccaricare le API esterne);
* ``on_error(attempt, retries, exc)`` viene invocato a ogni eccezione;
* ``on_retry(attempt, retries, wait, exc)`` viene invocato solo se seguira'
  un altro tentativo;
* esauriti i tentativi viene sollevata una ``RuntimeError`` con il messaggio
  costruito da ``error_message`` (stringa formattabile con ``{retries}`` e
  ``{error}`` oppure callable che riceve l'ultima eccezione).

Il modulo non effettua chiamate di rete: esegue solo la funzione ricevuta,
quindi resta testabile a 0 token AI tramite mock/fixture, senza chiamate reali
verso LLM o GitHub e senza esporre credenziali nei messaggi di errore.
"""
from __future__ import annotations

import time
from typing import Callable, Optional, Sequence, Tuple, TypeVar, Union

T = TypeVar("T")

DEFAULT_DELAYS: Tuple[float, ...] = (5, 15, 30)

ErrorCallback = Callable[[int, int, Exception], None]
RetryCallback = Callable[[int, int, float, Exception], None]
ErrorMessage = Union[str, Callable[[Optional[Exception]], str]]


def _resolve_delay(delays: Sequence[float], attempt: int) -> float:
    """Ritardo da applicare dopo ``attempt`` (0-based), con riuso dell'ultimo."""
    if not delays:
        return 0.0
    return float(delays[min(attempt, len(delays) - 1)])


def _build_error_message(
    error_message: Optional[ErrorMessage],
    retries: int,
    last_err: Optional[Exception],
) -> str:
    """Costruisce il messaggio finale delegando al chiamante la formattazione."""
    if error_message is None:
        return f"Operazione fallita dopo {retries} tentativi: {last_err}"
    if isinstance(error_message, str):
        return error_message.format(retries=retries, error=last_err)
    return str(error_message(last_err))


def call_with_retry(
    fn: Callable[[], T],
    retries: int = 3,
    delays: Sequence[float] = DEFAULT_DELAYS,
    on_error: Optional[ErrorCallback] = None,
    on_retry: Optional[RetryCallback] = None,
    error_message: Optional[ErrorMessage] = None,
) -> T:
    """Esegue ``fn`` applicando retry con backoff configurabile.

    Args:
        fn: Callable senza argomenti da eseguire.
        retries: Numero massimo di tentativi (default 3).
        delays: Attese in secondi fra i tentativi; l'ultimo valore viene
            riusato quando i tentativi eccedono la lunghezza della sequenza.
        on_error: Hook invocato a ogni eccezione con
            ``(attempt, retries, exc)``.
        on_retry: Hook invocato prima di un nuovo tentativo con
            ``(attempt, retries, wait, exc)``.
        error_message: Messaggio finale (stringa con ``{retries}``/``{error}``
            oppure callable che riceve l'ultima eccezione).

    Returns:
        Il valore restituito da ``fn`` al primo tentativo riuscito.

    Raises:
        RuntimeError: Se tutti i tentativi falliscono; l'eccezione originale
            resta disponibile come ``__cause__``.
    """
    last_err: Optional[Exception] = None
    for attempt in range(retries):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 - il chiamante decide il messaggio
            last_err = exc
            if on_error is not None:
                on_error(attempt, retries, exc)
            if attempt < retries - 1:
                wait = _resolve_delay(delays, attempt)
                if on_retry is not None:
                    on_retry(attempt, retries, wait, exc)
                time.sleep(wait)

    message = _build_error_message(error_message, retries, last_err)
    raise RuntimeError(message) from last_err
