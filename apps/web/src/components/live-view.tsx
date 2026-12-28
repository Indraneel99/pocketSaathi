"use client";

import type { ComputerStatus, QuestionKind, Task, TaskStep } from "@/lib/api";
import type { I18nKey } from "@/lib/i18n";
import { useT } from "@/lib/language-context";
import type { ComputerControls } from "@/lib/use-computer";

const STATUS_KEYS: Record<ComputerStatus["status"], I18nKey> = {
  none: "computerNone",
  starting: "computerStarting",
  ready: "computerReady",
  stopped: "computerStopped",
  error: "computerError",
};

const NEEDS_YOU: Partial<Record<QuestionKind, I18nKey>> = {
  login: "takeOverLogin",
  otp: "takeOverOtp",
  captcha: "takeOverCaptcha",
  payment: "takeOverPayment",
};

function stepText(step: TaskStep | null, t: (key: I18nKey) => string): string {
  const a = step?.action;
  if (!a) return t("startingStep");
  if (a.thought) return a.thought;
  if (a.action === "user_reply") return t("continuing");
  return a.action ?? t("working");
}

function AgentStatus({ task, step }: { task: Task; step: TaskStep | null }) {
  const t = useT();
  let label: string;
  let detail: string | null = null;
  switch (task.status) {
    case "queued":
      label = t("queued");
      detail = task.goal;
      break;
    case "running":
      label = t("working");
      detail = stepText(step, t);
      break;
    case "waiting_approval":
      label = t("waitingApproval");
      detail = t("checkCard");
      break;
    default: {
      const key = task.question ? NEEDS_YOU[task.question.kind] : undefined;
      label = key ? t(key) : t("waitingForYou");
      detail = task.question?.text ?? null;
    }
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
  const t = useT();
  const { computer, task, step, busy, error, start, takeOver, handBack } = controls;
  const ready = computer?.status === "ready";
  const inControl = ready && computer.user_control;
  const waitingForUser = task?.status === "waiting_user";
  const needsHands = waitingForUser && !!task.question && task.question.kind in NEEDS_YOU;

  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-center justify-between gap-3">
        <div className="min-w-0">
          <h2 className="font-semibold">{t("yourComputer")}</h2>
          <p className="truncate text-sm text-muted">
            {computer ? t(STATUS_KEYS[computer.status]) : t("checking")}
            {(error || computer?.status === "error" || computer?.last_error) && (
              <span className="ml-2 text-red-700">{t("computerCouldNotStart")}</span>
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
              {waitingForUser ? t("doneContinue") : t("handBack")}
            </button>
          ) : ready ? (
            <button
              onClick={takeOver}
              disabled={busy}
              className={`rounded-full px-4 py-2 text-sm disabled:opacity-50 ${
                needsHands ? "bg-accent text-white" : "border border-border"
              }`}
            >
              {t("takeOver")}
            </button>
          ) : (
            computer?.status !== "starting" && (
              <button
                onClick={start}
                disabled={busy}
                className="rounded-full bg-foreground px-4 py-2 text-sm text-background disabled:opacity-50"
              >
                {busy ? t("starting") : t("startComputer")}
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
          <iframe key={computer.vnc_url} src={computer.vnc_url} title={t("liveViewTitle")} className="h-full w-full" />
        ) : (
          <div className="flex h-full items-center justify-center text-sm text-stone-400">
            {computer?.status === "starting" ? t("booting") : t("computerNotRunning")}
          </div>
        )}
        {inControl && (
          <div className="pointer-events-none absolute left-3 top-3 rounded-full bg-accent px-3 py-1 text-xs text-white">
            {t("inControl")}
          </div>
        )}
        {ready && !inControl && task && <AgentStatus task={task} step={step} />}
      </div>
    </div>
  );
}
