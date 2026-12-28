"use client";

import { FormEvent, useEffect, useRef, useState } from "react";

import { AccessCard, ApprovalCard, SuggestionCard, isAccessCard, type AccessResolution } from "@/components/cards";
import { VoiceRecorder } from "@/components/voice-recorder";
import { api, type Approval, type Chat, type Me, type Message, type Suggestion, type Task } from "@/lib/api";
import { useT } from "@/lib/language-context";
import { useEvents } from "@/lib/use-events";

export function ChatPanel({
  chatId,
  preferBriefings = false,
  onChat,
  onOpenComputer,
}: {
  chatId?: string | null;
  preferBriefings?: boolean;
  onChat?: (chat: Chat) => void;
  onOpenComputer?: () => void;
}) {
  const t = useT();
  const [chat, setChat] = useState<Chat | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [suggestions, setSuggestions] = useState<Suggestion[]>([]);
  const [tasks, setTasks] = useState<Task[]>([]);
  const [accessState, setAccessState] = useState<Record<string, AccessResolution>>({});
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [voiceReplies, setVoiceReplies] = useState(false);
  const [briefingBusy, setBriefingBusy] = useState(false);
  const bottom = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const voiceRepliesRef = useRef(false);
  const autoPlayed = useRef(new Set<string>());

  useEffect(() => {
    voiceRepliesRef.current = voiceReplies;
  }, [voiceReplies]);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      const [me, chats, pending] = await Promise.all([
        api<Me>("/api/me"),
        api<Chat[]>("/api/chats"),
        api<Suggestion[]>("/api/suggestions"),
      ]);
      let current =
        (chatId ? chats.find((c) => c.id === chatId) : null) ??
        (preferBriefings ? chats.find((c) => c.kind === "briefings") : null) ??
        chats.find((c) => c.kind === "user") ??
        chats.find((c) => c.kind === "briefings") ??
        null;
      if (!current) current = await api<Chat>("/api/chats", { method: "POST", body: JSON.stringify({}) });
      if (cancelled) return;
      setVoiceReplies(me.voice_replies);
      setChat(current);
      onChat?.(current);
      setSuggestions((prev) => {
        const resolved = prev.filter((row) => row.status !== "pending");
        const pendingIds = new Set(pending.map((row) => row.id));
        return [...resolved.filter((row) => !pendingIds.has(row.id)), ...pending];
      });
      const [history, chatTasks] = await Promise.all([
        api<Message[]>(`/api/chats/${current.id}/messages`),
        api<Task[]>(`/api/tasks?chat_id=${current.id}`),
      ]);
      if (cancelled) return;
      setMessages(history);
      setTasks(chatTasks);
    })().catch((e) => setError(e instanceof Error ? e.message : t("loadChat")));
    return () => {
      cancelled = true;
    };
  }, [chatId, preferBriefings, onChat]);

  useEvents(Boolean(chat), (event) => {
    if (!chat) return;
    if (event.type === "message.created" && event.data.message.chat_id === chat.id) {
      setMessages((prev) =>
        prev.some((m) => m.id === event.data.message.id) ? prev : [...prev, event.data.message],
      );
    }
    if (event.type === "message.audio_ready" && event.data.chat_id === chat.id) {
      const { message_id, audio_url } = event.data;
      setMessages((prev) => prev.map((m) => (m.id === message_id ? { ...m, audio_url } : m)));
      if (voiceRepliesRef.current && !autoPlayed.current.has(message_id)) {
        autoPlayed.current.add(message_id);
        const player = new Audio(audio_url);
        void player.play().catch(() => undefined);
      }
    }
    if (event.type === "turn.status" && event.data.chat_id === chat.id) {
      setBusy(event.data.running);
    }
    if ((event.type === "chat.updated" || event.type === "chat.filed") && event.data.chat.id === chat.id) {
      setChat(event.data.chat);
    }
    if (event.type === "approval.resolved") {
      const approval = event.data.approval;
      setMessages((prev) =>
        prev.map((m) => (m.approval?.id === approval.id ? { ...m, approval } : m)),
      );
    }
    if (event.type === "suggestion.created") {
      const suggestion = event.data.suggestion;
      setSuggestions((prev) => (prev.some((s) => s.id === suggestion.id) ? prev : [suggestion, ...prev]));
    }
    if (event.type === "task.updated" && event.data.task.chat_id === chat.id) {
      const task = event.data.task;
      setTasks((prev) => {
        const next = prev.some((row) => row.id === task.id)
          ? prev.map((row) => (row.id === task.id ? task : row))
          : [task, ...prev];
        return next;
      });
    }
  });

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, suggestions, busy]);

  async function toggleVoiceReplies() {
    const next = !voiceReplies;
    setVoiceReplies(next);
    try {
      const me = await api<Me>("/api/me", {
        method: "PATCH",
        body: JSON.stringify({ voice_replies: next }),
      });
      setVoiceReplies(me.voice_replies);
    } catch (err) {
      setVoiceReplies(!next);
      setError(err instanceof Error ? err.message : t("voicePrefFailed"));
    }
  }

  async function moveChat(folderId: string) {
    if (!chat) return;
    setError(null);
    try {
      const moved = await api<Chat>(`/api/chats/${chat.id}`, {
        method: "PATCH",
        body: JSON.stringify({ folder_id: folderId }),
      });
      setChat(moved);
      onChat?.(moved);
    } catch (err) {
      setError(err instanceof Error ? err.message : t("moveChatFailed"));
    }
  }

  async function sendText(e: FormEvent) {
    e.preventDefault();
    if (!chat || !text.trim()) return;
    setError(null);
    const content = text.trim();
    setText("");
    try {
      const msg = await api<Message>(`/api/chats/${chat.id}/messages`, {
        method: "POST",
        body: JSON.stringify({ content }),
      });
      setMessages((prev) => (prev.some((m) => m.id === msg.id) ? prev : [...prev, msg]));
    } catch (err) {
      setError(err instanceof Error ? err.message : t("sendFailed"));
    }
  }

  async function briefMeNow() {
    setError(null);
    setBriefingBusy(true);
    try {
      const msg = await api<Message>("/api/briefings", { method: "POST" });
      const chats = await api<Chat[]>("/api/chats");
      const briefings = chats.find((c) => c.kind === "briefings") ?? null;
      if (briefings) {
        setChat(briefings);
        onChat?.(briefings);
        setMessages(await api<Message[]>(`/api/chats/${briefings.id}/messages`));
      } else {
        setMessages((prev) => (prev.some((m) => m.id === msg.id) ? prev : [...prev, msg]));
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : t("briefingFailed"));
    } finally {
      setBriefingBusy(false);
    }
  }

  async function sendVoice(blob: Blob, filename: string) {
    if (!chat) return;
    setError(null);
    const body = new FormData();
    body.append("audio", blob, filename);
    try {
      const res = await fetch(`/api/chats/${chat.id}/voice`, {
        method: "POST",
        body,
        credentials: "include",
      });
      if (!res.ok) {
        const detail = (await res.json().catch(() => null))?.detail ?? res.statusText;
        throw new Error(detail);
      }
      const msg = (await res.json()) as Message;
      setMessages((prev) => (prev.some((m) => m.id === msg.id) ? prev : [...prev, msg]));
    } catch (err) {
      setError(err instanceof Error ? err.message : t("voiceFailed"));
    }
  }

  function applyApproval(approval: Approval) {
    setMessages((prev) => prev.map((m) => (m.approval?.id === approval.id ? { ...m, approval } : m)));
  }

  async function applySuggestion(suggestion: Suggestion) {
    setSuggestions((prev) => prev.map((row) => (row.id === suggestion.id ? suggestion : row)));
    if (suggestion.status === "accepted" && suggestion.chat_id) {
      const next = await api<Chat>(`/api/chats/${suggestion.chat_id}`);
      setChat(next);
      setMessages(await api<Message[]>(`/api/chats/${next.id}/messages`));
      setTasks(await api<Task[]>(`/api/tasks?chat_id=${next.id}`));
      onChat?.(next);
    }
  }

  function taskFor(message: Message): Task | null {
    const taskId = typeof message.meta?.task_id === "string" ? message.meta.task_id : null;
    return taskId ? (tasks.find((task) => task.id === taskId) ?? null) : null;
  }

  return (
    <section className="flex h-full min-h-[28rem] flex-col bg-card">
      <header className="flex items-center justify-between gap-3 border-b border-border px-4 py-3 text-sm font-medium">
        <span>{chat?.title || t("chat")}</span>
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={() => void briefMeNow()}
            disabled={briefingBusy}
            className="rounded-full border border-border px-3 py-1 text-xs font-normal disabled:opacity-50"
          >
            {briefingBusy ? t("briefing") : t("briefMeNow")}
          </button>
          <label className="flex items-center gap-2 text-xs font-normal text-muted">
            <input type="checkbox" checked={voiceReplies} onChange={() => void toggleVoiceReplies()} />
            {t("speakReplies")}
          </label>
        </div>
      </header>
      <div className="flex flex-1 flex-col gap-3 overflow-y-auto p-4">
        {suggestions.length > 0 && (
          <div className="flex flex-col gap-2">
            <p className="text-xs font-medium uppercase tracking-wide text-muted">{t("suggestions")}</p>
            {suggestions.map((suggestion) => (
              <SuggestionCard
                key={suggestion.id}
                suggestion={suggestion}
                onResolved={(next) => void applySuggestion(next).catch((err) => setError(err instanceof Error ? err.message : t("suggestionFailed")))}
                onError={setError}
              />
            ))}
          </div>
        )}
        {messages.map((m) => (
          <article
            key={m.id}
            className={`max-w-[85%] rounded-2xl px-3 py-2 text-sm ${
              m.role === "user"
                ? "ml-auto bg-foreground text-background"
                : m.role === "card"
                  ? "border border-border bg-card"
                  : "bg-orange-50"
            }`}
          >
            {m.role === "card" && m.meta?.type === "approval" ? (
              <ApprovalCard message={m} onResolved={applyApproval} onError={setError} />
            ) : m.role === "card" && isAccessCard(m) ? (
              <AccessCard
                message={m}
                task={taskFor(m)}
                resolution={accessState[m.id] ?? null}
                onResolved={(resolution) => setAccessState((prev) => ({ ...prev, [m.id]: resolution }))}
                onError={setError}
                onTakeOver={() => onOpenComputer?.()}
                onReplyFocus={() => inputRef.current?.focus()}
              />
            ) : (
              <>
                <p className="whitespace-pre-wrap">{m.content}</p>
                {typeof m.meta?.error === "string" && (
                  <div className="mt-2 flex flex-wrap gap-2">
                    {m.meta.recovery === "google" && (
                      <a
                        href="/api/auth/google/start"
                        className="rounded-full border border-border px-3 py-1 text-xs"
                      >
                        {t("reconnectGoogle")}
                      </a>
                    )}
                    {m.meta.recovery === "computer" && (
                      <button
                        type="button"
                        onClick={() => onOpenComputer?.()}
                        className="rounded-full border border-border px-3 py-1 text-xs"
                      >
                        {t("startComputer")}
                      </button>
                    )}
                  </div>
                )}
                {m.role === "card" && m.meta?.type === "folder_move" && typeof m.meta.suggested_folder_id === "string" && (
                  <button
                    type="button"
                    onClick={() => void moveChat(m.meta!.suggested_folder_id as string)}
                    className="mt-2 rounded-full border border-border px-3 py-1 text-xs"
                  >
                    {t("moveToFolder", { folder: String(m.meta.suggested_folder_name ?? t("folders")) })}
                  </button>
                )}
              </>
            )}
            {m.audio_url && (
              <audio
                controls
                src={m.audio_url}
                className="mt-2 h-8 w-full max-w-xs"
                preload="none"
                aria-label={m.role === "assistant" ? t("playReply") : t("playVoice")}
              />
            )}
          </article>
        ))}
        {busy && <p className="text-xs text-muted">{t("typing")}</p>}
        <div ref={bottom} />
      </div>
      {error && <p className="px-4 text-sm text-red-700">{error}</p>}
      <form onSubmit={sendText} className="flex items-end gap-2 border-t border-border p-3">
        <input
          ref={inputRef}
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder={t("askPlaceholder")}
          className="flex-1 rounded-full border border-border bg-transparent px-4 py-2 text-sm"
        />
        <VoiceRecorder disabled={!chat || busy} onRecorded={sendVoice} />
        <button
          type="submit"
          disabled={!text.trim()}
          className="rounded-full bg-foreground px-4 py-2 text-sm text-background disabled:opacity-50"
        >
          {t("send")}
        </button>
      </form>
    </section>
  );
}
