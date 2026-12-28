"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { api, ApiError, LANGUAGES, type ComputerStatus, type Me } from "@/lib/api";
import { LanguageProvider, useT } from "@/lib/language-context";
import { isLanguage } from "@/lib/i18n";

export function SettingsHome() {
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);

  useEffect(() => {
    api<Me>("/api/me")
      .then((m) => (m.onboarded ? setMe(m) : router.replace("/onboarding")))
      .catch((e) => {
        if (e instanceof ApiError && e.status === 401) router.replace("/");
      });
  }, [router]);

  if (!me) return null;

  return (
    <LanguageProvider language={me.default_language}>
      <SettingsForm me={me} onMe={setMe} />
    </LanguageProvider>
  );
}

function SettingsForm({ me, onMe }: { me: Me; onMe: (me: Me) => void }) {
  const t = useT();
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function patch(body: Partial<Pick<Me, "default_language" | "voice_replies">>) {
    setError(null);
    try {
      onMe(await api<Me>("/api/me", { method: "PATCH", body: JSON.stringify(body) }));
    } catch (err) {
      setError(err instanceof Error ? err.message : t("genericError"));
    }
  }

  async function restartComputer() {
    setBusy(true);
    setError(null);
    try {
      await api<ComputerStatus>("/api/computer/restart", { method: "POST" });
    } catch (err) {
      setError(err instanceof Error ? err.message : t("restartFailed"));
    } finally {
      setBusy(false);
    }
  }

  async function deleteData() {
    if (!window.confirm(t("deleteConfirm"))) return;
    setBusy(true);
    setError(null);
    try {
      await api<{ deleted: boolean }>("/api/me/data", { method: "DELETE" });
      router.replace("/");
    } catch (err) {
      setError(err instanceof Error ? err.message : t("deleteFailed"));
      setBusy(false);
    }
  }

  return (
    <main className="mx-auto flex min-h-dvh max-w-lg flex-col gap-6 px-4 py-8">
      <div className="flex items-center justify-between">
        <h1 className="text-xl font-semibold">{t("settingsTitle")}</h1>
        <Link href="/app" className="text-sm text-accent underline">
          {t("backToApp")}
        </Link>
      </div>

      <label className="flex flex-col gap-2 text-sm">
        {t("language")}
        <select
          value={me.default_language}
          onChange={(e) => {
            if (isLanguage(e.target.value)) void patch({ default_language: e.target.value });
          }}
          className="rounded-full border border-border bg-transparent px-3 py-2"
        >
          {LANGUAGES.map((language) => (
            <option key={language.code} value={language.code}>
              {language.native}
            </option>
          ))}
        </select>
      </label>

      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={me.voice_replies}
          onChange={(e) => void patch({ voice_replies: e.target.checked })}
        />
        {t("speakReplies")}
      </label>

      <section className="rounded-2xl border border-border p-4">
        <p className="text-sm">{me.google_connected ? t("googleConnected") : t("googleDisconnected")}</p>
        <a
          href="/api/auth/google/start"
          className="mt-3 inline-flex rounded-full border border-border px-4 py-2 text-sm"
        >
          {t("reconnectGoogle")}
        </a>
      </section>

      <button
        type="button"
        disabled={busy}
        onClick={() => void restartComputer()}
        className="rounded-full border border-border px-4 py-2 text-sm disabled:opacity-50"
      >
        {t("restartComputer")}
      </button>

      <section className="rounded-2xl border border-red-200 p-4">
        <p className="text-sm text-muted">{t("deleteDataHelp")}</p>
        <button
          type="button"
          disabled={busy}
          onClick={() => void deleteData()}
          className="mt-3 rounded-full bg-red-700 px-4 py-2 text-sm text-white disabled:opacity-50"
        >
          {t("deleteData")}
        </button>
      </section>

      {error && <p className="text-sm text-red-700">{error}</p>}
    </main>
  );
}
