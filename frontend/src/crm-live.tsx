// Compatibility entry for the deployed frontend, which has accumulated live UI
// repairs outside the source build. Mount the same CRM component in its own
// React root so this release does not replace any existing screens or assets.
// A future full source build already includes LeadCrm and will skip this mount.
import { createRoot } from "react-dom/client";
import type { Root } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { LeadCrm } from "./components/LeadCrm";

let mount: HTMLElement | null = null;
let root: Root | null = null;
let mountedEmail = "";
let saved = false;
window.addEventListener("leadhunter:crm-saved", () => { saved = true; });

function reconcile() {
  if (mount && !mount.isConnected) {
    root?.unmount();
    root = null;
    mount = null;
    mountedEmail = "";
  }
  const match = location.pathname.match(/^\/leads\/([^/]+)$/);
  if (!match) {
    // The original app has its own query cache. Reload on the first return to
    // the directory after saving so its rows and filters use the saved state.
    if (saved && location.pathname === "/leads") { saved = false; location.reload(); }
    return;
  }
  const dossier = document.querySelector<HTMLElement>(".company-dossier");
  if (!dossier) return;
  let email: string;
  try { email = decodeURIComponent(match[1]); } catch { return; }
  if (root && mountedEmail !== email) {
    root.unmount(); mount?.remove(); root = null; mount = null;
  }
  if (dossier.querySelector("#lead-crm-title")) return;
  if (mount) return;
  mount = document.createElement("div");
  mount.className = "crm-live-mount";
  const website = dossier.querySelector(".dossier-hero + a");
  (website ?? dossier.querySelector(".dossier-hero"))?.after(mount);
  if (!mount.isConnected) dossier.append(mount);
  mountedEmail = email;
  const client = new QueryClient({ defaultOptions: { queries: { retry: 1 } } });
  root = createRoot(mount);
  root.render(<QueryClientProvider client={client}><LeadCrm email={email} /></QueryClientProvider>);
}
new MutationObserver(reconcile).observe(document.body, { childList: true, subtree: true });
window.addEventListener("popstate", reconcile);
reconcile();
