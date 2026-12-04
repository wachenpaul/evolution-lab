import { useEffect, useRef, useState } from 'react';
import { isAccessError, type AuditEvent, type LabApi } from './api';

export type Resource<T> = { data: T | null; error: unknown; pending: boolean };

export function useResource<T>(load: ((signal: AbortSignal) => Promise<T>) | null): Resource<T> {
  const [snapshot, setSnapshot] = useState<{ load: typeof load; value: Resource<T> }>({
    load: null, value: { data: null, error: null, pending: false },
  });

  useEffect(() => {
    if (!load) return;
    const controller = new AbortController();
    load(controller.signal).then(
      (data) => {
        if (!controller.signal.aborted) setSnapshot({ load, value: { data, error: null, pending: false } });
      },
      (error: unknown) => {
        if (!controller.signal.aborted) setSnapshot({ load, value: { data: null, error, pending: false } });
      },
    );
    return () => controller.abort();
  }, [load]);

  if (!load) return { data: null, error: null, pending: false };
  return snapshot.load === load ? snapshot.value : { data: null, error: null, pending: true };
}

export type ReplayStatus = 'Connecting' | 'Connected' | 'Reconnecting' | 'Access required' | 'Paused';
const VISIBLE_EVENTS = 200;

export function useRunEvents(api: LabApi, runId: string) {
  const [timeline, setTimeline] = useState<AuditEvent[]>([]);
  const [status, setStatus] = useState<ReplayStatus>('Connecting');
  const [paused, setPaused] = useState(false);
  const [replay, setReplay] = useState(0);
  const position = useRef(0);

  useEffect(() => {
    if (paused) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    let failures = 0;

    async function read() {
      try {
        await api.events(runId, position.current, controller.signal, (item) => {
          if (controller.signal.aborted || item.seq <= position.current) return;
          position.current = item.seq;
          setTimeline((current) => [...current.slice(-(VISIBLE_EVENTS - 1)), item]);
          setStatus('Connected');
        });
        if (controller.signal.aborted) return;
        failures = 0;
        setStatus('Connected');
      } catch (error) {
        if (controller.signal.aborted) return;
        if (isAccessError(error)) {
          setStatus('Access required');
          return;
        }
        failures += 1;
        setStatus('Reconnecting');
      }
      timer = setTimeout(read, Math.min(1_500 * 2 ** failures, 12_000));
    }

    void read();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [api, runId, paused, replay]);

  return {
    timeline,
    status: paused ? 'Paused' as const : status,
    paused,
    togglePause: () => { setStatus('Connecting'); setPaused((prior) => !prior); },
    replayFromStart: () => {
      position.current = 0;
      setTimeline([]);
      setPaused(false);
      setStatus('Connecting');
      setReplay((prior) => prior + 1);
    },
  };
}
