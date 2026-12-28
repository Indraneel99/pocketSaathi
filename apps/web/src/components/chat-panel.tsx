"use client";

import { FormEvent, useEffect, useRef, useState } from "react";

import { VoiceRecorder } from "@/components/voice-recorder";
import { api, openEvents, type Chat, type Me, type Message } from "@/lib/api";

export function ChatPanel() {
  const [chat, setChat] = useState<Chat | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [voiceReplies, setVoiceReplies] = useState(false);
  const [briefingBusy, setBriefingBusy] = useState(false);
  const bottom = useRef<HTMLDivElement | null>(null);
  const voiceRepliesRef = useRef(false);
  const autoPlayed = useRef(new Set<string>());

  useEffect(() => {
    voiceRepliesRef.current = voiceReplies;
  }, [voiceReplies]);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      const [me, chats] = await Promise.all([api<Me>("/api/me"), api<Chat[]>("/api/chats")]);
      let current = chats.find((c) => c.kind === "user") ?? null;
      if (!current) current = await api<Chat>("/api/chats", { method: "POST", body: JSON.stringify({}) });
      if (cancelled) return;
      setVoiceReplies(me.voice_replies);
      setChat(current);
      setMessages(await api<Message[]>(`/api/chats/${current.id}/messages`));
    })().catch((e) => setError(e instanceof Error ? e.message : "Could not load chat"));
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!chat) return;
    return openEvents((event) => {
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
    });
  }, [chat]);

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, busy]);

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
      setError(err instanceof Error ? err.message : "Could not update voice replies");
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
      setError(err instanceof Error ? err.message : "Could not send");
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
        setMessages(await api<Message[]>(`/api/chats/${briefings.id}/messages`));
      } else {
        setMessages((prev) => (prev.some((m) => m.id === msg.id) ? prev : [...prev, msg]));
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create a briefing");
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
      setError(err instanceof Error ? err.message : "Could not send voice note");
    }
  }

  return (
    <section className="flex min-h-[28rem] flex-col rounded-2xl border border-border bg-card">
      <header className="flex items-center justify-between gap-3 border-b border-border px-4 py-3 text-sm font-medium">
        <span>{chat?.title || "Chat"}</span>
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={() => void briefMeNow()}
            disabled={briefingBusy}
            className="rounded-full border border-border px-3 py-1 text-xs font-normal disabled:opacity-50"
          >
            {briefingBusy ? "Briefing..." : "Brief me now"}
          </button>
          <label className="flex items-center gap-2 text-xs font-normal text-muted">
            <input type="checkbox" checked={voiceReplies} onChange={() => void toggleVoiceReplies()} />
            Speak replies
          </label>
        </div>
      </header>
      <div className="flex flex-1 flex-col gap-3 overflow-y-auto p-4">
        {messages.map((m) => (
          <article
            key={m.id}
            className={`max-w-[85%] rounded-2xl px-3 py-2 text-sm ${
              m.role === "user" ? "ml-auto bg-foreground text-background" : "bg-orange-50"
            }`}
          >
            <p className="whitespace-pre-wrap">{m.content}</p>
            {m.audio_url && (
              <audio
                controls
                src={m.audio_url}
                className="mt-2 h-8 w-full max-w-xs"
                preload="none"
                aria-label={m.role === "assistant" ? "Play reply" : "Play voice note"}
              />
            )}
          </article>
        ))}
        {busy && <p className="text-xs text-muted">pocketSaathi is typing...</p>}
        <div ref={bottom} />
      </div>
      {error && <p className="px-4 text-sm text-red-700">{error}</p>}
      <form onSubmit={sendText} className="flex items-end gap-2 border-t border-border p-3">
        <input
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="Ask pocketSaathi..."
          className="flex-1 rounded-full border border-border bg-transparent px-4 py-2 text-sm"
        />
        <VoiceRecorder disabled={!chat || busy} onRecorded={sendVoice} />
        <button
          type="submit"
          disabled={!text.trim()}
          className="rounded-full bg-foreground px-4 py-2 text-sm text-background disabled:opacity-50"
        >
          Send
        </button>
      </form>
    </section>
  );
}
