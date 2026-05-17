"use client";

import { MailOpen } from "lucide-react";
import type { EmailSummary } from "@/lib/types";
import { formatDateTime } from "@/lib/format";
import { CategoryChip } from "./CategoryChip";
import { PriorityBadge } from "./PriorityBadge";
import { StatusPill } from "./StatusPill";
import { EmptyState } from "./EmptyState";

interface Props {
  email: EmailSummary | null;
}

export function EmailDetail({ email }: Props) {
  if (!email) {
    return (
      <EmptyState
        icon={<MailOpen size={28} />}
        title="Select an email"
        description="Pick a message from the list to view details and draft a reply."
      />
    );
  }

  return (
    <div className="flex h-full flex-col">
      <div className="border-b border-zinc-100 p-5">
        <div className="flex items-center gap-2 mb-2">
          <PriorityBadge priority={email.priority} />
          <CategoryChip category={email.category} />
          <StatusPill status={email.status} />
        </div>
        <h2 className="text-lg font-semibold text-zinc-900 leading-snug">
          {email.subject || "(no subject)"}
        </h2>
        <dl className="mt-3 grid grid-cols-[64px_1fr] gap-x-3 gap-y-1 text-xs text-zinc-600">
          <dt className="font-medium text-zinc-500">From</dt>
          <dd className="truncate">{email.from_addr}</dd>
          {email.to_addr ? (
            <>
              <dt className="font-medium text-zinc-500">To</dt>
              <dd className="truncate">{email.to_addr}</dd>
            </>
          ) : null}
          <dt className="font-medium text-zinc-500">Received</dt>
          <dd>{formatDateTime(email.received_at)}</dd>
        </dl>
      </div>
      <div className="flex-1 overflow-y-auto p-5">
        <pre className="whitespace-pre-wrap break-words font-sans text-sm leading-relaxed text-zinc-800">
          {email.body || email.snippet || "(no body)"}
        </pre>
      </div>
    </div>
  );
}
