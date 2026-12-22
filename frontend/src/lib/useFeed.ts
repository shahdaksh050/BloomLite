"use client";

import { useEffect, useState } from "react";
import { apiGet } from "./api";

export function useFeed<T>(path: string) {
  const [result, setResult] = useState<{ path: string; data: T | null; error: string }>();

  useEffect(() => {
    let latest = 0;
    async function load() {
      const request = ++latest;
      try {
        const data = await apiGet<T>(path);
        if (request === latest) setResult({ path, data, error: "" });
      } catch {
        if (request === latest) setResult({ path, data: null, error: "Feed unavailable. Retrying…" });
      }
    }
    load();
    window.addEventListener("bloomlite-refresh", load);
    return () => {
      latest++;
      window.removeEventListener("bloomlite-refresh", load);
    };
  }, [path]);

  return result?.path === path ? result : { data: null, error: "" };
}
