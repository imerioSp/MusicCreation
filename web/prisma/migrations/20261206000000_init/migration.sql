-- CreateEnum
CREATE TYPE "Role" AS ENUM ('ADMIN');
CREATE TYPE "JobStatus" AS ENUM ('QUEUED', 'RUNNING', 'SUCCESS', 'FAILED', 'UNKNOWN');

CREATE TABLE "User" (
    "id" TEXT NOT NULL,
    "telegramUserId" TEXT,
    "role" "Role" NOT NULL DEFAULT 'ADMIN',
    "displayName" TEXT,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT "User_pkey" PRIMARY KEY ("id")
);
CREATE TABLE "Session" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "tokenHash" TEXT NOT NULL,
    "expiresAt" TIMESTAMP(3) NOT NULL,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "ipHash" TEXT,
    CONSTRAINT "Session_pkey" PRIMARY KEY ("id")
);
CREATE TABLE "AuditLog" (
    "id" TEXT NOT NULL,
    "actorUserId" TEXT,
    "action" TEXT NOT NULL,
    "entityType" TEXT NOT NULL,
    "entityId" TEXT,
    "channel" TEXT,
    "metaJson" JSONB,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT "AuditLog_pkey" PRIMARY KEY ("id")
);
CREATE TABLE "JobRun" (
    "id" TEXT NOT NULL,
    "kind" TEXT NOT NULL,
    "workflow" TEXT,
    "githubRunId" TEXT,
    "ref" TEXT,
    "status" "JobStatus" NOT NULL DEFAULT 'UNKNOWN',
    "requestedBy" TEXT,
    "requestedAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "payloadJson" JSONB,
    "resultJson" JSONB,
    CONSTRAINT "JobRun_pkey" PRIMARY KEY ("id")
);
CREATE TABLE "CachedSnapshot" (
    "id" TEXT NOT NULL,
    "source" TEXT NOT NULL,
    "etag" TEXT,
    "sha" TEXT,
    "fetchedAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "payloadJson" JSONB,
    CONSTRAINT "CachedSnapshot_pkey" PRIMARY KEY ("id")
);
CREATE TABLE "OAuthRefreshEvent" (
    "id" TEXT NOT NULL,
    "channel" TEXT NOT NULL,
    "actorUserId" TEXT,
    "status" TEXT NOT NULL,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "note" TEXT,
    CONSTRAINT "OAuthRefreshEvent_pkey" PRIMARY KEY ("id")
);
CREATE UNIQUE INDEX "User_telegramUserId_key" ON "User"("telegramUserId");
CREATE UNIQUE INDEX "Session_tokenHash_key" ON "Session"("tokenHash");
CREATE INDEX "Session_userId_idx" ON "Session"("userId");
CREATE INDEX "Session_expiresAt_idx" ON "Session"("expiresAt");
CREATE INDEX "AuditLog_createdAt_idx" ON "AuditLog"("createdAt");
CREATE INDEX "AuditLog_action_createdAt_idx" ON "AuditLog"("action", "createdAt");
CREATE INDEX "JobRun_status_requestedAt_idx" ON "JobRun"("status", "requestedAt");
CREATE UNIQUE INDEX "CachedSnapshot_source_key" ON "CachedSnapshot"("source");
CREATE INDEX "CachedSnapshot_fetchedAt_idx" ON "CachedSnapshot"("fetchedAt");
CREATE INDEX "OAuthRefreshEvent_channel_createdAt_idx" ON "OAuthRefreshEvent"("channel", "createdAt");
ALTER TABLE "Session" ADD CONSTRAINT "Session_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;
ALTER TABLE "AuditLog" ADD CONSTRAINT "AuditLog_actorUserId_fkey" FOREIGN KEY ("actorUserId") REFERENCES "User"("id") ON DELETE SET NULL ON UPDATE CASCADE;
ALTER TABLE "JobRun" ADD CONSTRAINT "JobRun_requestedBy_fkey" FOREIGN KEY ("requestedBy") REFERENCES "User"("id") ON DELETE SET NULL ON UPDATE CASCADE;
ALTER TABLE "OAuthRefreshEvent" ADD CONSTRAINT "OAuthRefreshEvent_actorUserId_fkey" FOREIGN KEY ("actorUserId") REFERENCES "User"("id") ON DELETE SET NULL ON UPDATE CASCADE;
