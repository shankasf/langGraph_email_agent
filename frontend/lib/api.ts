import { API_BASE } from "./env";
import type {
  ApproveBody,
  EditBody,
  EmailSummary,
  RejectBody,
  AuthStatus,
} from "./types";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
    cache: "no-store",
  });
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(`${res.status} ${res.statusText}: ${text}`);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export const api = {
  listEmails: () => request<EmailSummary[]>("/api/emails"),
  getEmail: (id: string) => request<EmailSummary>(`/api/emails/${id}`),
  approve: (id: string, body: ApproveBody = {}) =>
    request<EmailSummary>(`/api/emails/${id}/approve`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  edit: (id: string, body: EditBody) =>
    request<EmailSummary>(`/api/emails/${id}/edit`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  reject: (id: string, body: RejectBody = {}) =>
    request<EmailSummary>(`/api/emails/${id}/reject`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  refresh: () =>
    request<{ ok: boolean }>("/api/refresh", { method: "POST" }),
  authStatus: () => request<AuthStatus>("/api/auth/google/status"),
  loginUrl: () => `${API_BASE}/api/auth/google/login`,
  disconnect: () =>
    request<{ disconnected: boolean }>("/api/auth/google/disconnect", {
      method: "POST",
    }),
};
