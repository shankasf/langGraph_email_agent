"use client";

import { useEffect, useRef, useState } from "react";
import { WS_BASE } from "./env";
import { useEmailStore } from "./store";
import type { EmailSummary, WsEvent } from "./types";

export type WsStatus = "connecting" | "open" | "closed";

const BACKOFFS = [1000, 2000, 4000, 8000, 16000, 30000];

export function useWebSocket(): { status: WsStatus; reconnect: () => void } {
  const [status, setStatus] = useState<WsStatus>("connecting");
  const wsRef = useRef<WebSocket | null>(null);
  const attemptRef = useRef(0);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const closedManually = useRef(false);
  const reconnectFlag = useRef(0);

  useEffect(() => {
    const { setSnapshot, upsert, patch } = useEmailStore.getState();
    closedManually.current = false;

    function connect() {
      setStatus("connecting");
      const url = `${WS_BASE}/ws`;
      let ws: WebSocket;
      try {
        ws = new WebSocket(url);
      } catch {
        scheduleReconnect();
        return;
      }
      wsRef.current = ws;

      ws.onopen = () => {
        attemptRef.current = 0;
        setStatus("open");
      };

      ws.onmessage = (ev) => {
        let msg: WsEvent;
        try {
          msg = JSON.parse(ev.data) as WsEvent;
        } catch {
          return;
        }
        switch (msg.type) {
          case "snapshot":
            setSnapshot(msg.data as EmailSummary[]);
            break;
          case "email.received":
          case "email.processed":
            upsert(msg.data as EmailSummary);
            break;
          case "email.updated": {
            const d = msg.data as Partial<EmailSummary> & { id: string };
            patch(d.id, d);
            break;
          }
          case "email.sent": {
            const d = msg.data as Partial<EmailSummary> & { id: string };
            patch(d.id, { ...d, status: "sent" });
            break;
          }
          case "email.skipped": {
            const d = msg.data as Partial<EmailSummary> & { id: string };
            patch(d.id, { ...d, status: "skipped" });
            break;
          }
        }
      };

      ws.onerror = () => {
        try {
          ws.close();
        } catch {
          /* ignore */
        }
      };

      ws.onclose = () => {
        setStatus("closed");
        if (!closedManually.current) scheduleReconnect();
      };
    }

    function scheduleReconnect() {
      const delay = BACKOFFS[Math.min(attemptRef.current, BACKOFFS.length - 1)];
      attemptRef.current += 1;
      timerRef.current = setTimeout(connect, delay);
    }

    connect();

    return () => {
      closedManually.current = true;
      if (timerRef.current) clearTimeout(timerRef.current);
      if (wsRef.current) {
        try {
          wsRef.current.close();
        } catch {
          /* ignore */
        }
      }
    };
    // re-run when reconnect() is called
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reconnectFlag.current]);

  return {
    status,
    reconnect: () => {
      attemptRef.current = 0;
      if (timerRef.current) clearTimeout(timerRef.current);
      if (wsRef.current) {
        try {
          wsRef.current.close();
        } catch {
          /* ignore */
        }
      }
      reconnectFlag.current += 1;
      setStatus("connecting");
    },
  };
}
