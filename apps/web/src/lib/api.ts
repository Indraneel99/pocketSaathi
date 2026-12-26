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
};

export type LanguageCode = "en-IN" | "hi-IN" | "te-IN" | "ta-IN";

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
