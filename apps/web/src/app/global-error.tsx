"use client";

import { t } from "@/lib/i18n";

export default function GlobalError({
  error,
  retry,
}: {
  error: unknown;
  retry: () => void;
}) {
  void error;
  return (
    <html lang="en">
      <body
        style={{
          margin: 0,
          minHeight: "100dvh",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          fontFamily: "system-ui, sans-serif",
          background: "#fbfaf7",
          color: "#1c1917",
        }}
      >
        <main style={{ maxWidth: "32rem", padding: "1.5rem" }}>
          <h1 style={{ fontSize: "1.25rem" }}>{t("en-IN", "errorTitle")}</h1>
          <p style={{ color: "#78716c" }}>{t("en-IN", "errorBody")}</p>
          <button
            type="button"
            onClick={() => retry()}
            style={{
              border: 0,
              borderRadius: 999,
              background: "#1c1917",
              color: "#fff",
              padding: "0.5rem 1rem",
            }}
          >
            {t("en-IN", "tryAgain")}
          </button>
        </main>
      </body>
    </html>
  );
}
