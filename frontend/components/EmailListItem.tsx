"use client";

import type { EmailSummary } from "@/lib/types";
import { formatDate, formatSender } from "@/lib/format";
import { PriorityBadge } from "./PriorityBadge";
import { StatusPill } from "./StatusPill";

interface Props {
  email: EmailSummary;
  selected: boolean;
  onSelect: (id: string) => void;
}

export function EmailListItem({ email, selected, onSelect }: Props) {
  return (
    <button
      type="button"
      onClick={() => onSelect(email.id)}
      className={`w-full text-left px-4 py-3 border-b border-zinc-100 transition-colors ${
        selected
          ? "bg-zinc-100"
          : "bg-white hover:bg-zinc-50"
      }`}
    >
      <div className="flex items-start gap-2">
        <div className="pt-0.5">
          <PriorityBadge priority={email.priority} />
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex items-baseline justify-between gap-2">
            <p className="truncate text-sm font-medium text-zinc-900">
              {formatSender(email.from_addr)}
            </p>
            <span className="shrink-0 text-[11px] text-zinc-400">
              {formatDate(email.received_at)}
            </span>
          </div>
          <p className="truncate text-sm text-zinc-700 mt-0.5">
            {email.subject || "(no subject)"}
          </p>
          {email.snippet ? (
            <p className="truncate text-xs text-zinc-500 mt-0.5">
              {email.snippet}
            </p>
          ) : null}
          <div className="mt-2 flex items-center gap-1.5">
            <StatusPill status={email.status} />
          </div>
        </div>
      </div>
    </button>
  );
}
