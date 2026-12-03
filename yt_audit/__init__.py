"""Package degli helper condivisi per la gestione del catalogo YouTube.

Il package raccoglie le utility pure e senza side-effect usate dagli script
``yt_*`` e da ``main.py``.

Gli script entrypoint ``yt_*`` restano nella radice per non rompere workflow
GitHub Actions e comandi esistenti. I moduli root ``yt_audit_common``,
``yt_analytics_client`` e ``yt_description`` sono wrapper di compatibilità
intenzionali: mantengono gli import storici e non vanno accorpati/rimossi senza
aggiornare tutti i riferimenti.
"""
