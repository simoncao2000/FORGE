import { useEffect, useRef } from "react";
import type { SectionId } from "../types";

const CHORDS: Record<string, SectionId> = {
  o: "overview",
  a: "activity",
  s: "skills",
  m: "mastery",
  r: "reviews",
  p: "projects",
  e: "evidence",
  ",": "settings",
};

export const SHORTCUTS: Array<{ keys: string[]; label: string }> = [
  { keys: ["g", "o"], label: "Overview" },
  { keys: ["g", "a"], label: "Activity" },
  { keys: ["g", "s"], label: "Skill map" },
  { keys: ["g", "m"], label: "Mastery & gaps" },
  { keys: ["g", "r"], label: "Reviews" },
  { keys: ["g", "p"], label: "Projects" },
  { keys: ["g", "e"], label: "Evidence" },
  { keys: ["g", ","], label: "Settings" },
  { keys: ["?"], label: "This list" },
];

function isTyping(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  if (!el) return false;
  return el.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName);
}

/** `g` then a letter jumps to a section; `?` opens the shortcut sheet. */
export function useShortcuts(go: (s: SectionId) => void, toggleHelp: () => void) {
  const armedAt = useRef(0);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey || isTyping(e.target)) return;
      if (e.key === "?") {
        toggleHelp();
        return;
      }
      if (e.key === "g") {
        armedAt.current = Date.now();
        return;
      }
      const target = CHORDS[e.key];
      if (target && Date.now() - armedAt.current < 1200) {
        armedAt.current = 0;
        go(target);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [go, toggleHelp]);
}
