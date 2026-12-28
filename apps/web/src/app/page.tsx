import { cookies } from "next/headers";
import { redirect } from "next/navigation";

const ERRORS: Record<string, string> = {
  missing_scopes:
    "pocketSaathi needs access to Gmail and Calendar. Please sign in again and tick both boxes on Google's consent screen.",
  access_denied: "Sign-in was cancelled.",
  invalid_state: "Your sign-in session expired. Please try again.",
  token_exchange_failed: "Google sign-in failed. Please try again.",
  no_refresh_token: "Google didn't grant offline access. Please try signing in again.",
};

const TAGLINES = [
  "A personal assistant that does the work.",
  "आपका निजी सहायक, जो काम करके दिखाए।",
  "మీ పని చేసి పెట్టే వ్యక్తిగత సహాయకుడు.",
  "உங்கள் வேலையைச் செய்து முடிக்கும் தனிப்பட்ட உதவியாளர்.",
];

const FEATURES = [
  { title: "Your inbox and calendar", body: "Reads Gmail and Calendar so it knows what's going on in your life." },
  { title: "Its own computer", body: "Browses, fills forms and books things on a computer dedicated to you." },
  { title: "Asks before acting", body: "Nothing is sent, booked or submitted without your approval." },
];

async function signedInPath(): Promise<string | null> {
  const session = (await cookies()).get("ps_session")?.value;
  if (!session) return null;
  const api = process.env.API_BASE_URL ?? "http://localhost:8000";
  try {
    const res = await fetch(`${api}/api/me`, {
      headers: { cookie: `ps_session=${session}` },
      cache: "no-store",
    });
    if (!res.ok) return null;
    const me = (await res.json()) as { onboarded?: boolean };
    return me.onboarded ? "/app" : "/onboarding";
  } catch {
    return null;
  }
}

export default async function Home({ searchParams }: PageProps<"/">) {
  const { error } = await searchParams;
  const errorText = typeof error === "string" ? (ERRORS[error] ?? `Sign-in failed (${error}).`) : null;
  if (!errorText) {
    const next = await signedInPath();
    if (next) redirect(next);
  }

  return (
    <main className="mx-auto flex w-full max-w-3xl flex-1 flex-col justify-center gap-10 px-6 py-16">
      <div className="flex flex-col gap-4">
        <span className="text-sm font-medium tracking-wide text-accent">pocketSaathi</span>
        <h1 className="text-4xl font-semibold leading-tight sm:text-5xl">{TAGLINES[0]}</h1>
        <ul className="flex flex-col gap-1 text-lg text-muted">
          {TAGLINES.slice(1).map((t) => (
            <li key={t}>{t}</li>
          ))}
        </ul>
      </div>

      {errorText && (
        <p role="alert" className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">
          {errorText}
        </p>
      )}

      <div>
        <a
          href="/api/auth/google/start"
          className="inline-flex items-center gap-3 rounded-full bg-foreground px-6 py-3 text-background transition hover:opacity-90"
        >
          Sign in with Google
        </a>
        <p className="mt-3 text-sm text-muted">
          You&apos;ll be asked to allow Gmail and Calendar access. English, हिन्दी, తెలుగు, தமிழ்.
        </p>
      </div>

      <section className="grid gap-4 sm:grid-cols-3">
        {FEATURES.map((f) => (
          <div key={f.title} className="rounded-xl border border-border bg-card p-4">
            <h2 className="font-medium">{f.title}</h2>
            <p className="mt-1 text-sm text-muted">{f.body}</p>
          </div>
        ))}
      </section>
    </main>
  );
}
