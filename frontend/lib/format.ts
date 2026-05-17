import type { Priority } from "./types";

export function formatSender(addr: string): string {
  if (!addr) return "";
  const match = addr.match(/^\s*"?([^"<]+?)"?\s*<.+>\s*$/);
  if (match) return match[1].trim();
  const at = addr.indexOf("@");
  return at > 0 ? addr.slice(0, at) : addr;
}

export function formatDate(ts: number): string {
  if (!ts) return "";
  const ms = ts < 1e12 ? ts * 1000 : ts;
  const d = new Date(ms);
  const now = new Date();
  const sameDay =
    d.getFullYear() === now.getFullYear() &&
    d.getMonth() === now.getMonth() &&
    d.getDate() === now.getDate();
  if (sameDay) {
    return d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  }
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

export function formatDateTime(ts: number): string {
  if (!ts) return "";
  const ms = ts < 1e12 ? ts * 1000 : ts;
  return new Date(ms).toLocaleString();
}

const RANK: Record<Priority, number> = {
  Urgent: 0,
  High: 1,
  Normal: 2,
  Low: 3,
};

export function priorityRank(p?: Priority): number {
  return p ? RANK[p] : 4;
}
