import type { Priority } from "@/lib/types";

const STYLES: Record<Priority, string> = {
  Urgent: "bg-red-600 text-white",
  High: "bg-orange-500 text-white",
  Normal: "bg-blue-500 text-white",
  Low: "bg-zinc-400 text-white",
};

export function PriorityBadge({ priority }: { priority?: Priority }) {
  if (!priority) {
    return (
      <span className="inline-flex items-center rounded-md bg-zinc-200 text-zinc-600 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide">
        —
      </span>
    );
  }
  return (
    <span
      className={`inline-flex items-center rounded-md px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${STYLES[priority]}`}
    >
      {priority}
    </span>
  );
}
