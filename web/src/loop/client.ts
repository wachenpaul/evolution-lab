import type { LabApi } from '../api';
import { demoGet } from './demo';
import type { AgentDetail, FileContent, LoopRun, LoopRunSummary, Transcript } from './types';

export const DEMO = import.meta.env.VITE_DEMO === '1';
const enc = encodeURIComponent;

/** Read-only client for the DGM loop endpoints; reuses the LabApi token/timeout logic (or the bundled demo data). */
export class LoopClient {
  constructor(private readonly api: LabApi) {}
  private get<T>(path: string, signal?: AbortSignal): Promise<T> {
    return DEMO ? demoGet<T>(path) : this.api.getJson<T>(`/loop${path}`, signal);
  }
  runs(signal?: AbortSignal) { return this.get<{ items: LoopRunSummary[] }>('/runs', signal); }
  run(run: string, signal?: AbortSignal) { return this.get<LoopRun>(`/runs/${enc(run)}`, signal); }
  agent(run: string, agent: string, signal?: AbortSignal) {
    return this.get<AgentDetail>(`/runs/${enc(run)}/agents/${enc(agent)}`, signal);
  }
  file(run: string, agent: string, path: string, signal?: AbortSignal) {
    return this.get<FileContent>(`/runs/${enc(run)}/agents/${enc(agent)}/file?path=${enc(path)}`, signal);
  }
  session(run: string, agent: string, session: string, offset: number, signal?: AbortSignal) {
    return this.get<Transcript>(`/runs/${enc(run)}/agents/${enc(agent)}/sessions/${enc(session)}?offset=${offset}`, signal);
  }
}
