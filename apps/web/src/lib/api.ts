export type Me = {
  id: string;
  email: string;
  name: string | null;
  picture_url: string | null;
  default_language: LanguageCode;
  timezone: string;
  voice_replies: boolean;
  onboarded: boolean;
  google_connected: boolean;
};

export type ComputerStatus = {
  status: "none" | "starting" | "ready" | "stopped" | "error";
  vnc_url: string | null;
  last_error: string | null;
  // The user has taken over; vnc_url is interactive and the agent sends no input.
  user_control: boolean;
};

export type LanguageCode = "en-IN" | "hi-IN" | "te-IN" | "ta-IN";

// Mirrors services/api/app/schemas.py; keep both in sync.
export type Folder = {
  id: string;
  name: string;
  icon: string | null;
  is_default: boolean;
  chat_count: number;
};

export type Chat = {
  id: string;
  folder_id: string | null;
  title: string | null;
  kind: string;
  created_at: string;
  updated_at: string;
};

export type ApprovalStatus = "pending" | "denied" | "executed" | "failed";
export type ApprovalDecision = "allow_once" | "allow_task" | "deny";

export type Approval = {
  id: string;
  chat_id: string | null;
  task_id: string | null;
  tool: string;
  args: Record<string, unknown>;
  summary_localized: string | null;
  preview: Record<string, unknown> | null;
  status: ApprovalStatus;
  decision: ApprovalDecision | null;
  result: unknown;
  created_at: string;
  resolved_at: string | null;
};

export type Message = {
  id: string;
  chat_id: string;
  role: "user" | "assistant" | "card";
  content: string | null;
  language: LanguageCode | null;
  meta: Record<string, unknown> | null;
  audio_url: string | null;
  created_at: string;
  approval: Approval | null;
};

export type Memory = {
  id: string;
  folder_id: string | null;
  content: string;
  type: string;
  source: string;
  source_ref: string | null;
  created_at: string;
  updated_at: string;
};

export type Suggestion = {
  id: string;
  folder_id: string | null;
  summary_localized: string;
  action: Record<string, unknown> | null;
  status: string;
  created_at: string;
  chat_id?: string | null;
};

export type TaskStatus =
  | "queued"
  | "running"
  | "waiting_approval"
  | "waiting_user"
  | "done"
  | "failed"
  | "cancelled";

export type QuestionKind = "question" | "login" | "otp" | "captcha" | "payment" | "takeover" | "other";

export type Task = {
  id: string;
  chat_id: string | null;
  kind: string;
  goal: string;
  status: TaskStatus;
  result: unknown;
  error: string | null;
  step_count: number;
  question: { kind: QuestionKind; text: string } | null;
  created_at: string;
  updated_at: string;
};

export type TaskStep = {
  id: string;
  task_id: string;
  index: number;
  action: { action?: string; thought?: string; text?: string; url?: string; id?: number } | null;
  outcome: { ok?: boolean; error?: string; message?: string } | null;
  screenshot_path: string | null;
  created_at: string;
};

export type Activity = {
  id: string;
  task_id: string | null;
  event: string;
  details: Record<string, unknown> | null;
  created_at: string;
};

export type TaskDetail = Task & {
  steps: TaskStep[];
  activity: Activity[];
};

export const ACTIVE_TASK_STATUSES: TaskStatus[] = ["queued", "running", "waiting_approval", "waiting_user"];

export type OnboardingProgress = {
  step: "inbox" | "calendar" | "memory" | "greeting" | "done";
  status: "started" | "done" | "error";
  detail: string | null;
  emails_indexed: number | null;
};

export type OnboardingStatus = {
  indexed: boolean;
  emails_indexed: number;
  history_id: string | null;
  progress: OnboardingProgress | null;
  steps: Partial<Record<OnboardingProgress["step"], OnboardingProgress>>;
  computer: ComputerStatus;
  greeting: Message | null;
  briefings_chat_id: string | null;
};

export type ServerEvent =
  | { type: "hello"; data: Record<string, never> }
  | { type: "message.created"; data: { message: Message } }
  | { type: "message.audio_ready"; data: { message_id: string; chat_id: string; audio_url: string } }
  | { type: "turn.status"; data: { chat_id: string; running: boolean } }
  | { type: "chat.updated" | "chat.filed"; data: { chat: Chat } }
  | { type: "approval.requested" | "approval.resolved"; data: { approval: Approval } }
  | { type: "task.updated"; data: { task: Task } }
  | { type: "task.step"; data: { step: TaskStep } }
  | { type: "computer.status"; data: ComputerStatus }
  | { type: "onboarding.progress"; data: OnboardingProgress }
  | { type: "suggestion.created"; data: { suggestion: Suggestion } }
  | {
      type: "memory.updated";
      data: { id: string; folder_id: string | null; content: string; action: string };
    };

// Next.js rewrites don't proxy websockets (D016), so local dev talks to :8000.
// Production is one origin behind Caddy, so the page origin is the API origin (D039).
function eventsOrigin(): string {
  const configured = process.env.NEXT_PUBLIC_API_BASE_URL;
  if (configured) return configured;
  if (typeof window !== "undefined") {
    const { port, origin } = window.location;
    if (!port || port !== "3000") return origin;
  }
  return "http://localhost:8000";
}

export function openEvents(onEvent: (e: ServerEvent) => void): () => void {
  let ws: WebSocket | null = null;
  let closed = false;
  let retry = 0;
  const connect = () => {
    ws = new WebSocket(eventsOrigin().replace(/^http/, "ws") + "/api/ws");
    ws.onopen = () => {
      retry = 0;
    };
    ws.onmessage = (m) => onEvent(JSON.parse(m.data) as ServerEvent);
    ws.onclose = () => {
      if (!closed) setTimeout(connect, Math.min(1000 * 2 ** retry++, 15000));
    };
  };
  connect();
  return () => {
    closed = true;
    ws?.close();
  };
}

export const LANGUAGES: { code: LanguageCode; label: string; native: string }[] = [
  { code: "en-IN", label: "English", native: "English" },
  { code: "hi-IN", label: "Hindi", native: "हिन्दी" },
  { code: "te-IN", label: "Telugu", native: "తెలుగు" },
  { code: "ta-IN", label: "Tamil", native: "தமிழ்" },
];

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    credentials: "include",
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {}
    throw new ApiError(res.status, detail);
  }
  return res.json() as Promise<T>;
}
