import { useEffect, useRef, useState } from 'react';
import type { LoopClient } from './client';
import type { TraceEvent, Transcript } from './types';

export type Polled<T> = { data: T | null; error: boolean; loading: boolean };

/** Poll `load` every `ms` (0 = once). The key restarts the poll and discards stale data. */
export function usePolled<T>(load: ((signal: AbortSignal) => Promise<T>) | null, key: string, ms: number): Polled<T> {
  const [state, setState] = useState<{ key: string; data: T | null; error: boolean }>({ key: '', data: null, error: false });
  const loadRef = useRef(load);
  useEffect(() => { loadRef.current = load; });
  const enabled = load !== null;
  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function tick() {
      try {
        const data = await loadRef.current!(controller.signal);
        if (!controller.signal.aborted) setState({ key, data, error: false });
      } catch {
        if (!controller.signal.aborted) setState((prior) => ({ key, data: prior.key === key ? prior.data : null, error: true }));
      }
      if (ms > 0 && !controller.signal.aborted) timer = setTimeout(tick, ms);
    }
    void tick();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [key, ms, enabled]);
  if (!enabled) return { data: null, error: false, loading: false };
  return state.key === key ? { data: state.data, error: state.error, loading: false } : { data: null, error: false, loading: true };
}

export type TranscriptState = { events: TraceEvent[]; live: boolean; ended: boolean; error: boolean; loading: boolean };

/** Incrementally read a session transcript; while the session is live, poll every 2 s with ?offset=next. */
export function useTranscript(client: LoopClient, run: string, agent: string, session: string, liveHint: boolean): TranscriptState {
  const key = `${run}|${agent}|${session}`;
  const [state, setState] = useState<{ key: string; events: TraceEvent[]; live: boolean; ended: boolean; error: boolean }>(
    { key: '', events: [], live: false, ended: false, error: false });
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    let offset = 0;
    let events: TraceEvent[] = [];
    async function tick() {
      let again = false;
      try {
        const page: Transcript = await client.session(run, agent, session, offset, controller.signal);
        if (controller.signal.aborted) return;
        if (page.next < offset) events = []; // the transcript restarted
        events = page.next < offset ? page.events : [...events, ...page.events];
        offset = page.next;
        again = page.live || (liveHint && !page.ended);
        setState({ key, events, live: page.live, ended: page.ended, error: false });
      } catch {
        if (controller.signal.aborted) return;
        again = true;
        setState((prior) => ({ ...prior, key, error: true }));
      }
      if (again && !controller.signal.aborted) timer = setTimeout(tick, 2000);
    }
    void tick();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [client, run, agent, session, liveHint, key]);
  if (state.key !== key) return { events: [], live: false, ended: false, error: false, loading: true };
  return { ...state, loading: false };
}
