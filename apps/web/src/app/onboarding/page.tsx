"use client";

import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";

import {
  api,
  ApiError,
  LANGUAGES,
  openEvents,
  type ComputerStatus,
  type LanguageCode,
  type Me,
  type OnboardingProgress,
  type OnboardingStatus,
} from "@/lib/api";
import { t, type I18nKey } from "@/lib/i18n";

const PREFS_KEY = "ps_onboarding_prefs";

const SETUP_STEPS: { id: "computer" | "inbox" | "calendar" | "memory"; label: I18nKey }[] = [
  { id: "computer", label: "setupComputer" },
  { id: "inbox", label: "setupInbox" },
  { id: "calendar", label: "setupCalendar" },
  { id: "memory", label: "setupMemory" },
];

type StepState = "pending" | "active" | "done" | "error";

function computerState(status: ComputerStatus["status"] | undefined): StepState {
  if (status === "ready" || status === "stopped") return "done";
  if (status === "error") return "error";
  if (status === "starting") return "active";
  return "pending";
}

function progressState(
  id: "inbox" | "calendar" | "memory",
  steps: OnboardingStatus["steps"],
  indexed: boolean,
): StepState {
  if (indexed) return "done";
  const row = steps[id];
  if (!row) return "pending";
  if (row.status === "done") return "done";
  if (row.status === "error") return "error";
  return "active";
}

function StepRow({ label, state, detail }: { label: string; state: StepState; detail?: string | null }) {
  const mark = state === "done" ? "✓" : state === "error" ? "!" : state === "active" ? "…" : "·";
  return (
    <li className="flex items-start gap-3 rounded-xl border border-border bg-card px-4 py-3">
      <span
        className={`mt-0.5 flex size-6 shrink-0 items-center justify-center rounded-full text-sm ${
          state === "done"
            ? "bg-orange-50 text-accent"
            : state === "error"
              ? "bg-red-50 text-red-700"
              : "bg-stone-100 text-muted"
        }`}
      >
        {mark}
      </span>
      <div>
        <p className="font-medium">{label}</p>
        {detail && <p className="text-sm text-muted">{detail}</p>}
      </div>
    </li>
  );
}

export default function Onboarding() {
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const [language, setLanguage] = useState<LanguageCode>("en-IN");
  const [voice, setVoice] = useState(true);
  const [phase, setPhase] = useState<"prefs" | "setup">("prefs");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [status, setStatus] = useState<OnboardingStatus | null>(null);
  const [computer, setComputer] = useState<ComputerStatus | null>(null);
  const finishing = useRef(false);

  useEffect(() => {
    api<Me>("/api/me")
      .then((m) => {
        if (m.onboarded) {
          router.replace("/app");
          return;
        }
        setMe(m);
        setLanguage(m.default_language);
        if (sessionStorage.getItem(PREFS_KEY) === "1") setPhase("setup");
      })
      .catch((e) => {
        if (e instanceof ApiError && e.status === 401) router.replace("/");
      });
  }, [router]);

  useEffect(() => {
    if (phase !== "setup") return;
    let cancelled = false;
    let startedIndex = false;
    let startedComputer = false;

    async function refresh() {
      try {
        const next = await api<OnboardingStatus>("/api/onboarding");
        if (cancelled) return;
        setStatus(next);
        setComputer((prev) =>
          prev?.status === "error" && next.computer.status === "none" ? prev : next.computer,
        );
        if (!startedIndex && !next.indexed) {
          startedIndex = true;
          await api("/api/onboarding/start", { method: "POST" });
        }
        if (
          !startedComputer &&
          (next.computer.status === "none" || next.computer.status === "stopped" || next.computer.status === "error")
        ) {
          startedComputer = true;
          try {
            const started = await api<ComputerStatus>("/api/computer/start", { method: "POST" });
            if (!cancelled) setComputer(started);
          } catch (e) {
            if (!cancelled) {
              setComputer({
                status: "error",
                vnc_url: null,
                last_error: e instanceof Error ? e.message : t(language, "computerCouldNotStart"),
                user_control: false,
              });
            }
          }
        }
      } catch (e) {
        if (!cancelled) setError(e instanceof Error ? e.message : t(language, "loadSetup"));
      }
    }

    void refresh();
    const poll = setInterval(() => void refresh(), 1500);
    const close = openEvents((event) => {
      if (event.type === "onboarding.progress") {
        setStatus((prev) =>
          prev
            ? {
                ...prev,
                progress: event.data,
                steps: { ...prev.steps, [event.data.step]: event.data },
                indexed: prev.indexed || (event.data.step === "done" && event.data.status === "done"),
              }
            : prev,
        );
      }
      if (event.type === "computer.status") setComputer(event.data);
      if (event.type === "message.created" && event.data.message.meta?.type === "onboarding_greeting") {
        setStatus((prev) => (prev ? { ...prev, greeting: event.data.message } : prev));
      }
    });
    return () => {
      cancelled = true;
      clearInterval(poll);
      close();
    };
  }, [phase]);

  const greeting = status?.greeting?.content ?? null;
  const setupDone = Boolean(status?.indexed && greeting);
  const computerStatus = computer?.status ?? status?.computer.status;

  const rows = useMemo(() => {
    const steps = status?.steps ?? {};
    return SETUP_STEPS.map((step) => {
      if (step.id === "computer") {
        return {
          ...step,
          state: computerState(computerStatus),
          detail:
            computerStatus === "ready"
              ? t(language, "computerReady")
              : computerStatus === "error"
                ? computer?.last_error || status?.computer.last_error || t(language, "computerCouldNotStart")
                : computerStatus === "starting"
                  ? t(language, "startingChromium")
                  : null,
        };
      }
      const progress = steps[step.id] as OnboardingProgress | undefined;
      return {
        ...step,
        state: progressState(step.id, steps, Boolean(status?.indexed)),
        detail: progress?.detail ?? null,
      };
    });
  }, [computer?.last_error, computerStatus, language, status]);

  useEffect(() => {
    if (phase !== "setup" || !setupDone || finishing.current) return;
    finishing.current = true;
    (async () => {
      try {
        await api<Me>("/api/me", {
          method: "PATCH",
          body: JSON.stringify({ onboarded: true }),
        });
        sessionStorage.removeItem(PREFS_KEY);
        router.replace("/app?welcome=1");
      } catch (e) {
        finishing.current = false;
        setError(e instanceof Error ? e.message : t(language, "finishSetup"));
      }
    })();
  }, [phase, setupDone, router]);

  async function savePrefs() {
    setSaving(true);
    setError(null);
    try {
      const updated = await api<Me>("/api/me", {
        method: "PATCH",
        body: JSON.stringify({ default_language: language, voice_replies: voice }),
      });
      setMe(updated);
      sessionStorage.setItem(PREFS_KEY, "1");
      setPhase("setup");
    } catch (e) {
      setError(e instanceof Error ? e.message : t(language, "genericError"));
    } finally {
      setSaving(false);
    }
  }

  async function retry() {
    setError(null);
    try {
      await api("/api/onboarding/start", { method: "POST" });
      if (computerStatus === "error" || computerStatus === "none") {
        setComputer(await api<ComputerStatus>("/api/computer/start", { method: "POST" }));
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : t(language, "retrySetup"));
    }
  }

  if (!me) return null;

  if (phase === "setup") {
    const failed =
      status?.progress?.status === "error" || rows.some((row) => row.state === "error" && row.id !== "computer");
    return (
      <main className="mx-auto flex w-full max-w-xl flex-1 flex-col justify-center gap-8 px-6 py-16">
        <div>
          <h1 className="text-3xl font-semibold">{t(language, "settingUp")}</h1>
          <p className="mt-2 text-muted">{t(language, "setupHelp")}</p>
        </div>
        <ol className="flex flex-col gap-3">
          {rows.map((row) => (
            <StepRow key={row.id} label={t(language, row.label)} state={row.state} detail={row.detail} />
          ))}
        </ol>
        {greeting && (
          <blockquote className="rounded-2xl bg-orange-50 px-4 py-3 text-sm whitespace-pre-wrap">
            {greeting}
          </blockquote>
        )}
        {error && <p className="text-sm text-red-700">{error}</p>}
        {failed && (
          <button
            onClick={() => void retry()}
            className="self-start rounded-full bg-foreground px-6 py-3 text-background"
          >
            {t(language, "tryAgain")}
          </button>
        )}
      </main>
    );
  }

  return (
    <main className="mx-auto flex w-full max-w-xl flex-1 flex-col justify-center gap-8 px-6 py-16">
      <div>
        <h1 className="text-3xl font-semibold">
          {t(language, "welcome")}
          {me.name ? `, ${me.name.split(" ")[0]}` : ""}
        </h1>
        <p className="mt-2 text-muted">{t(language, "pickLanguage")}</p>
      </div>

      <fieldset className="grid grid-cols-2 gap-3">
        <legend className="sr-only">{t(language, "language")}</legend>
        {LANGUAGES.map((l) => (
          <label
            key={l.code}
            className={`cursor-pointer rounded-xl border p-4 transition ${
              language === l.code ? "border-accent bg-orange-50" : "border-border bg-card"
            }`}
          >
            <input
              type="radio"
              name="language"
              value={l.code}
              checked={language === l.code}
              onChange={() => setLanguage(l.code)}
              className="sr-only"
            />
            <span className="block text-lg font-medium">{l.native}</span>
            <span className="text-sm text-muted">{l.label}</span>
          </label>
        ))}
      </fieldset>

      <label className="flex items-center gap-3">
        <input type="checkbox" checked={voice} onChange={(e) => setVoice(e.target.checked)} className="size-4" />
        <span>{t(language, "speakOutLoud")}</span>
      </label>

      {error && <p className="text-sm text-red-700">{error}</p>}

      <button
        onClick={() => void savePrefs()}
        disabled={saving}
        className="self-start rounded-full bg-foreground px-6 py-3 text-background disabled:opacity-50"
      >
        {saving ? t(language, "saving") : t(language, "continue")}
      </button>
    </main>
  );
}
