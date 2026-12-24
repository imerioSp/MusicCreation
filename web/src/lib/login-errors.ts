const MESSAGES: Record<string, string> = {
  invalid_credentials: 'Password non corretta. Controlla e riprova.',
  too_many_requests: 'Troppi tentativi di accesso: attendi qualche minuto e riprova.',
  invalid_body: 'Inserisci la password.',
}

/** Mai il codice tecnico a schermo. */
export function loginErrorMessage(code?: string | null): string {
  return MESSAGES[String(code || '')] ?? 'Accesso non riuscito. Riprova.'
}
