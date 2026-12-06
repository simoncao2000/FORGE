import { useCallback, useEffect, useRef, useState } from "react";

export interface AsyncState<T> {
  data: T | null;
  error: string | null;
  loading: boolean;
  reload: () => void;
}

export function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "Unexpected error";
}

interface Settled<T> {
  key: string;
  tick: number;
  data: T | null;
  error: string | null;
}

/** Runs `load` on mount and whenever `key` changes; stale responses are dropped. */
export function useAsync<T>(load: () => Promise<T>, key: string): AsyncState<T> {
  // Result, error and the key/tick they belong to live together, so none can leak across keys.
  const [settled, setSettled] = useState<Settled<T> | null>(null);
  const [tick, setTick] = useState(0);
  const loadRef = useRef(load);
  loadRef.current = load;

  useEffect(() => {
    let cancelled = false;
    loadRef
      .current()
      .then((value) => {
        if (!cancelled) setSettled({ key, tick, data: value, error: null });
      })
      .catch((e: unknown) => {
        if (cancelled) return;
        setSettled((prev) => ({ key, tick, data: prev?.key === key ? prev.data : null, error: errorMessage(e) }));
      });
    return () => {
      cancelled = true;
    };
  }, [key, tick]);

  const reload = useCallback(() => setTick((n) => n + 1), []);
  const sameKey = settled !== null && settled.key === key;
  const current = sameKey && settled.tick === tick ? settled : null;
  return {
    data: sameKey ? settled.data : null,
    error: current?.error ?? null,
    loading: current === null,
    reload,
  };
}
