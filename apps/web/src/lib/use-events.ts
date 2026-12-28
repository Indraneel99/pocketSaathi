"use client";

import { useEffect, useRef } from "react";

import { openEvents, type ServerEvent } from "@/lib/api";

/** Subscribe to the session WebSocket. The latest handler is always used. */
export function useEvents(enabled: boolean, onEvent: (event: ServerEvent) => void) {
  const handler = useRef(onEvent);

  useEffect(() => {
    handler.current = onEvent;
  }, [onEvent]);

  useEffect(() => {
    if (!enabled) return;
    return openEvents((event) => handler.current(event));
  }, [enabled]);
}
