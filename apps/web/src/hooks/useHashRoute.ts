import { useCallback, useEffect, useState } from "react";
import type { SectionId } from "../types";

export interface HashRoute {
  section: SectionId;
  itemId: string | null;
  params: URLSearchParams;
}

const VALID_SECTIONS: ReadonlySet<string> = new Set<SectionId>([
  "overview",
  "activity",
  "skills",
  "mastery",
  "reviews",
  "projects",
  "evidence",
  "settings",
]);

function safeDecode(segment: string | undefined): string | null {
  if (!segment) return null;
  try {
    return decodeURIComponent(segment);
  } catch {
    return segment;
  }
}

export function parseHash(rawHash: string): HashRoute {
  const cleaned = rawHash.replace(/^#\/?/, "");
  const [pathPart, queryPart = ""] = cleaned.split("?", 2);
  const segments = pathPart.split("/").filter(Boolean);
  const first = segments[0] ?? "overview";
  const section: SectionId = VALID_SECTIONS.has(first)
    ? (first as SectionId)
    : "overview";
  return { section, itemId: safeDecode(segments[1]), params: new URLSearchParams(queryPart) };
}

export function buildHash(
  section: SectionId,
  itemId?: string | null,
  params?: Record<string, string | undefined>,
): string {
  const base = itemId
    ? `#/${section}/${encodeURIComponent(itemId)}`
    : `#/${section}`;
  if (!params) return base;
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v) qs.set(k, v);
  }
  const str = qs.toString();
  return str ? `${base}?${str}` : base;
}

export function useHashRoute() {
  const [route, setRoute] = useState<HashRoute>(() =>
    parseHash(typeof window !== "undefined" ? window.location.hash : ""),
  );

  useEffect(() => {
    const onHashChange = () => setRoute(parseHash(window.location.hash));
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, []);

  const navigate = useCallback(
    (
      section: SectionId,
      itemId?: string | null,
      params?: Record<string, string | undefined>,
    ) => {
      const next = buildHash(section, itemId, params);
      if (window.location.hash !== next) {
        window.location.hash = next;
      }
      setRoute(parseHash(next));
    },
    [],
  );

  return { route, navigate };
}
