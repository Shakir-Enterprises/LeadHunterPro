import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowUpRight, Briefcase as BriefcaseIcon, Search, Download, ShieldCheck } from "lucide-react";
import { api } from "../api/client";
import { CopyButton } from "../components/CopyButton";
import { PageHeader } from "../components/PageHeader";
import { Select } from "../components/Select";
import { CITIES_BY_STATE, TRADES, US_STATE_CODES, US_STATES } from "../data/locations";
import type { LinkedInLead, LinkedInSearchResult } from "../types";
import "../styles/directory.css";

/**
 * LinkedIn screen (P4) — the LinkedIn vertical's UI.
 *
 * Pool-only by design: the inventory is a BYPRODUCT of email research (every
 * researched dossier whose decision-maker carries a linkedin.com/in/ URL
 * stocks a row). There is no live LinkedIn fetch — so a shortfall is reported
 * honestly and the pool grows as research runs. Every served lead is
 * exclusively the caller's.
 */
export default function LinkedIn() {
  const [trade, setTrade] = useState("");
  const [stateName, setStateName] = useState(""); // full name; "" = any state
  const [city, setCity] = useState("");
  const [target, setTarget] = useState(25);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<LinkedInSearchResult | null>(null);
  const [mine, setMine] = useState<LinkedInLead[]>([]);
  const [poolTotal, setPoolTotal] = useState<number | null>(null);
  const [mineLoading, setMineLoading] = useState(true);
  const [mineError, setMineError] = useState("");
  const [statsError, setStatsError] = useState("");
  const searchPending = useRef(false);

  const stateCode = US_STATE_CODES[stateName] || "";

  // City options follow the chosen state; "City, ST" strings → bare city.
  const cityOptions = (() => {
    const list = stateName ? CITIES_BY_STATE[stateName] || [] : [];
    return [
      { value: "", label: "Any city" },
      ...list.map((c) => ({ value: c.split(",")[0].trim(), label: c.split(",")[0].trim() })),
    ];
  })();

  const refreshMine = useCallback(() => {
    setMineLoading(true);
    api
      .linkedinLeads()
      .then(data => { setMine(data); setMineError(""); })
      .catch(error => setMineError(error instanceof Error ? error.message : "Could not load your profiles."))
      .finally(() => setMineLoading(false));
    api
      .linkedinStats()
      .then((s) => { setPoolTotal(s.total); setStatsError(""); })
      .catch(error => setStatsError(error instanceof Error ? error.message : "Could not load profile availability."));
  }, []);

  useEffect(refreshMine, [refreshMine]);

  const runSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (searchPending.current) return;
    if (!trade) {
      setError("Pick a trade first.");
      return;
    }
    if (!Number.isInteger(target) || target < 1 || target > 5000) {
      setError("Choose a whole-number quantity between 1 and 5000.");
      return;
    }
    setError("");
    setLoading(true);
    searchPending.current = true;
    try {
      const res = await api.linkedinSearch({
        trade,
        state: stateCode,
        city,
        target,
      });
      setResult(res);
      refreshMine();
    } catch (err: any) {
      setError(err?.message || "LinkedIn search failed");
    } finally {
      setLoading(false);
      searchPending.current = false;
    }
  };

  const downloadCsv = () => {
    const rows = result ? result.leads : mine;
    if (rows.length === 0) return;
    const header =
      "person,role,linkedin_url,company,domain,trade,city,state,source_email";
    const lines = rows.map((l) =>
      [
        l.person_name, l.role, l.linkedin_url, l.company_name, l.domain,
        l.trade, l.city, l.state, l.source_email,
      ]
        .map((v) => `"${(v || "").replace(/"/g, '""')}"`)
        .join(","),
    );
    const blob = new Blob([[header, ...lines].join("\n")], {
      type: "text/csv",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "linkedin-leads.csv";
    a.click();
    URL.revokeObjectURL(url);
  };

  const shown = result ? result.leads : mine;
  const showMine = !result;

  return (
    <div className="workspace-page linkedin-page space-y-6">
      <div className="directory-heading">
      <PageHeader
        eyebrow="People discovery"
        title="LinkedIn profiles"
        subtitle="Build a connection list from company research. Choose a market and keep the people you want to reach."
      />
      <div className="directory-context"><ShieldCheck size={15} aria-hidden="true" /><span>Claimed profiles belong to your workspace</span></div>
      </div>

      <div className="profile-workbench">
      {/* The market finder sits alongside the claimed profile roster. */}
      <form
        onSubmit={runSearch}
        className="linkedin-search ui-panel bg-[#0D1017] border border-white/5 rounded-xl p-5 space-y-4"
      >
        <div className="directory-panel-heading"><div><h2>Find your next connection</h2><p>Choose a trade, then narrow the location.</p></div>{poolTotal !== null && <span className="directory-count">{poolTotal.toLocaleString()} profiles in the pool</span>}</div>
        {statsError && <p role="alert" className="directory-alert">Availability could not refresh: {statsError} <button type="button" onClick={refreshMine} className="underline">Retry</button></p>}
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <label className="block text-[12px] text-slate-400 mb-1.5">Trade</label>
            <Select
              value={trade}
              onChange={setTrade}
              options={TRADES.map((t) => ({ value: t, label: t }))}
              placeholder="Select trade…"
              ariaLabel="Trade"
            />
          </div>
          <div>
            <label className="block text-[12px] text-slate-400 mb-1.5">State</label>
            <Select
              value={stateName}
              onChange={(v) => {
                setStateName(v);
                setCity(""); // city list follows the state
              }}
              options={[
                { value: "", label: "Any state" },
                ...US_STATES.map((s) => ({ value: s, label: s })),
              ]}
              placeholder="Any state"
              ariaLabel="State"
            />
          </div>
          <div>
            <label className="block text-[12px] text-slate-400 mb-1.5">City (optional)</label>
            <Select
              value={city}
              onChange={setCity}
              options={cityOptions}
              placeholder={stateName ? "Any city" : "Pick a state first"}
              disabled={!stateName}
              ariaLabel="City"
            />
          </div>
          <div>
            <label className="block text-[12px] text-slate-400 mb-1.5">
              How many leads
            </label>
            <input
              aria-label="Number of LinkedIn leads"
              type="number"
              min={1}
              max={5000}
              value={target}
              onChange={(e) => setTarget(Number(e.target.value) || 1)}
              className="w-full bg-white/[0.04] border border-white/10 rounded-lg px-3 py-2.5 text-[13px] text-slate-200 focus:outline-none focus:border-indigo-500/50"
            />
          </div>
        </div>

        {error && (
          <div role="alert" className="bg-red-500/10 border border-red-500/20 text-red-400 text-[13px] rounded-lg px-3 py-2">
            {error}
          </div>
        )}

        <div className="flex items-center gap-3">
          <button
            type="submit"
            disabled={loading}
            className="primary-action disabled:opacity-50"
          >
            <Search className="w-4 h-4" />
            {loading ? "Finding profiles…" : "Get LinkedIn profiles"}
          </button>
          <span className="text-[12px] text-slate-500">
            Profiles come from saved research. Availability grows as new research completes.
          </span>
        </div>
      </form>

      <section className="profile-roster" aria-label="Claimed LinkedIn profiles">
      {mineError && <p role="alert" className="directory-alert">Your profile list could not refresh: {mineError} <button type="button" onClick={refreshMine} disabled={mineLoading} className="underline">Retry</button></p>}
      {mineLoading && showMine && <p role="status" className="directory-help">Loading your claimed profiles…</p>}
      {/* Honest serve telemetry — pool-only, so a shortfall is stated plainly */}
      {result && (
        <div className="ui-panel bg-[#0D1017] border border-white/5 rounded-xl px-4 py-3 flex flex-wrap gap-x-6 gap-y-1.5 text-[12.5px] text-slate-400">
          <span>
            <span className="text-white font-medium">{result.leads.length}</span> lead
            {result.leads.length === 1 ? "" : "s"} served
          </span>
          <span>
            <span className="text-white font-medium">{result.served_from_pool}</span> from
            research pool (instant)
          </span>
          {result.reason && (
            <span className="w-full text-amber-400/90">{result.reason}</span>
          )}
        </div>
      )}

      {/* Results / my leads */}
      <div className="linkedin-directory ui-panel bg-[#0D1017] border border-white/5 rounded-xl overflow-hidden">
        <div className="directory-list-heading">
          <div className="flex items-center gap-2 text-[13.5px] font-medium text-white">
            <BriefcaseIcon className="w-4 h-4 text-indigo-400" />
            {showMine ? "Your claimed profiles" : "Profiles from this search"}
            <span className="text-slate-500 font-normal">({shown.length})</span>
          </div>
          <div className="directory-actions">
          {result && <button type="button" onClick={() => setResult(null)} className="directory-secondary-action">All claimed profiles</button>}
          {shown.length > 0 && (
            <button
              onClick={downloadCsv}
              type="button"
              className="directory-secondary-action"
            >
              <Download className="w-3.5 h-3.5" />
              Export CSV
            </button>
          )}
          </div>
        </div>

        {shown.length === 0 && !(showMine && (mineLoading || mineError)) ? (
          <div className="directory-empty">
            <BriefcaseIcon size={28} aria-hidden="true" />
            <h2>{result ? "No profiles matched this search" : "Build your connection list"}</h2>
            <p>
            {result
              ? "Try another trade or a broader location. More profiles become available as company research completes."
              : "Choose a trade above to claim available decision-maker profiles. Your claimed profiles stay here."}
            </p>
          </div>
        ) : (
          <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="LinkedIn profile directory">
            <table className="w-full text-[12.5px]">
              <thead>
                <tr className="text-slate-500 text-left border-b border-white/5">
                  <th className="px-4 py-2.5 font-medium">Person</th>
                  <th className="px-4 py-2.5 font-medium">Role</th>
                  <th className="px-4 py-2.5 font-medium">Company</th>
                  <th className="px-4 py-2.5 font-medium">Trade</th>
                  <th className="px-4 py-2.5 font-medium">Location</th>
                  <th className="px-4 py-2.5 font-medium">LinkedIn</th>
                  <th className="px-4 py-2.5 font-medium">Found via</th>
                </tr>
              </thead>
              <tbody>
                {shown.map((l) => (
                  <tr key={l.id} className="border-b border-white/[0.03] hover:bg-white/[0.02]">
                    <td className="px-4 py-2.5 text-slate-200"><div className="company-identity"><span className="company-monogram contact-monogram" aria-hidden="true">{(l.person_name || l.company_name || "LI").slice(0, 2).toUpperCase()}</span><strong>{l.person_name || "Name not recorded"}</strong></div></td>
                    <td className="px-4 py-2.5 text-slate-400">{l.role || "—"}</td>
                    <td className="px-4 py-2.5 text-slate-300">
                      {l.company_name || "—"}
                      {l.domain && (
                        <span className="block text-[12px] text-slate-500">{l.domain}</span>
                      )}
                    </td>
                    <td className="px-4 py-2.5 text-slate-400 capitalize">{l.trade || "—"}</td>
                    <td className="px-4 py-2.5 text-slate-400">
                      {[l.city, l.state].filter(Boolean).join(", ") || "—"}
                    </td>
                    <td className="px-4 py-2.5">
                      {l.linkedin_url ? (
                        <span className="inline-flex items-center gap-1.5">
                          <a
                            href={l.linkedin_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="directory-profile-link text-indigo-300 hover:text-indigo-200"
                          >
                            View profile <ArrowUpRight size={13} aria-hidden="true" />
                          </a>
                          <CopyButton value={l.linkedin_url} label="LinkedIn URL" />
                        </span>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td className="px-4 py-2.5">
                      {/* The email this profile was a byproduct OF — the
                          research breadcrumb, honest about provenance. */}
                      {l.source_email ? (
                        <span className="inline-flex items-center gap-1.5">
                          <a
                            href={`mailto:${l.source_email}`}
                            className="text-slate-500 hover:text-slate-300"
                          >
                            {l.source_email}
                          </a>
                          <CopyButton value={l.source_email} label="email" />
                        </span>
                      ) : (
                        <span className="text-slate-600">—</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
      </section>
      </div>
    </div>
  );
}
