export interface ScrollLocation {
  pathname: string;
  search: string;
  key: string;
  state?: unknown;
}

interface LeadListScroll {
  url: string;
  locationKey: string;
  top: number;
}

let leadListScroll: LeadListScroll | null = null;

export function rememberLeadListScroll(location: ScrollLocation, top: number): void {
  leadListScroll = { url: location.pathname + location.search, locationKey: location.key, top: Math.max(0, top) };
}

/** Restore only the list/filter location that opened a dossier. Keep the value
 * for repeat renders and StrictMode; fresh navigation has a different key. */
export function leadListScrollTarget(location: ScrollLocation, navigationType: string): number | null {
  if (!leadListScroll || location.pathname !== "/leads" || location.pathname + location.search !== leadListScroll.url) return null;
  const state = location.state as { restoreLeadsScrollKey?: string } | null | undefined;
  const returning = navigationType === "POP" && location.key === leadListScroll.locationKey
    || state?.restoreLeadsScrollKey === leadListScroll.locationKey;
  return returning ? leadListScroll.top : null;
}
