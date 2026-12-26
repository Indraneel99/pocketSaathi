"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { api, ApiError, type ComputerStatus, type Me } from "@/lib/api";

const STATUS_TEXT: Record<ComputerStatus["status"], string> = {
  none: "Not set up yet",
  starting: "Starting your computer...",
  ready: "Ready",
  stopped: "Sleeping",
  error: "Something went wrong",
};

export default function AppHome() {
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const [computer, setComputer] = useState<ComputerStatus | null>(null);
  const [interactive, setInteractive] = useState(false);
  const [starting, setStarting] = useState(false);

  useEffect(() => {
    api<Me>("/api/me")
      .then((m) => (m.onboarded ? setMe(m) : router.replace("/onboarding")))
      .catch((e) => {
        if (e instanceof ApiError && e.status === 401) router.replace("/");
      });
  }, [router]);

  const refresh = useCallback(async () => {
    try {
      setComputer(await api<ComputerStatus>("/api/computer"));
    } catch {}
  }, []);

  useEffect(() => {
    if (!me) return;
    const first = setTimeout(refresh, 0);
    const id = setInterval(refresh, 3000);
    return () => {
      clearTimeout(first);
      clearInterval(id);
    };
  }, [me, refresh]);

  async function start() {
    setStarting(true);
    try {
      setComputer(await api<ComputerStatus>("/api/computer/start", { method: "POST" }));
    } catch (e) {
      setComputer({ status: "error", vnc_url: null, last_error: e instanceof Error ? e.message : String(e) });
    } finally {
      setStarting(false);
    }
  }

  if (!me) return null;

  const vncSrc = computer?.vnc_url?.replace("view_only=1", `view_only=${interactive ? 0 : 1}`);

  return (
    <main className="flex flex-1 flex-col">
      <header className="flex items-center justify-between border-b border-border px-6 py-3">
        <span className="font-medium text-accent">pocketSaathi</span>
        <div className="flex items-center gap-4 text-sm">
          {!me.google_connected && <span className="text-red-700">Google disconnected, sign in again</span>}
          <Link href="/demo" className="text-accent underline">
            Sarvam live demo
          </Link>
          <span className="text-muted">{me.email}</span>
          <form action="/api/auth/logout" method="post">
            <button className="text-muted underline">Sign out</button>
          </form>
        </div>
      </header>

      <section className="flex flex-1 flex-col gap-4 p-6">
        <div className="flex items-center justify-between">
          <div>
            <h1 className="text-xl font-semibold">Your computer</h1>
            <p className="text-sm text-muted">
              {computer ? STATUS_TEXT[computer.status] : "Checking..."}
              {computer?.last_error && <span className="ml-2 text-red-700">{computer.last_error}</span>}
            </p>
          </div>
          <div className="flex gap-2">
            {computer?.status === "ready" ? (
              <button
                onClick={() => setInteractive((v) => !v)}
                className="rounded-full border border-border px-4 py-2 text-sm"
              >
                {interactive ? "Hand back control" : "Take over"}
              </button>
            ) : (
              computer?.status !== "starting" && (
                <button
                  onClick={start}
                  disabled={starting}
                  className="rounded-full bg-foreground px-4 py-2 text-sm text-background disabled:opacity-50"
                >
                  {starting ? "Starting..." : "Start computer"}
                </button>
              )
            )}
          </div>
        </div>

        <div className="relative aspect-[16/10] w-full max-w-5xl overflow-hidden rounded-xl border border-border bg-stone-900">
          {vncSrc ? (
            <iframe key={vncSrc} src={vncSrc} title="Live view of your computer" className="h-full w-full" />
          ) : (
            <div className="flex h-full items-center justify-center text-sm text-stone-400">
              {computer?.status === "starting" ? "Booting..." : "Computer is not running"}
            </div>
          )}
          {interactive && (
            <div className="pointer-events-none absolute left-3 top-3 rounded-full bg-accent px-3 py-1 text-xs text-white">
              You are in control
            </div>
          )}
        </div>
      </section>
    </main>
  );
}
