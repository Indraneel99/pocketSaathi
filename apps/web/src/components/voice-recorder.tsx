"use client";

import { useEffect, useRef, useState } from "react";

import { useT } from "@/lib/language-context";

const MAX_MS = 30_000;

type Props = {
  disabled?: boolean;
  onRecorded: (blob: Blob, filename: string) => Promise<void> | void;
};

export function VoiceRecorder({ disabled, onRecorded }: Props) {
  const t = useT();
  const [recording, setRecording] = useState(false);
  const [leftMs, setLeftMs] = useState(MAX_MS);
  const [error, setError] = useState<string | null>(null);
  const recorder = useRef<MediaRecorder | null>(null);
  const tick = useRef<number | null>(null);
  const started = useRef(0);

  useEffect(() => {
    return () => {
      if (tick.current) window.clearInterval(tick.current);
      recorder.current?.stream.getTracks().forEach((t) => t.stop());
    };
  }, []);

  function stopTicker() {
    if (tick.current) window.clearInterval(tick.current);
    tick.current = null;
  }

  async function start() {
    setError(null);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const rec = new MediaRecorder(stream);
      const chunks: Blob[] = [];
      rec.ondataavailable = (e) => {
        if (e.data.size) chunks.push(e.data);
      };
      rec.onstop = () => {
        stream.getTracks().forEach((t) => t.stop());
        stopTicker();
        setRecording(false);
        setLeftMs(MAX_MS);
        const type = rec.mimeType || "audio/webm";
        const blob = new Blob(chunks, { type });
        const filename = type.includes("mp4") ? "voice.mp4" : "voice.webm";
        void onRecorded(blob, filename);
      };
      recorder.current = rec;
      rec.start();
      started.current = Date.now();
      setRecording(true);
      setLeftMs(MAX_MS);
      tick.current = window.setInterval(() => {
        const elapsed = Date.now() - started.current;
        const remain = Math.max(0, MAX_MS - elapsed);
        setLeftMs(remain);
        if (remain === 0 && rec.state === "recording") rec.stop();
      }, 200);
    } catch {
      setError(t("micNeeded"));
    }
  }

  function stop() {
    if (recorder.current?.state === "recording") recorder.current.stop();
  }

  const seconds = Math.ceil(leftMs / 1000);

  return (
    <div className="flex flex-col items-end gap-1">
      <button
        type="button"
        onClick={recording ? stop : start}
        disabled={disabled}
        className={`rounded-full px-4 py-2 text-sm ${
          recording ? "bg-red-600 text-white" : "border border-border"
        } disabled:opacity-50`}
      >
        {recording ? t("stopSeconds", { n: seconds }) : t("speak")}
      </button>
      {recording && (
        <div className="flex h-4 items-end gap-0.5" aria-hidden>
          {[0, 1, 2, 3, 4].map((i) => (
            <span
              key={i}
              className="w-1 animate-pulse rounded-sm bg-red-600"
              style={{ height: `${8 + ((i * 5) % 12)}px`, animationDelay: `${i * 80}ms` }}
            />
          ))}
        </div>
      )}
      {error && <p className="text-xs text-red-700">{error}</p>}
    </div>
  );
}
