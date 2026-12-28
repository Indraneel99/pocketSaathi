"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { ChatPanel } from "@/components/chat-panel";
import { FolderSidebar } from "@/components/folder-sidebar";
import { LiveView } from "@/components/live-view";
import { MemoryPanel } from "@/components/memory-panel";
import { TaskPane } from "@/components/task-pane";
import { api, ApiError, LANGUAGES, type Chat, type Folder, type Me } from "@/lib/api";
import { LanguageProvider, useT } from "@/lib/language-context";
import { isLanguage } from "@/lib/i18n";
import { useComputer } from "@/lib/use-computer";
import { useEvents } from "@/lib/use-events";

export function AppHome({ welcome }: { welcome: boolean }) {
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const [chat, setChat] = useState<Chat | null>(null);
  const [memoryFolder, setMemoryFolder] = useState<Folder | null>(null);
  const [rightTab, setRightTab] = useState<"computer" | "task">("computer");
  const [rightOpen, setRightOpen] = useState(true);
  const [leftOpen, setLeftOpen] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const controls = useComputer(me !== null);

  useEffect(() => {
    api<Me>("/api/me")
      .then((m) => (m.onboarded ? setMe(m) : router.replace("/onboarding")))
      .catch((e) => {
        if (e instanceof ApiError && e.status === 401) router.replace("/");
      });
  }, [router]);

  const onChat = useCallback((next: Chat) => {
    setChat(next);
    setMemoryFolder(null);
    setLeftOpen(false);
  }, []);

  const onFolderMemories = useCallback((folder: Folder) => {
    setMemoryFolder(folder);
    setLeftOpen(false);
  }, []);

  if (!me) return null;

  return (
    <LanguageProvider language={me.default_language}>
      <AppShell
        me={me}
        chat={chat}
        memoryFolder={memoryFolder}
        welcome={welcome}
        rightTab={rightTab}
        rightOpen={rightOpen}
        leftOpen={leftOpen}
        drawerOpen={drawerOpen}
        controls={controls}
        onChat={onChat}
        onFolderMemories={onFolderMemories}
        onMe={setMe}
        setRightTab={setRightTab}
        setRightOpen={setRightOpen}
        setLeftOpen={setLeftOpen}
        setDrawerOpen={setDrawerOpen}
      />
    </LanguageProvider>
  );
}

function AppShell({
  me,
  chat,
  memoryFolder,
  welcome,
  rightTab,
  rightOpen,
  leftOpen,
  drawerOpen,
  controls,
  onChat,
  onFolderMemories,
  onMe,
  setRightTab,
  setRightOpen,
  setLeftOpen,
  setDrawerOpen,
}: {
  me: Me;
  chat: Chat | null;
  memoryFolder: Folder | null;
  welcome: boolean;
  rightTab: "computer" | "task";
  rightOpen: boolean;
  leftOpen: boolean;
  drawerOpen: boolean;
  controls: ReturnType<typeof useComputer>;
  onChat: (chat: Chat) => void;
  onFolderMemories: (folder: Folder) => void;
  onMe: (me: Me) => void;
  setRightTab: (tab: "computer" | "task") => void;
  setRightOpen: (open: boolean) => void;
  setLeftOpen: (open: boolean) => void;
  setDrawerOpen: (open: boolean) => void;
}) {
  const t = useT();

  useEvents(true, (event) => {
    if (event.type === "turn.status" && !event.data.running) {
      void api<Me>("/api/me").then(onMe).catch(() => undefined);
    }
  });

  async function changeLanguage(next: string) {
    if (!isLanguage(next) || next === me.default_language) return;
    try {
      onMe(await api<Me>("/api/me", { method: "PATCH", body: JSON.stringify({ default_language: next }) }));
    } catch {
      // Keep the current language if the save fails.
    }
  }

  const rightPanel = (
    <div className="flex h-full flex-col bg-card">
      <div className="flex items-center justify-between border-b border-border px-3 py-2">
        <div className="flex gap-1">
          <button
            type="button"
            onClick={() => setRightTab("computer")}
            className={`rounded-full px-3 py-1 text-xs ${rightTab === "computer" ? "bg-foreground text-background" : "text-muted"}`}
          >
            {t("computer")}
          </button>
          <button
            type="button"
            onClick={() => setRightTab("task")}
            className={`rounded-full px-3 py-1 text-xs ${rightTab === "task" ? "bg-foreground text-background" : "text-muted"}`}
          >
            {t("task")}
          </button>
        </div>
        <button type="button" onClick={() => setRightOpen(false)} className="hidden text-xs text-muted lg:inline">
          {t("hide")}
        </button>
        <button type="button" onClick={() => setDrawerOpen(false)} className="text-xs text-muted lg:hidden">
          {t("close")}
        </button>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto p-3">
        {rightTab === "computer" ? <LiveView controls={controls} /> : <TaskPane chatId={chat?.id ?? null} />}
      </div>
    </div>
  );

  return (
    <main className="flex h-dvh flex-col">
      <header className="flex items-center justify-between gap-3 border-b border-border px-4 py-3">
        <div className="flex items-center gap-3">
          <button type="button" className="text-sm text-muted lg:hidden" onClick={() => setLeftOpen(true)}>
            {t("folders")}
          </button>
          <span className="font-medium text-accent">pocketSaathi</span>
        </div>
        <div className="flex items-center gap-3 text-sm">
          {!me.google_connected && (
            <a href="/api/auth/google/start" className="text-red-700 underline">
              {t("googleDisconnected")}
            </a>
          )}
          <button
            type="button"
            className="text-muted lg:hidden"
            onClick={() => {
              setRightOpen(true);
              setDrawerOpen(true);
            }}
          >
            {t("computer")}
          </button>
          {!rightOpen && (
            <button type="button" className="hidden text-muted lg:inline" onClick={() => setRightOpen(true)}>
              {t("showPanel")}
            </button>
          )}
          <Link href="/settings" className="text-muted underline">
            {t("settings")}
          </Link>
          <label className="flex items-center gap-1 text-xs text-muted">
            <span className="hidden sm:inline">{t("language")}</span>
            <select
              aria-label={t("language")}
              value={me.default_language}
              onChange={(e) => void changeLanguage(e.target.value)}
              className="rounded-full border border-border bg-transparent px-2 py-1 text-xs"
            >
              {LANGUAGES.map((language) => (
                <option key={language.code} value={language.code}>
                  {language.native}
                </option>
              ))}
            </select>
          </label>
          <Link href="/demo" className="hidden text-accent underline sm:inline">
            {t("sarvamDemo")}
          </Link>
          <span className="hidden text-muted md:inline">{me.email}</span>
          <form action="/api/auth/logout" method="post">
            <button className="text-muted underline">{t("signOut")}</button>
          </form>
        </div>
      </header>

      <div className="flex min-h-0 flex-1">
        <aside className="hidden w-64 shrink-0 border-r border-border bg-card lg:block">
          <FolderSidebar
            selectedChatId={chat?.id ?? null}
            selectedFolderId={memoryFolder?.id ?? null}
            memoriesOpen={memoryFolder !== null}
            onSelectChat={onChat}
            onSelectFolderMemories={onFolderMemories}
          />
        </aside>

        <section className="min-w-0 flex-1 border-r border-border">
          {memoryFolder ? (
            <MemoryPanel folder={memoryFolder} />
          ) : (
            <ChatPanel
              chatId={chat?.id}
              preferBriefings={welcome && !chat}
              onChat={onChat}
              onOpenComputer={() => {
                setRightTab("computer");
                setRightOpen(true);
                if (window.matchMedia("(max-width: 1023px)").matches) setDrawerOpen(true);
              }}
            />
          )}
        </section>

        {rightOpen && <aside className="hidden w-[22rem] shrink-0 xl:w-[26rem] lg:block">{rightPanel}</aside>}
      </div>

      {leftOpen && (
        <div className="fixed inset-0 z-20 lg:hidden">
          <button type="button" className="absolute inset-0 bg-stone-900/40" onClick={() => setLeftOpen(false)} aria-label={t("close")} />
          <div className="absolute inset-y-0 left-0 w-72 bg-card shadow-xl">
            <FolderSidebar
              selectedChatId={chat?.id ?? null}
              selectedFolderId={memoryFolder?.id ?? null}
              memoriesOpen={memoryFolder !== null}
              onSelectChat={onChat}
              onSelectFolderMemories={onFolderMemories}
            />
          </div>
        </div>
      )}

      {drawerOpen && (
        <div className="fixed inset-0 z-20 lg:hidden">
          <button type="button" className="absolute inset-0 bg-stone-900/40" onClick={() => setDrawerOpen(false)} aria-label={t("close")} />
          <div className="absolute inset-y-0 right-0 w-[min(100%,24rem)] bg-card shadow-xl">{rightPanel}</div>
        </div>
      )}
    </main>
  );
}
