"use client";

import type { ComputerStatus, QuestionKind, Task, TaskStep } from "@/lib/api";
import type { ComputerControls } from "@/lib/use-computer";

const STATUS_TEXT: Record<ComputerStatus["status"], string> = {
  none: "Not set up yet",
  starting: "Starting your computer...",
  ready: "Ready",
  stopped: "Sleeping",
  error: "Something went wrong",
};

const NEEDS_YOU: Partial<Record<QuestionKind, string>> = {
  login: "Take over to sign in",
  otp: "Take over to enter the OTP",
  captcha: "Take over to solve the captcha",
  payment: "Take over to review and pay",
};

function stepText(step: TaskStep | null): string {
  const a = step?.action;
  if (!a) return "Starting...";
  if (a.thought) return a.thought;
  if (a.action === "user_reply") return "Continuing after your input";
  return a.action ?? "Working...";
}

function AgentStatus({ task, step }: { task: Task; step: TaskStep | null }) {
  let label: string;
  let detail: string | null = null;
  switch (task.status) {
    case "queued":
      label = "Queued";
      detail = task.goal;
      break;
    case "running":
      label = "Working";
      detail = stepText(step);
      break;
    case "waiting_approval":
      label = "Waiting for your approval";
      detail = "Check the card in the chat";
      break;
    default:
      label = task.question ? (NEEDS_YOU[task.question.kind] ?? "Waiting for you") : "Waiting for you";
      detail = task.question?.text ?? null;
  }
  return (
    <div className="pointer-events-none absolute inset-x-3 bottom-3 flex items-start gap-2 rounded-lg bg-stone-900/85 px-3 py-2 text-xs text-white shadow">
      {task.status === "running" && (
        <span className="mt-0.5 inline-block size-3 shrink-0 animate-spin rounded-full border-2 border-white/30 border-t-white" />
      )}
      <div className="min-w-0">
        <span className="font-medium">{label}</span>
        {detail && <p className="line-clamp-2 text-stone-300">{detail}</p>}
      </div>
    </div>
  );
}

export function LiveView({ controls }: { controls: ComputerControls }) {
  const { computer, task, step, busy, error, start, takeOver, handBack } = controls;
  const ready = computer?.status === "ready";
  const inControl = ready && computer.user_control;
  const waitingForUser = task?.status === "waiting_user";
  const needsHands = waitingForUser && !!task.question && task.question.kind in NEEDS_YOU;

  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-center justify-between gap-3">
        <div className="min-w-0">
          <h2 className="font-semibold">Your computer</h2>
          <p className="truncate text-sm text-muted">
            {computer ? STATUS_TEXT[computer.status] : "Checking..."}
            {(error ?? computer?.last_error) && (
              <span className="ml-2 text-red-700">{error ?? computer?.last_error}</span>
            )}
          </p>
        </div>
        <div className="flex shrink-0 gap-2">
          {inControl ? (
            <button
              onClick={handBack}
              disabled={busy}
              className="rounded-full bg-accent px-4 py-2 text-sm text-white disabled:opacity-50"
            >
              {waitingForUser ? "Done, continue" : "Hand back"}
            </button>
          ) : ready ? (
            <button
              onClick={takeOver}
              disabled={busy}
              className={`rounded-full px-4 py-2 text-sm disabled:opacity-50 ${
                needsHands ? "bg-accent text-white" : "border border-border"
              }`}
            >
              Take over
            </button>
          ) : (
            computer?.status !== "starting" && (
              <button
                onClick={start}
                disabled={busy}
                className="rounded-full bg-foreground px-4 py-2 text-sm text-background disabled:opacity-50"
              >
                {busy ? "Starting..." : "Start computer"}
              </button>
            )
          )}
        </div>
      </div>

      <div
        className={`relative aspect-[16/10] w-full overflow-hidden rounded-xl border bg-stone-900 ${
          inControl ? "border-accent ring-2 ring-accent" : "border-border"
        }`}
      >
        {ready && computer.vnc_url ? (
          // view_only is part of the URL, so switching control reconnects noVNC in the new mode.
          <iframe key={computer.vnc_url} src={computer.vnc_url} title="Live view of your computer" className="h-full w-full" />
        ) : (
          <div className="flex h-full items-center justify-center text-sm text-stone-400">
            {computer?.status === "starting" ? "Booting..." : "Computer is not running"}
          </div>
        )}
        {inControl && (
          <div className="pointer-events-none absolute left-3 top-3 rounded-full bg-accent px-3 py-1 text-xs text-white">
            You are in control. The agent is paused.
          </div>
        )}
        {ready && !inControl && task && <AgentStatus task={task} step={step} />}
      </div>
    </div>
  );
}
