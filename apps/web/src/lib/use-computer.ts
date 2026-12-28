"use client";

import { useCallback, useEffect, useState } from "react";

import {
  ACTIVE_TASK_STATUSES,
  api,
  openEvents,
  type ComputerStatus,
  type Task,
  type TaskStep,
} from "@/lib/api";

type DetailedTask = Task & { steps: TaskStep[] };

// Browser tasks are the only kind that drives the computer.
const COMPUTER_TASK_KIND = "browser";
const POLL_MS = 5000;

type Live = { task: Task | null; step: TaskStep | null };

export type ComputerControls = {
  computer: ComputerStatus | null;
  task: Task | null;
  step: TaskStep | null;
  busy: boolean;
  error: string | null;
  start: () => Promise<void>;
  takeOver: () => Promise<void>;
  handBack: () => Promise<void>;
};

export function useComputer(enabled: boolean): ComputerControls {
  const [computer, setComputer] = useState<ComputerStatus | null>(null);
  const [live, setLive] = useState<Live>({ task: null, step: null });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refreshComputer = useCallback(async () => {
    try {
      setComputer(await api<ComputerStatus>("/api/computer"));
    } catch {}
  }, []);

  const loadTask = useCallback(async () => {
    try {
      const tasks = await api<Task[]>("/api/tasks?active=true");
      const task = tasks.find((t) => t.kind === COMPUTER_TASK_KIND) ?? null;
      if (!task) return setLive({ task: null, step: null });
      const detail = await api<DetailedTask>(`/api/tasks/${task.id}`);
      setLive({ task, step: detail.steps.at(-1) ?? null });
    } catch {}
  }, []);

  useEffect(() => {
    if (!enabled) return;
    const first = setTimeout(() => {
      refreshComputer();
      loadTask();
    }, 0);
    const poll = setInterval(refreshComputer, POLL_MS);
    const close = openEvents((e) => {
      if (e.type === "computer.status") setComputer(e.data);
      if (e.type === "task.updated" && e.data.task.kind === COMPUTER_TASK_KIND) {
        const t = e.data.task;
        setLive((prev) => {
          if (ACTIVE_TASK_STATUSES.includes(t.status)) {
            return { task: t, step: prev.task?.id === t.id ? prev.step : null };
          }
          return prev.task?.id === t.id ? { task: null, step: null } : prev;
        });
      }
      if (e.type === "task.step") {
        const s = e.data.step;
        setLive((prev) => (prev.task?.id === s.task_id ? { ...prev, step: s } : prev));
      }
    });
    return () => {
      clearTimeout(first);
      clearInterval(poll);
      close();
    };
  }, [enabled, refreshComputer, loadTask]);

  const run = useCallback(async (fn: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }, []);

  const start = useCallback(
    () => run(async () => setComputer(await api<ComputerStatus>("/api/computer/start", { method: "POST" }))),
    [run],
  );

  const takeOver = useCallback(
    () => run(async () => setComputer(await api<ComputerStatus>("/api/computer/takeover", { method: "POST" }))),
    [run],
  );

  // A task waiting for the user continues and gets control back in one step; otherwise just release.
  const task = live.task;
  const handBack = useCallback(
    () =>
      run(async () => {
        if (task?.status === "waiting_user") {
          await api<Task>(`/api/tasks/${task.id}/resume`, { method: "POST", body: "{}" });
          await refreshComputer();
        } else {
          setComputer(await api<ComputerStatus>("/api/computer/release", { method: "POST" }));
        }
      }),
    [run, task, refreshComputer],
  );

  return { computer, task: live.task, step: live.step, busy, error, start, takeOver, handBack };
}
