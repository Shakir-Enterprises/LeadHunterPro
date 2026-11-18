import type { SenderProvenance } from "../types";
import { senderIdentity } from "../lib/senderIdentity";

export function SenderIdentity({ sender, planned = false }: {
  sender: SenderProvenance & { account_email?: string };
  planned?: boolean;
}) {
  const identity = senderIdentity(sender, planned);
  return <span className="block min-w-0">
    <span className="block break-all text-slate-200">{identity.label}</span>
    {identity.detail && <span className="mt-0.5 block whitespace-normal text-[11px] font-normal text-slate-400">{identity.detail}</span>}
  </span>;
}
