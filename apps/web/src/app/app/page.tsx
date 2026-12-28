"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { ChatPanel } from "@/components/chat-panel";
import { LiveView } from "@/components/live-view";
import { api, ApiError, type Me } from "@/lib/api";
import { useComputer } from "@/lib/use-computer";

export default function AppHome() {
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const controls = useComputer(me !== null);

  useEffect(() => {
    api<Me>("/api/me")
      .then((m) => (m.onboarded ? setMe(m) : router.replace("/onboarding")))
      .catch((e) => {
        if (e instanceof ApiError && e.status === 401) router.replace("/");
      });
  }, [router]);

  if (!me) return null;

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

      <section className="grid w-full max-w-6xl gap-6 p-6 lg:grid-cols-2">
        <ChatPanel />
        <LiveView controls={controls} />
      </section>
    </main>
  );
}
