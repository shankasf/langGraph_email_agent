import type { Status } from "@/lib/types";

const STYLES: Record<Status, string> = {
  new: "bg-zinc-100 text-zinc-700",
  triaged: "bg-blue-100 text-blue-700",
  drafted: "bg-violet-100 text-violet-700",
  awaiting_approval: "bg-amber-100 text-amber-800",
  approved: "bg-emerald-100 text-emerald-700",
  sent: "bg-emerald-700 text-white",
  skipped: "bg-zinc-200 text-zinc-500",
  error: "bg-red-100 text-red-700",
};

const LABELS: Record<Status, string> = {
  new: "New",
  triaged: "Triaged",
  drafted: "Drafted",
  awaiting_approval: "Awaiting Approval",
  approved: "Approved",
  sent: "Sent",
  skipped: "Skipped",
  error: "Error",
};

export function StatusPill({ status }: { status: Status }) {
  return (
    <span
      className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium ${STYLES[status]}`}
    >
      {LABELS[status]}
    </span>
  );
}
