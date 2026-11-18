import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import { useAuth } from "../contexts/AuthContext";
import { canSeeEmails } from "../lib/verticals";

export function useSendingPolicy() {
  const { user } = useAuth();
  const hasEmailAccess = canSeeEmails(user?.category, user?.is_admin, Boolean(user));
  const query = useQuery({
    queryKey: ["campaign-sending-status"],
    queryFn: () => api.campaignSendingStatus(),
    refetchInterval: 15_000,
    enabled: hasEmailAccess,
  });
  const state = !hasEmailAccess ? "restricted" : query.isError ? "unavailable" : query.isPending ? "checking"
    : query.data?.paused === true ? "paused"
    : query.data?.paused === false ? "ready" : "unavailable";
  return { query, state, allowed: state === "ready", paused: state === "paused" };
}

export function SendingPolicyNotice({ policy }: { policy: ReturnType<typeof useSendingPolicy> }) {
  if (policy.state === "ready" || policy.state === "restricted") return null;
  const unavailable = policy.state === "unavailable";
  return <div role={unavailable ? "alert" : "status"} className={`mt-4 shrink-0 rounded-lg border px-3 py-2 text-[13px] ${unavailable ? "border-rose-400/20 bg-rose-500/10 text-rose-300" : "border-amber-500/25 bg-amber-500/10 text-amber-200"}`}>
    {policy.state === "checking" ? "Checking sending availability. You can keep reviewing your work."
      : unavailable ? "Sending availability could not be confirmed. Sending actions are unavailable until this check succeeds."
      : "Sending is paused by the administrator. You can keep reviewing your work."}
    {unavailable && <button type="button" disabled={policy.query.isFetching} onClick={() => void policy.query.refetch()} className="ml-2 min-h-11 underline disabled:opacity-50">Try again</button>}
  </div>;
}
