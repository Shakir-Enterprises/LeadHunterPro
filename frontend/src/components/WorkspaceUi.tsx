import type { ReactNode } from "react";
import { FolderSearch } from "lucide-react";

export function RouteLoading() { return <div className="route-loading" role="status"><span className="route-loading-spinner" aria-hidden="true" /><span>Loading workspace…</span></div>; }
export function EmptyState({ title, children }: { title: string; children: ReactNode }) { return <div className="empty-state"><FolderSearch size={24} aria-hidden="true" /><strong>{title}</strong>{children}</div>; }
export function SectionHeading({ title, subtitle, children }: { title: string; subtitle?: string; children?: ReactNode }) { return <div className="section-heading"><div><h2>{title}</h2>{subtitle && <p>{subtitle}</p>}</div>{children}</div>; }
export function PreviewNotice() {
  if (!import.meta.env.DEV || document.documentElement.dataset.preview !== "design") return null;
  return <div className="preview-note"><span><span className="preview-badge">Local preview</span> <span className="ml-2">Sample data. Actions stay in this browser.</span></span><div className="flex gap-4"><a href="/login?preview=design">View sign-in</a><a href="/signup?preview=design">View sign-up</a></div></div>;
}
