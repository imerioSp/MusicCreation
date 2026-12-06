import { Sidebar } from './Sidebar'
export function Shell({ title, children }: { title: string; children: React.ReactNode }) {
  return <div className="flex min-h-screen"><Sidebar /><main className="flex-1 p-6"><div className="mb-6 flex items-center justify-between"><h1 className="text-2xl font-semibold">{title}</h1></div>{children}</main></div>
}
