"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { api, ApiError, LANGUAGES, type LanguageCode, type Me } from "@/lib/api";

export default function Onboarding() {
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const [language, setLanguage] = useState<LanguageCode>("en-IN");
  const [voice, setVoice] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<Me>("/api/me")
      .then((m) => {
        setMe(m);
        setLanguage(m.default_language);
      })
      .catch((e) => {
        if (e instanceof ApiError && e.status === 401) router.replace("/");
      });
  }, [router]);

  async function finish() {
    setSaving(true);
    setError(null);
    try {
      await api<Me>("/api/me", {
        method: "PATCH",
        body: JSON.stringify({ default_language: language, voice_replies: voice, onboarded: true }),
      });
      router.push("/app");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Something went wrong");
      setSaving(false);
    }
  }

  if (!me) return null;

  return (
    <main className="mx-auto flex w-full max-w-xl flex-1 flex-col justify-center gap-8 px-6 py-16">
      <div>
        <h1 className="text-3xl font-semibold">Welcome{me.name ? `, ${me.name.split(" ")[0]}` : ""}</h1>
        <p className="mt-2 text-muted">Pick the language you&apos;d like pocketSaathi to use with you.</p>
      </div>

      <fieldset className="grid grid-cols-2 gap-3">
        <legend className="sr-only">Language</legend>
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
        <span>Speak replies out loud</span>
      </label>

      {error && <p className="text-sm text-red-700">{error}</p>}

      <button
        onClick={finish}
        disabled={saving}
        className="self-start rounded-full bg-foreground px-6 py-3 text-background disabled:opacity-50"
      >
        {saving ? "Saving..." : "Continue"}
      </button>
    </main>
  );
}
