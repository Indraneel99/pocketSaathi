"use client";

import { createContext, useContext, type ReactNode } from "react";

import type { LanguageCode } from "@/lib/api";
import { t, type I18nKey } from "@/lib/i18n";

const LanguageContext = createContext<LanguageCode>("en-IN");

export function LanguageProvider({ language, children }: { language: LanguageCode; children: ReactNode }) {
  return <LanguageContext.Provider value={language}>{children}</LanguageContext.Provider>;
}

export function useLanguage(): LanguageCode {
  return useContext(LanguageContext);
}

export function useT() {
  const language = useLanguage();
  return (key: I18nKey, vars?: Record<string, string | number>) => t(language, key, vars);
}
