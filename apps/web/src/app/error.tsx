"use client";

import Link from "next/link";
import { useEffect } from "react";

import { t } from "@/lib/i18n";

export default function Error({
  error,
  retry,
}: {
  error: unknown;
  retry: () => void;
}) {
  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <main className="mx-auto flex min-h-dvh max-w-lg flex-col justify-center gap-4 px-6">
      <h1 className="text-xl font-semibold">{t("en-IN", "errorTitle")}</h1>
      <p className="text-sm text-muted">{t("en-IN", "errorBody")}</p>
      <div className="flex gap-3">
        <button
          type="button"
          onClick={() => retry()}
          className="rounded-full bg-foreground px-4 py-2 text-sm text-background"
        >
          {t("en-IN", "tryAgain")}
        </button>
        <Link href="/" className="rounded-full border border-border px-4 py-2 text-sm">
          {t("en-IN", "errorHome")}
        </Link>
      </div>
    </main>
  );
}
