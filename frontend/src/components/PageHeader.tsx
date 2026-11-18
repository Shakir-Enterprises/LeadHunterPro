export function PageHeader({ title, subtitle, large = false }: { eyebrow?: string; title: string; subtitle?: string; large?: boolean }) {
  return <div className={`page-heading ${large ? "page-heading-large" : ""}`}><h1>{title}</h1>{subtitle && <p className="page-description">{subtitle}</p>}</div>;
}
