# Sicurezza

## Segnalare una vulnerabilità

Non aprire issue o pull request pubbliche per problemi di sicurezza. Usa la
segnalazione privata dalla scheda **Security** del repository GitHub:
"Report a vulnerability" (Private vulnerability reporting).

Nella segnalazione indica:

- il componente o file coinvolto;
- come riprodurre il problema;
- l'impatto atteso;
- se possibile, una correzione proposta.

## Cosa non mettere in issue, PR o chat

- Token OAuth, refresh token, API key, password.
- Indirizzi email personali, numeri di fattura, dati bancari.
- Contenuto dei file di stato runtime.

Se un segreto è stato esposto, revocalo subito dal servizio che lo ha emesso e
sostituiscilo nei Secrets di GitHub/Vercel. Ruotare il segreto è più importante
che rimuoverlo dal testo.

## Versioni supportate

Il progetto è supportato sul ramo `main` aggiornato. Non ci sono rilasci
versionati: le correzioni di sicurezza vengono applicate direttamente a `main`.

## Dati personali nella storia

Alcuni dati personali possono essere presenti nei commit passati. La loro
rimozione richiede un rewrite della storia (`git filter-repo`), operazione
distruttiva eseguita solo con l'ok esplicito del proprietario del repository.
