"use client";

import { useEffect, useState } from "react";
import { Mail, RefreshCw } from "lucide-react";
import { api } from "@/lib/api";
import { useEmailStore } from "@/lib/store";
import { useWebSocket } from "@/lib/ws";
import { Button } from "@/components/ui/Button";
import { ConnectionStatus } from "@/components/ConnectionStatus";
import { ConnectGmailBanner } from "@/components/ConnectGmailBanner";
import { EmailList } from "@/components/EmailList";
import { EmailDetail } from "@/components/EmailDetail";
import { DraftEditor } from "@/components/DraftEditor";

export default function Page() {
  const { status } = useWebSocket();
  const emails = useEmailStore((s) => s.order.map((id) => s.emails[id]));
  const selectedId = useEmailStore((s) => s.selectedId);
  const select = useEmailStore((s) => s.select);
  const setSnapshot = useEmailStore((s) => s.setSnapshot);
  const upsert = useEmailStore((s) => s.upsert);

  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);

  useEffect(() => {
    let cancelled = false;
    api
      .listEmails()
      .then((list) => {
        if (!cancelled) setSnapshot(list);
      })
      .catch(() => {
        /* WS snapshot will likely cover */
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [setSnapshot]);

  useEffect(() => {
    if (!selectedId) return;
    api
      .getEmail(selectedId)
      .then((full) => upsert(full))
      .catch(() => {
        /* keep summary */
      });
  }, [selectedId, upsert]);

  const selected = selectedId
    ? emails.find((e) => e?.id === selectedId) ?? null
    : null;

  async function handleRefresh() {
    setRefreshing(true);
    try {
      await api.refresh();
    } catch {
      /* ignore */
    } finally {
      setRefreshing(false);
    }
  }

  return (
    <div className="flex h-screen flex-col bg-zinc-50">
      <header className="flex items-center justify-between border-b border-zinc-200 bg-white px-5 py-3 shadow-soft">
        <div className="flex items-center gap-2">
          <Mail size={18} className="text-zinc-700" />
          <h1 className="text-base font-semibold text-zinc-900">Email Agent</h1>
        </div>
        <div className="flex items-center gap-3">
          <Button
            variant="secondary"
            size="sm"
            onClick={handleRefresh}
            disabled={refreshing}
          >
            <RefreshCw
              size={14}
              className={refreshing ? "animate-spin" : ""}
            />
            Refresh
          </Button>
          <ConnectionStatus status={status} />
        </div>
      </header>

      <ConnectGmailBanner />

      <main className="flex-1 overflow-hidden">
        <div className="grid h-full grid-cols-1 lg:grid-cols-[360px_minmax(0,1fr)_400px]">
          <section className="overflow-y-auto border-b lg:border-b-0 lg:border-r border-zinc-200 bg-white">
            <EmailList
              emails={emails}
              selectedId={selectedId}
              loading={loading}
              onSelect={(id) => select(id)}
            />
          </section>
          <section className="overflow-hidden border-b lg:border-b-0 lg:border-r border-zinc-200 bg-white">
            <EmailDetail email={selected} />
          </section>
          <section className="overflow-hidden bg-white">
            <DraftEditor email={selected} />
          </section>
        </div>
      </main>
    </div>
  );
}
