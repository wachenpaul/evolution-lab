import raw from '../demo/loop-demo.json';
import type { AgentDetail, FileContent, LoopRun, LoopRunSummary, Transcript } from './types';

type Demo = {
  runs: LoopRunSummary[]; run: Record<string, LoopRun>; agents: Record<string, AgentDetail>;
  files: Record<string, FileContent>; sessions: Record<string, Transcript>;
};
const data = raw as unknown as Demo;

/** The demo replays one task session of agent "initial" as live, revealing one event every 1.5 s. */
const LIVE_AGENT = 'initial';
const LIVE_SESSION = 'normalize-tags-L1-s0-train';
const STEP_MS = 1500;
const started = Date.now();

function revealed() {
  const total = data.sessions[`${LIVE_AGENT}|${LIVE_SESSION}`].events.length;
  const cycle = total + 3;
  return Math.min(1 + Math.floor((Date.now() - started) / STEP_MS) % cycle, total);
}

function clone<T>(value: T): T { return JSON.parse(JSON.stringify(value)) as T; }

export async function demoGet<T>(path: string): Promise<T> {
  const [route, query = ''] = path.split('?');
  const parts = route.split('/').filter(Boolean).map(decodeURIComponent); // runs, run, agents, agent, ...
  const params = new URLSearchParams(query);
  const result = resolve(parts, params);
  if (result === undefined) throw new Error(`No demo data for ${path}`);
  return clone(result) as T;
}

function resolve(parts: string[], params: URLSearchParams): unknown {
  if (parts[0] !== 'runs') return undefined;
  if (parts.length === 1) {
    return { items: data.runs.map((run) => ({ ...run, live: true })) };
  }
  const runId = parts[1];
  const run = data.run[runId];
  if (!run) return undefined;
  if (parts.length === 2) {
    return { ...run, agents: run.agents.map((agent) => agent.id === LIVE_AGENT ? { ...agent, live: true } : agent) };
  }
  const agentId = parts[3];
  const agent = data.agents[agentId];
  if (!agent) return undefined;
  if (parts.length === 4) {
    return { ...agent, sessions: agent.sessions.map((s) => agentId === LIVE_AGENT && s.id === LIVE_SESSION ? { ...s, live: true } : s) };
  }
  if (parts[4] === 'file') return data.files[`${agentId}|${params.get('path')}`];
  if (parts[4] === 'sessions') {
    const key = `${agentId}|${parts[5]}`;
    const transcript = data.sessions[key];
    if (!transcript) return undefined;
    const offset = Number(params.get('offset') ?? 0) || 0;
    if (agentId === LIVE_AGENT && parts[5] === LIVE_SESSION) {
      const count = revealed();
      return { events: transcript.events.slice(Math.min(offset, count), count), next: count, ended: false, live: true };
    }
    return { ...transcript, events: transcript.events.slice(offset), next: transcript.events.length };
  }
  return undefined;
}
