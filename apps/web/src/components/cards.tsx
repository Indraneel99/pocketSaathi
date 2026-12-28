"use client";

import { FormEvent, useState } from "react";

import {
  api,
  type Approval,
  type ApprovalDecision,
  type ComputerStatus,
  type Message,
  type Suggestion,
  type Task,
} from "@/lib/api";
import type { I18nKey } from "@/lib/i18n";
import { useT } from "@/lib/language-context";

const CARD_KIND_KEYS: Record<string, I18nKey> = {
  question: "question",
  login: "login",
  otp: "otp",
  captcha: "captcha",
  payment: "payment",
  permission: "permission",
  takeover: "access",
  other: "access",
};

const TAKE_OVER_KINDS = new Set(["login", "otp", "captcha", "payment", "takeover"]);

export type AccessResolution = "replied" | "cancelled" | "took_over";

function conflictTitles(approval: Approval | null): string | null {
  const conflicts = approval?.preview?.conflicts;
  if (!Array.isArray(conflicts) || conflicts.length === 0) return null;
  const titles = conflicts
    .map((item) =>
      item && typeof item === "object" && "title" in item ? String((item as { title: unknown }).title) : "",
    )
    .filter(Boolean);
  return titles.length ? titles.join(", ") : null;
}

function previewText(value: unknown): string | null {
  if (value == null || value === "") return null;
  if (Array.isArray(value)) return value.map(String).filter(Boolean).join(", ") || null;
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function ApprovalPreview({ approval }: { approval: Approval }) {
  const t = useT();
  const preview = approval.preview ?? {};
  const kind = String(preview.kind ?? "");
  const screenshot = typeof preview.screenshot_url === "string" ? preview.screenshot_url : null;
  const rows: { label: string; value: string }[] = [];

  if (kind === "email") {
    const to = previewText(preview.to);
    const subject = previewText(preview.subject);
    if (to) rows.push({ label: t("previewTo"), value: to });
    if (subject) rows.push({ label: t("previewSubject"), value: subject });
  } else if (kind === "event" || kind === "event_delete") {
    const title = previewText(preview.title);
    const start = previewText(preview.start);
    const end = previewText(preview.end);
    const location = previewText(preview.location);
    if (title) rows.push({ label: t("previewSubject"), value: title });
    if (start || end) rows.push({ label: t("previewWhen"), value: [start, end].filter(Boolean).join(" – ") });
    if (location) rows.push({ label: t("previewLocation"), value: location });
  } else if (kind === "event_update") {
    const title = previewText(preview.title);
    if (title) rows.push({ label: t("previewSubject"), value: title });
    const changes = preview.changes;
    if (changes && typeof changes === "object") {
      rows.push({ label: t("previewWhen"), value: previewText(changes) ?? "" });
    }
  } else if (kind === "browser") {
    const page = previewText(preview.page_title) || previewText(preview.page_url);
    const element = previewText(preview.element);
    const action = previewText(preview.action);
    if (page) rows.push({ label: t("previewPage"), value: page });
    if (element || action) {
      rows.push({ label: t("previewElement"), value: [action, element].filter(Boolean).join(" · ") });
    }
  }

  const body = kind === "email" ? previewText(preview.body) : null;
  if (!screenshot && rows.length === 0 && !body) return null;

  return (
    <div className="mt-2 rounded-xl border border-border bg-stone-50 p-2 text-xs">
      {screenshot && (
        // Preview is a same-origin screenshot of the user's computer, not model input.
        // eslint-disable-next-line @next/next/no-img-element
        <img src={screenshot} alt="" className="mb-2 max-h-48 w-full rounded-lg object-cover object-top" />
      )}
      {rows.map((row) => (
        <p key={row.label} className="mt-1">
          <span className="font-medium text-muted">{row.label}: </span>
          {row.value}
        </p>
      ))}
      {body && (
        <pre className="mt-2 max-h-40 overflow-auto whitespace-pre-wrap font-sans text-xs">{body}</pre>
      )}
    </div>
  );
}

export function ApprovalCard({
  message,
  onResolved,
  onError,
}: {
  message: Message;
  onResolved: (approval: Approval) => void;
  onError: (message: string) => void;
}) {
  const t = useT();
  const approval = message.approval;
  const [busy, setBusy] = useState(false);
  const pending = approval?.status === "pending";
  const titles = conflictTitles(approval);

  async function decide(decision: ApprovalDecision) {
    if (!approval) return;
    setBusy(true);
    try {
      onResolved(
        await api<Approval>(`/api/approvals/${approval.id}`, {
          method: "POST",
          body: JSON.stringify({ decision }),
        }),
      );
    } catch (err) {
      onError(err instanceof Error ? err.message : t("approvalFailed"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <p className="mb-1 text-xs font-medium text-muted">{t("approval")}</p>
      <p className="whitespace-pre-wrap">{approval?.summary_localized || message.content}</p>
      {approval && <ApprovalPreview approval={approval} />}
      {titles ? (
        <p className="mt-1 text-xs font-medium text-orange-800">{t("conflictWarning", { titles })}</p>
      ) : null}
      {pending ? (
        <div className="mt-2 flex flex-wrap gap-2">
          <button
            type="button"
            disabled={busy}
            onClick={() => void decide("allow_once")}
            className="rounded-full bg-foreground px-3 py-1 text-xs text-background disabled:opacity-50"
          >
            {t("allowOnce")}
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => void decide("allow_task")}
            className="rounded-full border border-border px-3 py-1 text-xs disabled:opacity-50"
          >
            {t("allowForTask")}
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => void decide("deny")}
            className="rounded-full border border-border px-3 py-1 text-xs disabled:opacity-50"
          >
            {t("deny")}
          </button>
        </div>
      ) : (
        approval?.status && (
          <p className="mt-1 text-xs text-muted">
            {approval.status === "denied" ? t("denied") : approval.status === "failed" ? t("failed") : t("allowed")}
          </p>
        )
      )}
    </>
  );
}

export function AccessCard({
  message,
  task,
  resolution,
  onResolved,
  onError,
  onTakeOver,
  onReplyFocus,
}: {
  message: Message;
  task: Task | null;
  resolution: AccessResolution | null;
  onResolved: (resolution: AccessResolution) => void;
  onError: (message: string) => void;
  onTakeOver: () => void;
  onReplyFocus: () => void;
}) {
  const t = useT();
  const kind = String(message.meta?.kind ?? "question");
  const taskId = typeof message.meta?.task_id === "string" ? message.meta.task_id : task?.id ?? null;
  const waiting = !task || task.status === "waiting_user";
  const pending = !resolution && waiting;
  const [busy, setBusy] = useState(false);
  const [replying, setReplying] = useState(false);
  const [reply, setReply] = useState("");
  const showTakeOver = TAKE_OVER_KINDS.has(kind);

  async function takeOver() {
    setBusy(true);
    try {
      const computer = await api<ComputerStatus>("/api/computer");
      if (computer.status !== "ready") {
        await api<ComputerStatus>("/api/computer/start", { method: "POST" });
      }
      await api<ComputerStatus>("/api/computer/takeover", { method: "POST" });
      onTakeOver();
      onResolved("took_over");
    } catch (err) {
      onError(err instanceof Error ? err.message : t("accessFailed"));
    } finally {
      setBusy(false);
    }
  }

  async function sendReply(e: FormEvent) {
    e.preventDefault();
    if (!taskId || !reply.trim()) return;
    setBusy(true);
    try {
      await api<Task>(`/api/tasks/${taskId}/resume`, {
        method: "POST",
        body: JSON.stringify({ reply: reply.trim() }),
      });
      onResolved("replied");
    } catch (err) {
      onError(err instanceof Error ? err.message : t("accessFailed"));
    } finally {
      setBusy(false);
    }
  }

  async function cancel() {
    setBusy(true);
    try {
      if (taskId) {
        await api<Task>(`/api/tasks/${taskId}/cancel`, { method: "POST" });
      }
      onResolved("cancelled");
    } catch (err) {
      onError(err instanceof Error ? err.message : t("accessFailed"));
    } finally {
      setBusy(false);
    }
  }

  const resolvedLabel =
    resolution === "cancelled" || task?.status === "cancelled"
      ? t("cancelledTask")
      : resolution === "took_over"
        ? t("tookOver")
        : resolution === "replied" || (task && task.status !== "waiting_user" && task.status !== "waiting_approval")
          ? t("replied")
          : null;

  return (
    <>
      <p className="mb-1 text-xs font-medium text-muted">{t(CARD_KIND_KEYS[kind] ?? "access")}</p>
      <p className="whitespace-pre-wrap">{message.content}</p>
      {pending ? (
        <div className="mt-2 flex flex-col gap-2">
          <div className="flex flex-wrap gap-2">
            {showTakeOver && (
              <button
                type="button"
                disabled={busy}
                onClick={() => void takeOver()}
                className="rounded-full bg-accent px-3 py-1 text-xs text-white disabled:opacity-50"
              >
                {t("takeOver")}
              </button>
            )}
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                if (taskId) setReplying(true);
                else onReplyFocus();
              }}
              className="rounded-full bg-foreground px-3 py-1 text-xs text-background disabled:opacity-50"
            >
              {t("reply")}
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => void cancel()}
              className="rounded-full border border-border px-3 py-1 text-xs disabled:opacity-50"
            >
              {t("cancel")}
            </button>
          </div>
          {replying && taskId && (
            <form onSubmit={(e) => void sendReply(e)} className="flex gap-2">
              <input
                value={reply}
                onChange={(e) => setReply(e.target.value)}
                placeholder={t("replyPlaceholder")}
                className="flex-1 rounded-full border border-border bg-transparent px-3 py-1 text-xs"
              />
              <button
                type="submit"
                disabled={busy || !reply.trim()}
                className="rounded-full bg-foreground px-3 py-1 text-xs text-background disabled:opacity-50"
              >
                {t("sendReply")}
              </button>
            </form>
          )}
        </div>
      ) : (
        resolvedLabel && <p className="mt-1 text-xs text-muted">{resolvedLabel}</p>
      )}
    </>
  );
}

export function SuggestionCard({
  suggestion,
  onResolved,
  onError,
}: {
  suggestion: Suggestion;
  onResolved: (suggestion: Suggestion) => void;
  onError: (message: string) => void;
}) {
  const t = useT();
  const [busy, setBusy] = useState(false);
  const pending = suggestion.status === "pending";

  async function decide(decision: "accept" | "dismiss") {
    setBusy(true);
    try {
      onResolved(
        await api<Suggestion>(`/api/suggestions/${suggestion.id}`, {
          method: "POST",
          body: JSON.stringify({ decision }),
        }),
      );
    } catch (err) {
      onError(err instanceof Error ? err.message : t("suggestionFailed"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <article className="max-w-[85%] rounded-2xl border border-border bg-card px-3 py-2 text-sm">
      <p className="mb-1 text-xs font-medium text-muted">{t("suggestion")}</p>
      <p className="whitespace-pre-wrap">{suggestion.summary_localized}</p>
      {pending ? (
        <div className="mt-2 flex flex-wrap gap-2">
          <button
            type="button"
            disabled={busy}
            onClick={() => void decide("accept")}
            className="rounded-full bg-foreground px-3 py-1 text-xs text-background disabled:opacity-50"
          >
            {t("accept")}
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => void decide("dismiss")}
            className="rounded-full border border-border px-3 py-1 text-xs disabled:opacity-50"
          >
            {t("dismiss")}
          </button>
        </div>
      ) : (
        <p className="mt-1 text-xs text-muted">
          {suggestion.status === "accepted" ? t("accepted") : t("dismissed")}
        </p>
      )}
    </article>
  );
}

export function isAccessCard(message: Message): boolean {
  const type = message.meta?.type;
  return type === "access" || type === "task_question";
}
