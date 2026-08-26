import { useCallback, useEffect, useRef, useState } from "react";

interface PollOptions<T> {
  fetcher: () => Promise<T>;
  intervalMs?: number;
  enabled?: boolean;
  shouldStop?: (data: T) => boolean;
}

export function useWorkflowPolling<T>({
  fetcher,
  intervalMs = 3000,
  enabled = true,
  shouldStop,
}: PollOptions<T>) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const stoppedRef = useRef(false);

  const poll = useCallback(async () => {
    if (stoppedRef.current) return;
    setLoading(true);
    try {
      const result = await fetcher();
      setData(result);
      setError(null);
      if (shouldStop?.(result)) {
        stoppedRef.current = true;
        return;
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Polling failed");
    } finally {
      setLoading(false);
    }
  }, [fetcher, shouldStop]);

  useEffect(() => {
    if (!enabled) return;
    stoppedRef.current = false;
    void poll();

    const tick = () => {
      if (stoppedRef.current) return;
      timerRef.current = setTimeout(async () => {
        await poll();
        tick();
      }, intervalMs);
    };
    tick();

    return () => {
      if (timerRef.current) clearTimeout(timerRef.current);
      stoppedRef.current = true;
    };
  }, [enabled, intervalMs, poll]);

  const refresh = useCallback(() => {
    stoppedRef.current = false;
    void poll();

    // Restart the interval loop since the previous one may have exited.
    if (timerRef.current) clearTimeout(timerRef.current);
    const tick = () => {
      if (stoppedRef.current) return;
      timerRef.current = setTimeout(async () => {
        await poll();
        tick();
      }, intervalMs);
    };
    tick();
  }, [poll, intervalMs]);

  return { data, error, loading, refresh };
}
