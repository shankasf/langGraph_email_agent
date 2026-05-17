"use client";

import { useEffect, useState } from "react";
import { Check, PencilLine, X, Sparkles } from "lucide-react";
import type { EmailSummary } from "@/lib/types";
import { api } from "@/lib/api";
import { Button } from "./ui/Button";
import { Input } from "./ui/Input";
import { Textarea } from "./ui/Textarea";
import { EmptyState } from "./EmptyState";
import { PriorityBadge } from "./PriorityBadge";

interface Props {
  email: EmailSummary | null;
}

type Action = "approve" | "edit" | "reject" | null;

export function DraftEditor({ email }: Props) {
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [pending, setPending] = useState<Action>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setSubject(email?.draft_subject ?? "");
    setBody(email?.draft ?? "");
    setError(null);
  }, [email?.id, email?.draft_subject, email?.draft]);

  if (!email) {
    return (
      <EmptyState
        icon={<Sparkles size={28} />}
        title="No draft selected"
        description="Once an email is triaged and drafted, you can review and approve it here."
      />
    );
  }

  const hasDraft =
    email.status !== "skipped" && email.status !== "triaged" && body.length > 0;
  const isTerminal = email.status === "sent";
  const disabled = !hasDraft || isTerminal || pending !== null;

  async function run(action: Action, fn: () => Promise<unknown>) {
    setPending(action);
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Action failed");
    } finally {
      setPending(null);
    }
  }

  return (
    <div className="flex h-full flex-col">
      <div className="border-b border-zinc-100 p-5">
        <div className="flex items-center gap-2">
          <PriorityBadge priority={email.priority} />
          <span className="text-xs text-zinc-500">Triage reasoning</span>
        </div>
        <p className="mt-2 text-sm text-zinc-700 leading-relaxed">
          {email.reason || "No reasoning provided."}
        </p>
      </div>

      <div className="flex-1 overflow-y-auto p-5 space-y-4">
        <div>
          <label className="block text-xs font-medium text-zinc-500 mb-1">
            Subject
          </label>
          <Input
            value={subject}
            placeholder="Reply subject"
            onChange={(e) => setSubject(e.target.value)}
            disabled={isTerminal}
          />
        </div>
        <div>
          <label className="block text-xs font-medium text-zinc-500 mb-1">
            Draft body
          </label>
          <Textarea
            value={body}
            placeholder={
              email.status === "skipped"
                ? "This email was skipped — no reply needed."
                : "Awaiting draft from agent…"
            }
            onChange={(e) => setBody(e.target.value)}
            disabled={isTerminal}
            rows={14}
          />
        </div>
        {error ? (
          <p className="text-xs text-red-600">{error}</p>
        ) : null}
      </div>

      <div className="border-t border-zinc-100 p-4 flex flex-wrap items-center gap-2">
        <Button
          variant="success"
          disabled={disabled}
          onClick={() =>
            run("approve", () =>
              api.approve(email.id, { draft_subject: subject, draft_body: body }),
            )
          }
        >
          <Check size={14} />
          {pending === "approve" ? "Sending…" : "Approve & Send"}
        </Button>
        <Button
          variant="secondary"
          disabled={disabled}
          onClick={() =>
            run("edit", () =>
              api.edit(email.id, { draft_subject: subject, draft_body: body }),
            )
          }
        >
          <PencilLine size={14} />
          {pending === "edit" ? "Saving…" : "Save Edit & Re-review"}
        </Button>
        <Button
          variant="danger"
          disabled={isTerminal || pending !== null}
          onClick={() => run("reject", () => api.reject(email.id, {}))}
        >
          <X size={14} />
          {pending === "reject" ? "Rejecting…" : "Reject"}
        </Button>
      </div>
    </div>
  );
}
