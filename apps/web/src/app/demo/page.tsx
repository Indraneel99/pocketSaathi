"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { api, ApiError, LANGUAGES, type Me } from "@/lib/api";

type Step = {
  key: string;
  label: string;
  model: string;
  ms: number;
  output: Record<string, unknown>;
};

type DemoResult = {
  language: string;
  steps: Step[];
  reply_text: string;
  audio_b64: string | null;
};

const EXAMPLES = [
  "Find flight options from Hyderabad to Delhi next Friday",
  "कल सुबह 10 बजे डॉक्टर के साथ अपॉइंटमेंट कैलेंडर में डालो",
  "నా ఇమెయిల్‌లో Razorpay నుండి వచ్చిన ఇంటర్వ్యూ మెయిల్ వెతుకు",
  "என் அமேசான் ஆர்டர் எப்போது வரும் என்று பார்",
];

const MAX_RECORD_MS = 25_000;

function languageLabel(code: string) {
  const l = LANGUAGES.find((x) => x.code === code);
  return l ? `${l.label} · ${l.native}` : code;
}

function StepOutput({ step }: { step: Step }) {
  const o = step.output;
  switch (step.key) {
    case "stt":
      return (
        <p>
          “{String(o.transcript)}” <span className="text-muted">detected {String(o.detected_language)}</span>
        </p>
      );
    case "lid":
      return (
        <p>
          {languageLabel(String(o.language))} <span className="text-muted">script {String(o.script)}</span>
        </p>
      );
    case "embed":
      return (
        <p>
          Saved under <span className="font-medium">{String(o.folder)}</span>{" "}
          <span className="text-muted">
            {Object.entries(o.top_scores as Record<string, number>)
              .map(([k, v]) => `${k} ${v.toFixed(2)}`)
              .join(" · ")}
          </span>
        </p>
      );
    case "plan":
      return (
        <div>
          <span className="font-mono text-accent">{String(o.tool ?? "no tool")}</span>
          <pre className="mt-1 whitespace-pre-wrap break-words font-mono text-xs text-muted">
            {JSON.stringify(o.arguments ?? o.text, null, 2)}
          </pre>
        </div>
      );
    case "reply":
      return <p className="text-base">{String(o.text)}</p>;
    case "tts":
      return (
        <p>
          Voice <span className="font-mono">{String(o.voice)}</span>
        </p>
      );
    default:
      return <pre className="font-mono text-xs">{JSON.stringify(o)}</pre>;
  }
}

export default function DemoPage() {
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const [text, setText] = useState("");
  const [running, setRunning] = useState(false);
  const [recording, setRecording] = useState(false);
  const [result, setResult] = useState<DemoResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const recorder = useRef<MediaRecorder | null>(null);
  const audioEl = useRef<HTMLAudioElement | null>(null);

  useEffect(() => {
    api<Me>("/api/me")
      .then(setMe)
      .catch((e) => {
        if (e instanceof ApiError && e.status === 401) router.replace("/");
      });
  }, [router]);

  useEffect(() => {
    if (result?.audio_b64 && audioEl.current) {
      audioEl.current.src = `data:audio/wav;base64,${result.audio_b64}`;
      audioEl.current.play().catch(() => {});
    }
  }, [result]);

  async function run(body: FormData) {
    setRunning(true);
    setError(null);
    setResult(null);
    try {
      const res = await fetch("/api/demo/run", { method: "POST", body, credentials: "include" });
      if (!res.ok) throw new Error((await res.json().catch(() => null))?.detail ?? res.statusText);
      setResult(await res.json());
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setRunning(false);
    }
  }

  function submitText(value: string) {
    if (!value.trim()) return;
    setText(value);
    const body = new FormData();
    body.append("text", value);
    run(body);
  }

  async function toggleRecording() {
    if (recording) {
      recorder.current?.stop();
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const rec = new MediaRecorder(stream);
      const chunks: Blob[] = [];
      rec.ondataavailable = (e) => chunks.push(e.data);
      rec.onstop = () => {
        stream.getTracks().forEach((t) => t.stop());
        setRecording(false);
        const blob = new Blob(chunks, { type: rec.mimeType || "audio/webm" });
        const body = new FormData();
        body.append("audio", blob, rec.mimeType.includes("mp4") ? "voice.mp4" : "voice.webm");
        run(body);
      };
      recorder.current = rec;
      rec.start();
      setRecording(true);
      setTimeout(() => rec.state === "recording" && rec.stop(), MAX_RECORD_MS);
    } catch {
      setError("Microphone permission is needed for voice notes");
    }
  }

  if (!me) return null;

  const totalMs = result?.steps.reduce((a, s) => a + s.ms, 0) ?? 0;

  return (
    <main className="flex flex-1 flex-col">
      <header className="flex items-center justify-between border-b border-border px-6 py-3">
        <span className="font-medium text-accent">pocketSaathi</span>
        <Link href="/app" className="text-sm text-muted underline">
          Back to my computer
        </Link>
      </header>

      <section className="mx-auto flex w-full max-w-3xl flex-col gap-5 p-6">
        <div>
          <h1 className="text-xl font-semibold">Sarvam pipeline, live</h1>
          <p className="text-sm text-muted">
            Speak or type a task in English, Hindi, Telugu or Tamil. Each step below is a real Sarvam API call.
            Nothing is sent, booked or changed.
          </p>
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            submitText(text);
          }}
          className="flex gap-2"
        >
          <input
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder="Ask pocketSaathi to do something..."
            className="flex-1 rounded-full border border-border bg-transparent px-4 py-2"
            disabled={running || recording}
          />
          <button
            type="button"
            onClick={toggleRecording}
            disabled={running}
            className={`rounded-full px-4 py-2 text-sm ${recording ? "bg-red-600 text-white" : "border border-border"}`}
          >
            {recording ? "Stop" : "🎙 Speak"}
          </button>
          <button
            type="submit"
            disabled={running || recording || !text.trim()}
            className="rounded-full bg-foreground px-4 py-2 text-sm text-background disabled:opacity-50"
          >
            {running ? "Running..." : "Run"}
          </button>
        </form>

        <div className="flex flex-wrap gap-2">
          {EXAMPLES.map((ex) => (
            <button
              key={ex}
              onClick={() => submitText(ex)}
              disabled={running || recording}
              className="rounded-full border border-border px-3 py-1 text-xs text-muted hover:text-foreground"
            >
              {ex}
            </button>
          ))}
        </div>

        {error && <p className="text-sm text-red-700">{error}</p>}
        {running && <p className="text-sm text-muted">Calling Sarvam models...</p>}

        {result && (
          <ol className="flex flex-col gap-3">
            {result.steps.map((step, i) => (
              <li key={step.key} className="rounded-xl border border-border p-4">
                <div className="mb-2 flex items-center justify-between text-xs">
                  <span className="font-medium">
                    {i + 1}. {step.label}
                  </span>
                  <span className="flex items-center gap-2">
                    <span className="rounded-full bg-accent/10 px-2 py-0.5 font-mono text-accent">{step.model}</span>
                    <span className="text-muted">{step.ms} ms</span>
                  </span>
                </div>
                <div className="text-sm">
                  <StepOutput step={step} />
                </div>
              </li>
            ))}
            <li className="flex items-center justify-between text-xs text-muted">
              <span>
                {result.steps.length} Sarvam calls · {(totalMs / 1000).toFixed(1)} s total
              </span>
              <audio ref={audioEl} controls className="h-8" />
            </li>
          </ol>
        )}
      </section>
    </main>
  );
}
