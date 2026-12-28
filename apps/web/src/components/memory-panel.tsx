"use client";

import { useCallback, useEffect, useState } from "react";

import { api, type Folder, type Memory } from "@/lib/api";
import { useT } from "@/lib/language-context";
import { useEvents } from "@/lib/use-events";

function formatWhen(iso: string) {
  try {
    return new Date(iso).toLocaleString();
  } catch {
    return iso;
  }
}

export function MemoryPanel({ folder }: { folder: Folder }) {
  const t = useT();
  const [memories, setMemories] = useState<Memory[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [busyId, setBusyId] = useState<string | null>(null);

  const load = useCallback(async () => {
    setMemories(await api<Memory[]>(`/api/folders/${folder.id}/memories`));
  }, [folder.id]);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      const rows = await api<Memory[]>(`/api/folders/${folder.id}/memories`);
      if (!cancelled) {
        setMemories(rows);
        setError(null);
      }
    })().catch((e) => {
      if (!cancelled) setError(e instanceof Error ? e.message : t("loadMemories"));
    });
    return () => {
      cancelled = true;
    };
  }, [folder.id]);

  useEvents(true, (event) => {
    if (event.type === "memory.updated" && event.data.folder_id === folder.id) {
      void load().catch(() => undefined);
    }
  });

  async function save(id: string) {
    const content = draft.trim();
    if (!content) return;
    setBusyId(id);
    setError(null);
    try {
      const updated = await api<Memory>(`/api/memories/${id}`, {
        method: "PATCH",
        body: JSON.stringify({ content }),
      });
      setMemories((prev) => prev.map((m) => (m.id === id ? updated : m)));
      setEditingId(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : t("saveMemory"));
    } finally {
      setBusyId(null);
    }
  }

  async function forget(id: string) {
    setBusyId(id);
    setError(null);
    try {
      await api<{ forgotten: boolean }>(`/api/memories/${id}`, { method: "DELETE" });
      setMemories((prev) => prev.filter((m) => m.id !== id));
    } catch (e) {
      setError(e instanceof Error ? e.message : t("forgetMemory"));
    } finally {
      setBusyId(null);
    }
  }

  return (
    <section className="flex h-full min-h-[28rem] flex-col bg-card">
      <header className="border-b border-border px-4 py-3">
        <h2 className="text-sm font-medium">{t("memoriesTitle", { folder: folder.name })}</h2>
        <p className="text-xs text-muted">{t("memoriesHelp")}</p>
      </header>
      <div className="flex-1 overflow-y-auto p-4">
        {memories.length === 0 && <p className="text-sm text-muted">{t("noMemories")}</p>}
        <ul className="flex flex-col gap-3">
          {memories.map((memory) => (
            <li key={memory.id} className="rounded-2xl border border-border px-3 py-3">
              {editingId === memory.id ? (
                <textarea
                  value={draft}
                  onChange={(e) => setDraft(e.target.value)}
                  rows={3}
                  className="w-full rounded-xl border border-border bg-transparent px-3 py-2 text-sm"
                />
              ) : (
                <p className="text-sm whitespace-pre-wrap">{memory.content}</p>
              )}
              <p className="mt-2 text-xs text-muted">
                {memory.source} · {memory.type} · {formatWhen(memory.updated_at)}
              </p>
              <div className="mt-2 flex gap-2">
                {editingId === memory.id ? (
                  <>
                    <button
                      type="button"
                      disabled={busyId === memory.id}
                      onClick={() => void save(memory.id)}
                      className="rounded-full bg-foreground px-3 py-1 text-xs text-background disabled:opacity-50"
                    >
                      {t("save")}
                    </button>
                    <button
                      type="button"
                      onClick={() => setEditingId(null)}
                      className="rounded-full border border-border px-3 py-1 text-xs"
                    >
                      {t("cancel")}
                    </button>
                  </>
                ) : (
                  <>
                    <button
                      type="button"
                      onClick={() => {
                        setEditingId(memory.id);
                        setDraft(memory.content);
                      }}
                      className="rounded-full border border-border px-3 py-1 text-xs"
                    >
                      {t("edit")}
                    </button>
                    <button
                      type="button"
                      disabled={busyId === memory.id}
                      onClick={() => void forget(memory.id)}
                      className="rounded-full border border-border px-3 py-1 text-xs text-red-700 disabled:opacity-50"
                    >
                      {t("forget")}
                    </button>
                  </>
                )}
              </div>
            </li>
          ))}
        </ul>
      </div>
      {error && <p className="px-4 pb-3 text-sm text-red-700">{error}</p>}
    </section>
  );
}
