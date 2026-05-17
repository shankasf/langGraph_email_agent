import { create } from "zustand";
import type { EmailSummary } from "./types";
import { priorityRank } from "./format";

interface EmailState {
  emails: Record<string, EmailSummary>;
  order: string[];
  selectedId: string | null;
  setSnapshot: (list: EmailSummary[]) => void;
  upsert: (email: Partial<EmailSummary> & { id: string }) => void;
  patch: (id: string, patch: Partial<EmailSummary>) => void;
  select: (id: string | null) => void;
  sortedList: () => EmailSummary[];
}

function sortIds(map: Record<string, EmailSummary>): string[] {
  return Object.values(map)
    .sort((a, b) => {
      const pr = priorityRank(a.priority) - priorityRank(b.priority);
      if (pr !== 0) return pr;
      return (b.received_at ?? 0) - (a.received_at ?? 0);
    })
    .map((e) => e.id);
}

export const useEmailStore = create<EmailState>((set, get) => ({
  emails: {},
  order: [],
  selectedId: null,
  setSnapshot: (list) => {
    const emails: Record<string, EmailSummary> = {};
    for (const e of list) emails[e.id] = e;
    set({ emails, order: sortIds(emails) });
  },
  upsert: (email) => {
    const current = get().emails;
    const existing = current[email.id];
    const merged: EmailSummary = {
      ...(existing ?? ({} as EmailSummary)),
      ...email,
    } as EmailSummary;
    const emails = { ...current, [email.id]: merged };
    set({ emails, order: sortIds(emails) });
  },
  patch: (id, patch) => {
    const current = get().emails;
    const existing = current[id];
    if (!existing) return;
    const emails = { ...current, [id]: { ...existing, ...patch } };
    set({ emails, order: sortIds(emails) });
  },
  select: (id) => set({ selectedId: id }),
  sortedList: () => {
    const { emails, order } = get();
    return order.map((id) => emails[id]).filter(Boolean);
  },
}));
