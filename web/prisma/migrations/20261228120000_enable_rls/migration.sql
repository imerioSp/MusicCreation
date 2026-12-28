-- MYP-57: abilita Row Level Security sulle tabelle esposte.
-- Ownership: l'app deve impostare `app.user_id` per transazione
--   (es. SET LOCAL app.user_id = '<id utente>').
-- Ruolo di servizio: l'app imposta `app.role = 'service'` per le operazioni di sistema
--   e come fallback di compatibilità (nessun downtime al rilascio).
-- FORCE ROW LEVEL SECURITY applica RLS anche al ruolo owner della tabella.
-- Nota rollout: policy "service" + policy "own" combinate in OR (permissive).


-- ========== "User" (ownership: "id") ==========
ALTER TABLE "User" ENABLE ROW LEVEL SECURITY;
ALTER TABLE "User" FORCE ROW LEVEL SECURITY;
CREATE POLICY "user_select_own" ON "User"
  FOR SELECT USING ("id" = NULLIF(current_setting('app.user_id', true), ''));
CREATE POLICY "user_insert_own" ON "User"
  FOR INSERT
  WITH CHECK ("id" = NULLIF(current_setting('app.user_id', true), ''));
CREATE POLICY "user_update_own" ON "User"
  FOR UPDATE USING ("id" = NULLIF(current_setting('app.user_id', true), ''))
  WITH CHECK ("id" = NULLIF(current_setting('app.user_id', true), ''));
CREATE POLICY "user_delete_own" ON "User"
  FOR DELETE USING ("id" = NULLIF(current_setting('app.user_id', true), ''));
CREATE POLICY "user_select_service" ON "User"
  FOR SELECT USING (current_setting('app.role', true) = 'service');
CREATE POLICY "user_insert_service" ON "User"
  FOR INSERT
  WITH CHECK (current_setting('app.role', true) = 'service');
CREATE POLICY "user_update_service" ON "User"
  FOR UPDATE USING (current_setting('app.role', true) = 'service')
  WITH CHECK (current_setting('app.role', true) = 'service');
CREATE POLICY "user_delete_service" ON "User"
  FOR DELETE USING (current_setting('app.role', true) = 'service');

-- ========== "Session" (ownership: "userId") ==========
ALTER TABLE "Session" ENABLE ROW LEVEL SECURITY;
ALTER TABLE "Session" FORCE ROW LEVEL SECURITY;
CREATE POLICY "session_select_own" ON "Session"
  FOR SELECT USING ("userId" = NULLIF(current_setting('app.user_id', true), ''));
CREATE POLICY "session_insert_own" ON "Session"
  FOR INSERT
  WITH CHECK ("userId" = NULLIF(current_setting('app.user_id', true), ''));
CREATE POLICY "session_update_own" ON "Session"
  FOR UPDATE USING ("userId" = NULLIF(current_setting('app.user_id', true), ''))
  WITH CHECK ("userId" = NULLIF(current_setting('app.user_id', true), ''));
CREATE POLICY "session_delete_own" ON "Session"
  FOR DELETE USING ("userId" = NULLIF(current_setting('app.user_id', true), ''));
CREATE POLICY "session_select_service" ON "Session"
  FOR SELECT USING (current_setting('app.role', true) = 'service');
CREATE POLICY "session_insert_service" ON "Session"
  FOR INSERT
  WITH CHECK (current_setting('app.role', true) = 'service');
CREATE POLICY "session_update_service" ON "Session"
  FOR UPDATE USING (current_setting('app.role', true) = 'service')
  WITH CHECK (current_setting('app.role', true) = 'service');
CREATE POLICY "session_delete_service" ON "Session"
  FOR DELETE USING (current_setting('app.role', true) = 'service');

-- ========== "AuditLog" (ownership: "actorUserId") ==========
ALTER TABLE "AuditLog" ENABLE ROW LEVEL SECURITY;
ALTER TABLE "AuditLog" FORCE ROW LEVEL SECURITY;
CREATE POLICY "auditlog_select_own" ON "AuditLog"
  FOR SELECT USING ("actorUserId" = NULLIF(current_setting('app.user_id', true), ''));
CREATE POLICY "auditlog_insert_own" ON "AuditLog"
  FOR INSERT
  WITH CHECK ("actorUserId" = NULLIF(current_setting('app.user_id', true), ''));
CREATE POLICY "auditlog_update_own" ON "AuditLog"
  FOR UPDATE USING ("actorUserId" = NULLIF(current_setting('app.user_id', true), ''))
  WITH CHECK ("actorUserId" = NULLIF(current_setting('app.user_id', true), ''));
CREATE POLICY "auditlog_delete_own" ON "AuditLog"
  FOR DELETE USING ("actorUserId" = NULLIF(current_setting('app.user_id', true), ''));
CREATE POLICY "auditlog_select_service" ON "AuditLog"
  FOR SELECT USING (current_setting('app.role', true) = 'service');
CREATE POLICY "auditlog_insert_service" ON "AuditLog"
  FOR INSERT
  WITH CHECK (current_setting('app.role', true) = 'service');
CREATE POLICY "auditlog_update_service" ON "AuditLog"
  FOR UPDATE USING (current_setting('app.role', true) = 'service')
  WITH CHECK (current_setting('app.role', true) = 'service');
CREATE POLICY "auditlog_delete_service" ON "AuditLog"
  FOR DELETE USING (current_setting('app.role', true) = 'service');

-- ========== "JobRun" (ownership: "requestedBy") ==========
ALTER TABLE "JobRun" ENABLE ROW LEVEL SECURITY;
ALTER TABLE "JobRun" FORCE ROW LEVEL SECURITY;
CREATE POLICY "jobrun_select_own" ON "JobRun"
  FOR SELECT USING ("requestedBy" = NULLIF(current_setting('app.user_id', true), ''));
CREATE POLICY "jobrun_insert_own" ON "JobRun"
  FOR INSERT
  WITH CHECK ("requestedBy" = NULLIF(current_setting('app.user_id', true), ''));
CREATE POLICY "jobrun_update_own" ON "JobRun"
  FOR UPDATE USING ("requestedBy" = NULLIF(current_setting('app.user_id', true), ''))
  WITH CHECK ("requestedBy" = NULLIF(current_setting('app.user_id', true), ''));
CREATE POLICY "jobrun_delete_own" ON "JobRun"
  FOR DELETE USING ("requestedBy" = NULLIF(current_setting('app.user_id', true), ''));
CREATE POLICY "jobrun_select_service" ON "JobRun"
  FOR SELECT USING (current_setting('app.role', true) = 'service');
CREATE POLICY "jobrun_insert_service" ON "JobRun"
  FOR INSERT
  WITH CHECK (current_setting('app.role', true) = 'service');
CREATE POLICY "jobrun_update_service" ON "JobRun"
  FOR UPDATE USING (current_setting('app.role', true) = 'service')
  WITH CHECK (current_setting('app.role', true) = 'service');
CREATE POLICY "jobrun_delete_service" ON "JobRun"
  FOR DELETE USING (current_setting('app.role', true) = 'service');

-- ========== "OAuthRefreshEvent" (ownership: "actorUserId") ==========
ALTER TABLE "OAuthRefreshEvent" ENABLE ROW LEVEL SECURITY;
ALTER TABLE "OAuthRefreshEvent" FORCE ROW LEVEL SECURITY;
CREATE POLICY "oauthrefreshevent_select_own" ON "OAuthRefreshEvent"
  FOR SELECT USING ("actorUserId" = NULLIF(current_setting('app.user_id', true), ''));
CREATE POLICY "oauthrefreshevent_insert_own" ON "OAuthRefreshEvent"
  FOR INSERT
  WITH CHECK ("actorUserId" = NULLIF(current_setting('app.user_id', true), ''));
CREATE POLICY "oauthrefreshevent_update_own" ON "OAuthRefreshEvent"
  FOR UPDATE USING ("actorUserId" = NULLIF(current_setting('app.user_id', true), ''))
  WITH CHECK ("actorUserId" = NULLIF(current_setting('app.user_id', true), ''));
CREATE POLICY "oauthrefreshevent_delete_own" ON "OAuthRefreshEvent"
  FOR DELETE USING ("actorUserId" = NULLIF(current_setting('app.user_id', true), ''));
CREATE POLICY "oauthrefreshevent_select_service" ON "OAuthRefreshEvent"
  FOR SELECT USING (current_setting('app.role', true) = 'service');
CREATE POLICY "oauthrefreshevent_insert_service" ON "OAuthRefreshEvent"
  FOR INSERT
  WITH CHECK (current_setting('app.role', true) = 'service');
CREATE POLICY "oauthrefreshevent_update_service" ON "OAuthRefreshEvent"
  FOR UPDATE USING (current_setting('app.role', true) = 'service')
  WITH CHECK (current_setting('app.role', true) = 'service');
CREATE POLICY "oauthrefreshevent_delete_service" ON "OAuthRefreshEvent"
  FOR DELETE USING (current_setting('app.role', true) = 'service');

-- ========== "CachedSnapshot" (cache condivisa, nessuna colonna owner) ==========
ALTER TABLE "CachedSnapshot" ENABLE ROW LEVEL SECURITY;
ALTER TABLE "CachedSnapshot" FORCE ROW LEVEL SECURITY;
CREATE POLICY "cachedsnapshot_select_service" ON "CachedSnapshot"
  FOR SELECT USING (current_setting('app.role', true) = 'service');
CREATE POLICY "cachedsnapshot_insert_service" ON "CachedSnapshot"
  FOR INSERT
  WITH CHECK (current_setting('app.role', true) = 'service');
CREATE POLICY "cachedsnapshot_update_service" ON "CachedSnapshot"
  FOR UPDATE USING (current_setting('app.role', true) = 'service')
  WITH CHECK (current_setting('app.role', true) = 'service');
CREATE POLICY "cachedsnapshot_delete_service" ON "CachedSnapshot"
  FOR DELETE USING (current_setting('app.role', true) = 'service');
