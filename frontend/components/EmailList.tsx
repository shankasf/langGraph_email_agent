"use client";

import { Inbox } from "lucide-react";
import type { EmailSummary } from "@/lib/types";
import { EmailListItem } from "./EmailListItem";
import { EmptyState } from "./EmptyState";
import { Skeleton } from "./ui/Skeleton";

interface Props {
  emails: EmailSummary[];
  selectedId: string | null;
  loading: boolean;
  onSelect: (id: string) => void;
}

export function EmailList({ emails, selectedId, loading, onSelect }: Props) {
  if (loading) {
    return (
      <div className="flex flex-col gap-3 p-4">
        {Array.from({ length: 6 }).map((_, i) => (
          <div key={i} className="space-y-2">
            <Skeleton className="h-3 w-24" />
            <Skeleton className="h-4 w-3/4" />
            <Skeleton className="h-3 w-full" />
          </div>
        ))}
      </div>
    );
  }

  if (!emails.length) {
    return (
      <EmptyState
        icon={<Inbox size={28} />}
        title="No emails yet"
        description="Incoming emails will appear here as soon as the backend picks them up."
      />
    );
  }

  return (
    <div className="flex flex-col">
      {emails.map((e) => (
        <EmailListItem
          key={e.id}
          email={e}
          selected={selectedId === e.id}
          onSelect={onSelect}
        />
      ))}
    </div>
  );
}
