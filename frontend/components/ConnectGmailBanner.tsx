"use client";

import { useEffect, useState } from "react";
import { Mail, Loader2 } from "lucide-react";
import { api } from "@/lib/api";
import type { AuthStatus } from "@/lib/types";

export function ConnectGmailBanner() {
  const [auth, setAuth] = useState<AuthStatus | null>(null);

  useEffect(() => {
    let cancelled = false;
    const tick = () =>
      api
        .authStatus()
        .then((s) => {
          if (!cancelled) setAuth(s);
        })
        .catch(() => {});
    tick();
    const id = setInterval(tick, 15000);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, []);

  if (!auth) {
    return (
      <div className="flex items-center gap-2 border-b border-zinc-200 bg-white px-5 py-2 text-xs text-zinc-500">
        <Loader2 size={12} className="animate-spin" />
        Checking Gmail connection…
      </div>
    );
  }

  if (auth.connected) {
    return (
      <div className="flex items-center justify-between border-b border-emerald-200 bg-emerald-50 px-5 py-2 text-xs text-emerald-900">
        <span className="flex items-center gap-2">
          <Mail size={12} /> Connected as <b>{auth.email}</b>
        </span>
        <button
          className="text-emerald-900/70 underline hover:text-emerald-900"
          onClick={async () => {
            await api.disconnect();
            setAuth({ connected: false });
          }}
        >
          Disconnect
        </button>
      </div>
    );
  }

  return (
    <div className="flex items-center justify-between border-b border-amber-200 bg-amber-50 px-5 py-3 text-sm text-amber-900">
      <span className="flex items-center gap-2">
        <Mail size={14} />
        Gmail isn’t connected. Authorize once to start triaging.
      </span>
      <a
        href={api.loginUrl()}
        className="rounded-md bg-amber-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-amber-700"
      >
        Connect Gmail
      </a>
    </div>
  );
}
