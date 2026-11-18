import { useLayoutEffect, useRef, type ReactNode } from "react";
import { useLocation, useNavigationType } from "react-router-dom";
import FieldworkNavigation from "./FieldworkNavigation";
import FieldworkTopbar from "./FieldworkTopbar";
import { PreviewNotice } from "./WorkspaceUi";
import { leadListScrollTarget } from "../lib/workspaceScroll";

export default function WorkspaceFrame({ children }: { children: ReactNode }) {
  const location = useLocation();
  const navigationType = useNavigationType();
  const mainRef = useRef<HTMLElement>(null);
  const previous = useRef({ pathname: location.pathname, search: location.search });
  useLayoutEffect(() => {
    const main = mainRef.current;
    if (!main) return;
    const changedPage = previous.current.pathname !== location.pathname
      || location.pathname === "/leads" && previous.current.search !== location.search;
    previous.current = { pathname: location.pathname, search: location.search };
    if (changedPage && leadListScrollTarget(location, navigationType) === null) main.scrollTop = 0;
    if (!location.hash) return;
    let id = location.hash.slice(1);
    try { id = decodeURIComponent(id); } catch { /* An invalid fragment must not crash navigation. */ }
    const goToAnchor = () => {
      const target = document.getElementById(id);
      if (target && (target === main || main.contains(target))) {
        if (target === main) main.focus({ preventScroll: true });
        else target.scrollIntoView({ block: "start" });
        return true;
      }
      return false;
    };
    if (goToAnchor()) return;
    // Lazy route content may mount after navigation. Wait for its anchor
    // without resetting the user's scroll on unrelated query refreshes.
    const observer = new MutationObserver(() => { if (goToAnchor()) observer.disconnect(); });
    observer.observe(main, { childList: true, subtree: true });
    return () => observer.disconnect();
  }, [location.pathname, location.search, location.hash, location.key, navigationType]);
  return <div className="workspace-shell"><a className="skip-link" href="#workspace-content">Skip to content</a><FieldworkTopbar /><FieldworkNavigation /><PreviewNotice /><main ref={mainRef} id="workspace-content" tabIndex={-1} className="workspace-main">{children}</main></div>;
}
