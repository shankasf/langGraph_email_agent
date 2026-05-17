"use client";

import type { WsStatus } from "@/lib/ws";

export function ConnectionStatus({ status }: { status: WsStatus }) {
  const isOpen = status === "open";
  const isConnecting = status === "connecting";
  const label = isOpen
    ? "Connected"
    : isConnecting
      ? "Connecting…"
      : "Disconnected / reconnecting…";
  const dot = isOpen
    ? "bg-emerald-500"
    : isConnecting
      ? "bg-amber-400 animate-pulse"
      : "bg-red-500";
  return (
    <div className="inline-flex items-center gap-2 rounded-full bg-white border border-zinc-200 px-2.5 py-1 text-xs text-zinc-600 shadow-soft">
      <span className={`inline-block h-2 w-2 rounded-full ${dot}`} />
      <span>{label}</span>
    </div>
  );
}
