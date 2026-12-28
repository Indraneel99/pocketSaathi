"use client";

import { useCallback, useEffect, useState } from "react";

import { api, type Chat, type Folder } from "@/lib/api";
import { useT } from "@/lib/language-context";
import { useEvents } from "@/lib/use-events";

type FolderWithChats = Folder & { chats: Chat[] };

const FOLDER_ICONS: Record<string, string> = {
  user: "👤",
  briefcase: "💼",
  plane: "✈️",
  wallet: "👛",
  "shopping-bag": "🛍️",
  "heart-pulse": "❤️",
  building: "🏢",
  smile: "😊",
};

function folderIcon(folder: Folder) {
  return (folder.icon && FOLDER_ICONS[folder.icon]) || "📁";
}

export function FolderSidebar({
  selectedChatId,
  selectedFolderId,
  memoriesOpen,
  onSelectChat,
  onSelectFolderMemories,
}: {
  selectedChatId: string | null;
  selectedFolderId: string | null;
  memoriesOpen: boolean;
  onSelectChat: (chat: Chat) => void;
  onSelectFolderMemories: (folder: Folder) => void;
}) {
  const t = useT();
  const [folders, setFolders] = useState<FolderWithChats[]>([]);
  const [unfiled, setUnfiled] = useState<Chat[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [movingId, setMovingId] = useState<string | null>(null);

  const load = useCallback(async () => {
    const [list, chats] = await Promise.all([api<Folder[]>("/api/folders"), api<Chat[]>("/api/chats")]);
    const withChats = await Promise.all(
      list.map(async (folder) => ({
        ...folder,
        chats: await api<Chat[]>(`/api/folders/${folder.id}/chats`),
      })),
    );
    setFolders(withChats);
    setUnfiled(chats.filter((chat) => chat.folder_id === null && chat.kind !== "briefings"));
  }, []);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      const [list, chats] = await Promise.all([api<Folder[]>("/api/folders"), api<Chat[]>("/api/chats")]);
      const withChats = await Promise.all(
        list.map(async (folder) => ({
          ...folder,
          chats: await api<Chat[]>(`/api/folders/${folder.id}/chats`),
        })),
      );
      if (!cancelled) {
        setFolders(withChats);
        setUnfiled(chats.filter((chat) => chat.folder_id === null && chat.kind !== "briefings"));
      }
    })().catch((e) => {
      if (!cancelled) setError(e instanceof Error ? e.message : t("loadFolders"));
    });
    return () => {
      cancelled = true;
    };
  }, []);

  useEvents(true, (event) => {
    if (event.type === "chat.filed" || event.type === "chat.updated") {
      void load().catch(() => undefined);
    }
  });

  async function newChat() {
    setCreating(true);
    setError(null);
    try {
      const chat = await api<Chat>("/api/chats", { method: "POST", body: JSON.stringify({}) });
      onSelectChat(chat);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : t("startChat"));
    } finally {
      setCreating(false);
    }
  }

  async function moveChat(chat: Chat, folderId: string) {
    setError(null);
    try {
      const moved = await api<Chat>(`/api/chats/${chat.id}`, {
        method: "PATCH",
        body: JSON.stringify({ folder_id: folderId }),
      });
      setMovingId(null);
      if (selectedChatId === chat.id) onSelectChat(moved);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : t("moveChatFailed"));
    }
  }

  function renderChat(chat: Chat) {
    return (
      <li key={chat.id} className="group relative">
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={() => onSelectChat(chat)}
            className={`min-w-0 flex-1 truncate rounded-lg px-2 py-1.5 text-left text-sm ${
              selectedChatId === chat.id && !memoriesOpen ? "bg-orange-50 text-foreground" : "hover:bg-stone-100"
            }`}
          >
            {chat.title || (chat.kind === "briefings" ? t("briefings") : t("newChat"))}
          </button>
          {chat.kind !== "briefings" && (
            <button
              type="button"
              aria-label={t("moveChat")}
              onClick={() => setMovingId((id) => (id === chat.id ? null : chat.id))}
              className="rounded px-1.5 py-1 text-xs text-muted hover:bg-stone-100"
            >
              ···
            </button>
          )}
        </div>
        {movingId === chat.id && (
          <div className="mb-1 ml-2 rounded-lg border border-border bg-card p-1 shadow-sm">
            <p className="px-2 py-1 text-[11px] uppercase tracking-wide text-muted">{t("moveTo")}</p>
            {folders.map((folder) => (
              <button
                key={folder.id}
                type="button"
                disabled={folder.id === chat.folder_id}
                onClick={() => void moveChat(chat, folder.id)}
                className="block w-full truncate rounded px-2 py-1 text-left text-xs hover:bg-stone-100 disabled:opacity-40"
              >
                {folderIcon(folder)} {folder.name}
              </button>
            ))}
          </div>
        )}
      </li>
    );
  }

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between gap-2 border-b border-border px-3 py-3">
        <h2 className="text-sm font-semibold">{t("folders")}</h2>
        <button
          type="button"
          onClick={() => void newChat()}
          disabled={creating}
          className="rounded-full bg-foreground px-3 py-1 text-xs text-background disabled:opacity-50"
        >
          {creating ? t("starting") : t("newChat")}
        </button>
      </div>
      <div className="flex-1 overflow-y-auto px-2 py-3">
        {unfiled.length > 0 && (
          <section className="mb-3">
            <h3 className="px-2 py-1 text-xs font-medium uppercase tracking-wide text-muted">{t("newChats")}</h3>
            <ul className="flex flex-col gap-0.5">{unfiled.map(renderChat)}</ul>
          </section>
        )}
        {folders.map((folder) => (
          <section key={folder.id} className="mb-3">
            <div className="flex items-center justify-between gap-1 px-2 py-1">
              <h3 className="flex min-w-0 items-center gap-1.5 text-xs font-medium uppercase tracking-wide text-muted">
                <span aria-hidden>{folderIcon(folder)}</span>
                <span className="truncate">{folder.name}</span>
                <span>{folder.chat_count}</span>
              </h3>
              <button
                type="button"
                onClick={() => onSelectFolderMemories(folder)}
                className={`rounded-full px-2 py-0.5 text-[11px] ${
                  memoriesOpen && selectedFolderId === folder.id
                    ? "bg-foreground text-background"
                    : "text-muted hover:bg-stone-100"
                }`}
              >
                {t("memories")}
              </button>
            </div>
            <ul className="flex flex-col gap-0.5">{folder.chats.map(renderChat)}</ul>
          </section>
        ))}
      </div>
      {error && <p className="px-3 pb-3 text-xs text-red-700">{error}</p>}
    </div>
  );
}
