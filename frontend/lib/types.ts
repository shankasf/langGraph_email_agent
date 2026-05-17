export type Priority = "Urgent" | "High" | "Normal" | "Low";

export type Status =
  | "new"
  | "triaged"
  | "drafted"
  | "awaiting_approval"
  | "approved"
  | "sent"
  | "skipped"
  | "error";

export interface EmailSummary {
  id: string;
  thread_id: string;
  from_addr: string;
  to_addr?: string;
  subject: string;
  snippet?: string;
  body?: string;
  received_at: number;
  category?: string;
  priority?: Priority;
  needs_reply?: boolean;
  reason?: string;
  status: Status;
  draft_subject?: string;
  draft?: string;
  sent_message_id?: string;
}

export interface WsEvent<T = unknown> {
  type:
    | "snapshot"
    | "email.received"
    | "email.processed"
    | "email.updated"
    | "email.sent"
    | "email.skipped";
  data: T;
  ts: number;
}

export interface ApproveBody {
  draft_subject?: string;
  draft_body?: string;
}

export interface EditBody {
  draft_subject?: string;
  draft_body: string;
}

export interface RejectBody {
  reason?: string;
}

export interface AuthStatus {
  connected: boolean;
  email?: string;
  redirect_uri?: string;
  error?: string;
}
