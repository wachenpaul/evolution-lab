export type RunState = 'DRAFT' | 'PREFLIGHT' | 'READY' | 'RUNNING' | 'PAUSING' | 'DRAINING' |
  'PAUSED' | 'STOPPING' | 'STOPPED' | 'COMPLETED' | 'FAILED' | 'RECOVERY_REQUIRED';

export type RunControl = {
  id: string;
  mode?: 'synthetic-fixtures' | null;
  state: RunState;
  revision: number;
  manifest_hash: string;
  deadline: number | null;
  token_limit: number;
  step_limit: number;
  max_jobs: number;
  scheduler_slots?: number | null;
  wall_seconds: number;
  tokens_used: number;
  steps_used: number;
  tokens_reserved: number;
  steps_reserved: number;
  active_or_unknown_jobs: number;
  admission_open: boolean;
  expired_active_jobs: string[];
  clock_reliable: boolean;
};

export type Job = {
  id: string;
  status: string;
  deadline: number | null;
  tokens_reserved: number;
  steps_reserved: number;
  tokens_used: number | null;
  steps_used: number | null;
};

export type RecordSummary = { id: string; label: string; kind: string; status: string; detail?: string };
export type Artifact = {
  id: number;
  name: string;
  kind: 'text' | 'diff' | 'png' | 'snapshot';
  size: number;
  sha256: string;
  occurred_at: number;
  job_id: string | null;
  snapshot_sha256: string | null;
};
export type Collection<T> = { items: T[]; next_cursor?: string | null };
export type Health = { schema_version: 1; status: 'ok'; runtime_enabled: boolean };
export type MetricWindow = '5m' | '15m' | '1h' | 'run';
export type Metric = {
  ts: number;
  run_id: string;
  scope: string;
  worker_id: string | null;
  metric: string;
  value: number | null;
  unit: string;
  source: string;
  window: string;
  quality: 'observed' | 'estimated' | 'stale' | 'unavailable';
};
export type AuditEvent = { seq: number; run_id: string; at: number; kind: string; payload: Record<string, unknown> };
export type ActivityEvent = { cursor: number; occurred_at: number; kind: string; job_id: string | null; turn_id: string | null; step: number | null };
export type ObserverSummary = {
  status: 'unavailable' | 'incomplete' | 'complete';
  source_sha256: string | null;
  sources: ActivityEvent[];
  event_counts: [string, number][];
  next_cursor: number | null;
};
export type CommandAction = 'start' | 'pause' | 'drain' | 'resume' | 'stop';
export type ControlCommand = {
  command_id: string;
  action: CommandAction;
  expected_revision: number;
  reason: string;
  confirmed?: boolean;
};

const MAX_EVENT_BUFFER = 128 * 1024;
const API_PATH = '/api/v1';
const REQUEST_TIMEOUT_MS = 15_000;

export class ApiError extends Error {
  constructor(readonly status: number) {
    super(status === 0 ? 'The local API could not be reached.' : `The API returned HTTP ${status}.`);
  }
}

export function isAccessError(error: unknown) {
  return error instanceof ApiError && (error.status === 401 || error.status === 403);
}

function parseFrame(frame: string, runId: string): AuditEvent | null {
  const data = [];
  let id = '';
  for (const line of frame.split(/\r?\n/)) {
    if (line.startsWith('id:')) id = line.slice(3).trim();
    if (line.startsWith('data:')) data.push(line.slice(5).replace(/^ /, ''));
  }
  if (!data.length) return null;
  const item: AuditEvent = JSON.parse(data.join('\n'));
  if (!item || String(item.seq) !== id || !Number.isSafeInteger(item.seq) || item.seq <= 0 ||
      item.run_id !== runId || !Number.isFinite(item.at) || typeof item.kind !== 'string' ||
      !item.payload || typeof item.payload !== 'object' || Array.isArray(item.payload)) {
    throw new Error('Invalid event record.');
  }
  return item;
}

export class LabApi {
  constructor(private readonly token: string) {}

  private async open(path: string, init?: RequestInit): Promise<Response> {
    const headers = new Headers(init?.headers);
    if (this.token) headers.set('Authorization', `Bearer ${this.token}`);
    const timeout = AbortSignal.timeout(REQUEST_TIMEOUT_MS);
    const signal = init?.signal ? AbortSignal.any([init.signal, timeout]) : timeout;
    const response = await fetch(`${API_PATH}${path}`, {
      ...init, headers, signal, cache: 'no-store', credentials: 'same-origin', redirect: 'error',
    }).catch((error: unknown) => {
      if (init?.signal?.aborted) throw error;
      throw new ApiError(0);
    });
    if (!response.ok) throw new ApiError(response.status);
    return response;
  }

  private async read<T>(path: string, signal?: AbortSignal): Promise<T> {
    const response = await this.open(path, { signal, headers: { Accept: 'application/json' } });
    return response.json();
  }

  private async write<T>(path: string, data: object, method: 'POST' | 'PATCH' = 'POST'): Promise<T> {
    const response = await this.open(path, {
      method, headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify(data),
    });
    return response.json();
  }

  private runPath(runId: string) {
    return `/runs/${encodeURIComponent(runId)}`;
  }

  health(signal?: AbortSignal) {
    return this.read<Health>('/health', signal);
  }

  runs(signal?: AbortSignal, cursor?: string) {
    return this.read<Collection<RunControl>>(`/runs${cursor ? `?after=${encodeURIComponent(cursor)}` : ''}`, signal);
  }

  control(runId: string, signal?: AbortSignal) {
    return this.read<RunControl>(`${this.runPath(runId)}/control`, signal);
  }

  jobs(runId: string, signal?: AbortSignal) {
    return this.read<Collection<Job>>(`${this.runPath(runId)}/jobs`, signal);
  }

  metrics(runId: string, window: MetricWindow, signal?: AbortSignal) {
    return this.read<Collection<Metric>>(`${this.runPath(runId)}/metrics?window=${window}`, signal);
  }

  records(section: 'benchmarks' | 'factory' | 'capabilities' | 'profiles' | 'evolution' | 'artifacts', signal?: AbortSignal, runId?: string) {
    return this.read<Collection<RecordSummary>>(`${runId ? this.runPath(runId) : ''}/${section}`, signal);
  }

  preflight(runId: string, expectedRevision: number) {
    return this.write<RunControl>(`${this.runPath(runId)}/preflight`, { expected_revision: expectedRevision });
  }

  command(runId: string, command: ControlCommand) {
    return this.write<RunControl>(`${this.runPath(runId)}/commands`, command);
  }

  adjustScheduler(runId: string, expectedRevision: number, slots: number) {
    return this.write<RunControl>(`${this.runPath(runId)}/scheduler`, { expected_revision: expectedRevision, slots }, 'PATCH');
  }

  activity(runId: string, signal?: AbortSignal) {
    return this.read<{ items: ActivityEvent[]; next_cursor: number | null }>(`${this.runPath(runId)}/activity`, signal);
  }

  artifacts(runId: string, after: number, signal?: AbortSignal) {
    return this.read<{ items: Artifact[]; next_cursor: number | null }>(`${this.runPath(runId)}/artifacts?after=${after}`, signal);
  }

  async artifact(runId: string, identifier: number, preview = false, signal?: AbortSignal) {
    const response = await this.open(`${this.runPath(runId)}/artifacts/${identifier}${preview ? '?preview=true' : ''}`, { signal });
    return response.blob();
  }

  observer(runId: string, signal?: AbortSignal) {
    return this.read<ObserverSummary>(`${this.runPath(runId)}/observer`, signal);
  }

  async events(runId: string, after: number, signal: AbortSignal, accept: (event: AuditEvent) => void) {
    const response = await this.open(`${this.runPath(runId)}/events?after=${after}`, {
      signal,
      headers: { Accept: 'text/event-stream', ...(after > 0 ? { 'Last-Event-ID': String(after) } : {}) },
    });
    if (!response.headers.get('content-type')?.startsWith('text/event-stream') || !response.body) {
      throw new Error('The local API did not return an event stream.');
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder('utf-8', { fatal: true });
    let buffer = '';
    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let delimiter = /\r?\n\r?\n/.exec(buffer);
        while (delimiter) {
          if (delimiter.index > MAX_EVENT_BUFFER) throw new Error('Event record exceeds the limit.');
          const item = parseFrame(buffer.slice(0, delimiter.index), runId);
          buffer = buffer.slice(delimiter.index + delimiter[0].length);
          if (item) accept(item);
          delimiter = /\r?\n\r?\n/.exec(buffer);
        }
        if (buffer.length > MAX_EVENT_BUFFER) throw new Error('Event record exceeds the limit.');
      }
      if (buffer.trim() || decoder.decode().trim()) throw new Error('The event stream ended mid-record.');
    } finally {
      await reader.cancel().catch(() => undefined);
      reader.releaseLock();
    }
  }
}

export function commandId() {
  return typeof crypto.randomUUID === 'function' ? crypto.randomUUID() :
    Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, '0')).join('');
}
