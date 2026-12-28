"use client";

import { useCallback, useEffect, useRef, useState } from "react";


import { ACTIVE_TASK_STATUSES, api, type Task, type TaskDetail, type TaskStep } from "@/lib/api";
import type { I18nKey } from "@/lib/i18n";
import { useT } from "@/lib/language-context";
import { useEvents } from "@/lib/use-events";

const STATUS_KEYS: Record<Task["status"], I18nKey> = {
  queued: "queued",
  running: "working",
  waiting_approval: "waitingApproval",
  waiting_user: "waitingForYou",
  done: "done",
  failed: "failed",
  cancelled: "cancelled",
};

const CHIP_CLASS: Record<Task["status"], string> = {
  queued: "bg-stone-100 text-stone-700",
  running: "bg-orange-100 text-orange-800",
  waiting_approval: "bg-amber-100 text-amber-900",
  waiting_user: "bg-amber-100 text-amber-900",
  done: "bg-emerald-100 text-emerald-800",
  failed: "bg-red-100 text-red-800",
  cancelled: "bg-stone-100 text-muted",
};

function activitySummary(details: Record<string, unknown> | null): string | null {
  if (!details) return null;
  const parts: string[] = [];
  for (const [key, value] of Object.entries(details)) {
    if (value == null || value === "") continue;
    const text = typeof value === "string" ? value : JSON.stringify(value);
    parts.push(`${key}: ${text.length > 80 ? `${text.slice(0, 77)}...` : text}`);
  }
  return parts.length ? parts.join(" · ") : null;
}

function outcomeText(step: TaskStep): string | null {
  const outcome = step.outcome;
  if (!outcome) return null;
  return outcome.message || outcome.error || (outcome.ok === false ? "failed" : null);
}

export function TaskPane({ chatId }: { chatId: string | null }) {
  const t = useT();
  const [tasks, setTasks] = useState<Task[]>([]);
  const [selected, setSelected] = useState<TaskDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const selectedId = useRef<string | null>(null);

  const openTask = useCallback(async (taskId: string) => {
    selectedId.current = taskId;
    setSelected(await api<TaskDetail>(`/api/tasks/${taskId}`));
  }, []);

  useEffect(() => {
    selectedId.current = null;
    let cancelled = false;
    (async () => {
      if (!chatId) {
        setTasks([]);
        setSelected(null);
        return;
      }
      const list = await api<Task[]>(`/api/tasks?chat_id=${chatId}`);
      if (cancelled) return;
      setTasks(list);
      const current = list.find((task) => ACTIVE_TASK_STATUSES.includes(task.status)) ?? list[0];
      if (!current) {
        setSelected(null);
        return;
      }
      selectedId.current = current.id;
      const detail = await api<TaskDetail>(`/api/tasks/${current.id}`);
      if (!cancelled) setSelected(detail);
    })().catch((e) => {
      if (!cancelled) setError(e instanceof Error ? e.message : t("loadTasks"));
    });
    return () => {
      cancelled = true;
    };
  }, [chatId]);

  useEvents(Boolean(chatId), (event) => {
    if (event.type === "task.updated" && event.data.task.chat_id === chatId) {
      const task = event.data.task;
      setTasks((prev) => {
        const next = prev.some((row) => row.id === task.id)
          ? prev.map((row) => (row.id === task.id ? task : row))
          : [task, ...prev];
        return next;
      });
      if (ACTIVE_TASK_STATUSES.includes(task.status) || selectedId.current === task.id) {
        void openTask(task.id).catch(() => undefined);
      }
    }
    if (event.type === "task.step") {
      const step = event.data.step;
      setSelected((prev) =>
        prev && prev.id === step.task_id
          ? {
              ...prev,
              steps: prev.steps.some((row) => row.id === step.id) ? prev.steps : [...prev.steps, step],
              step_count: Math.max(prev.step_count, step.index + 1),
            }
          : prev,
      );
    }
  });

  async function cancelSelected() {
    if (!selected) return;
    setCancelling(true);
    setError(null);
    try {
      const task = await api<Task>(`/api/tasks/${selected.id}/cancel`, { method: "POST" });
      setTasks((prev) => prev.map((row) => (row.id === task.id ? task : row)));
      await openTask(task.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : t("cancelTaskFailed"));
    } finally {
      setCancelling(false);
    }
  }

  if (!chatId) return <p className="p-4 text-sm text-muted">{t("selectChatTasks")}</p>;

  const canCancel = selected ? ACTIVE_TASK_STATUSES.includes(selected.status) : false;

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between gap-2 border-b border-border px-3 py-3">
        <h2 className="text-sm font-semibold">{t("tasks")}</h2>
        {canCancel && (
          <button
            type="button"
            onClick={() => void cancelSelected()}
            disabled={cancelling}
            className="rounded-full border border-border px-3 py-1 text-xs disabled:opacity-50"
          >
            {t("cancelTask")}
          </button>
        )}
      </div>
      <div className="flex-1 overflow-y-auto p-3">
        {tasks.length === 0 && <p className="text-sm text-muted">{t("noTasks")}</p>}
        <ul className="mb-3 flex flex-col gap-1">
          {tasks.map((task) => (
            <li key={task.id}>
              <button
                type="button"
                onClick={() => void openTask(task.id)}
                className={`w-full rounded-lg px-2 py-2 text-left text-sm ${
                  selected?.id === task.id ? "bg-orange-50" : "hover:bg-stone-100"
                }`}
              >
                <span className="block truncate font-medium">{task.goal}</span>
                <span className={`mt-1 inline-flex rounded-full px-2 py-0.5 text-[11px] ${CHIP_CLASS[task.status]}`}>
                  {t(STATUS_KEYS[task.status])}
                </span>
              </button>
            </li>
          ))}
        </ul>
        {selected && (
          <>
            {selected.status === "failed" && selected.error && (
              <p className="mb-3 text-xs text-red-700">{selected.error}</p>
            )}
            {selected.steps.length === 0 && <p className="mb-3 text-xs text-muted">{t("noSteps")}</p>}
            <ol className="flex flex-col gap-2">
              {selected.steps.map((step) => (
                <li key={step.id} className="rounded-lg border border-border px-3 py-2 text-xs">
                  <p className="font-medium">
                    {t("step", { n: step.index + 1 })}
                    {step.action?.action ? ` · ${step.action.action}` : ""}
                  </p>
                  {step.action?.thought && (
                    <p className="mt-1 text-muted">
                      {t("thought")}: {step.action.thought}
                    </p>
                  )}
                  {outcomeText(step) && (
                    <p className="mt-1">
                      {t("outcome")}: {outcomeText(step)}
                    </p>
                  )}
                  {step.screenshot_path && (
                    // Same-origin step thumbnail from the user's computer; cookies go with the request.
                    // eslint-disable-next-line @next/next/no-img-element
                    <img
                      src={step.screenshot_path}
                      alt=""
                      className="mt-2 max-h-28 w-full rounded-md object-cover object-top"
                    />
                  )}
                </li>
              ))}
            </ol>
            {selected.activity.length > 0 && (
              <section className="mt-4">
                <h3 className="mb-2 text-xs font-medium uppercase tracking-wide text-muted">{t("activityLog")}</h3>
                <ul className="flex flex-col gap-1">
                  {selected.activity.map((entry) => (
                    <li key={entry.id} className="rounded-md bg-stone-50 px-2 py-1 text-[11px] text-muted">
                      <span className="font-medium text-foreground">{entry.event}</span>
                      {activitySummary(entry.details) && <span> · {activitySummary(entry.details)}</span>}
                    </li>
                  ))}
                </ul>
              </section>
            )}
          </>
        )}
        {error && <p className="mt-2 text-xs text-red-700">{error}</p>}
      </div>
    </div>
  );
}
