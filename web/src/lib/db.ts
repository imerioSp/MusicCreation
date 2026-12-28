import { PrismaClient } from '../../prisma/generated/prisma/client'
import { PrismaPg } from '@prisma/adapter-pg'

type RlsContext = { role: 'service' | 'user'; userId: string }

function createBaseClient() {
  const adapter = new PrismaPg({ connectionString: process.env.DATABASE_URL })
  return new PrismaClient({
    adapter,
    log: process.env.NODE_ENV === 'development' ? ['warn', 'error'] : ['error'],
  })
}

const globalForPrisma = globalThis as unknown as { prismaBase?: PrismaClient; prisma?: ReturnType<typeof withRlsContext> }

const base = globalForPrisma.prismaBase ?? createBaseClient()
if (process.env.NODE_ENV !== 'production') globalForPrisma.prismaBase = base

/** Wrappa il client con contesto RLS (MYP-57). Le query modello, le raw query e le
 *  transazioni interattive ricevono il SET LOCAL del contesto. */
function withRlsContext(client: PrismaClient, ctx: RlsContext) {
  return client.$extends({
    query: {
      $allModels: {
        async $allOperations({ args, query, model, operation }) {
          return (client as any).$transaction(async (tx: any) => {
            await tx.$executeRaw`SELECT set_config('app.role', ${ctx.role}, true), set_config('app.user_id', ${ctx.userId}, true)`
            return tx[model as string][operation](args)
          })
        },
      },
    },
    client: {
      async $queryRaw(...args: any[]) {
        return (client as any).$transaction(async (tx: any) => {
          await tx.$executeRaw`SELECT set_config('app.role', ${ctx.role}, true), set_config('app.user_id', ${ctx.userId}, true)`
          return tx.$queryRaw.apply(tx, args)
        })
      },
      async $executeRaw(...args: any[]) {
        return (client as any).$transaction(async (tx: any) => {
          await tx.$executeRaw`SELECT set_config('app.role', ${ctx.role}, true), set_config('app.user_id', ${ctx.userId}, true)`
          return tx.$executeRaw.apply(tx, args)
        })
      },
    },
  })
}

// Default: ruolo di servizio (no-downtime). Le policy "service" nelle migration
// mantengono il comportamento attuale; usare withUserRls() per contesto utente.
export const prisma = globalForPrisma.prisma ?? withRlsContext(base, { role: 'service', userId: '' })
if (process.env.NODE_ENV !== 'production') globalForPrisma.prisma = prisma

export type DbTx = Parameters<Parameters<PrismaClient['$transaction']>[0]>[0]

/** Transazione con contesto RLS utente (MYP-57). */
export async function withUserRls<T>(userId: string, fn: (tx: DbTx) => Promise<T>): Promise<T> {
  if (!userId || !userId.trim()) throw new Error('withUserRls richiede un userId non vuoto')
  return base.$transaction(async (tx) => {
    await tx.$executeRaw`SELECT set_config('app.role', 'user', true), set_config('app.user_id', ${userId}, true)`
    return fn(tx as unknown as DbTx)
  })
}

/** Transazione con contesto RLS di servizio (job/sistemi senza utente). */
export async function withServiceRls<T>(fn: (tx: DbTx) => Promise<T>): Promise<T> {
  return base.$transaction(async (tx) => {
    await tx.$executeRaw`SELECT set_config('app.role', 'service', true), set_config('app.user_id', '', true)`
    return fn(tx as unknown as DbTx)
  })
}
