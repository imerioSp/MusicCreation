"""Package degli helper condivisi per la gestione del catalogo YouTube.

Il package raccoglie le utility pure e senza side-effect usate dagli script
``yt_*`` e da ``main.py``. Gli script entrypoint restano nella radice per non
rompere workflow GitHub Actions e comandi esistenti; i vecchi moduli root
``yt_audit_common``, ``yt_analytics_client`` e ``yt_description`` restano come
wrapper di re-export per compatibilità con gli import storici.
"""
