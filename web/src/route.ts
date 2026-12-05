export const LEGACY_PAGES = ['overview', 'control', 'live', 'artifacts', 'evolution', 'benchmarks', 'capabilities', 'runtime', 'settings'] as const;
export type LegacyPage = (typeof LEGACY_PAGES)[number];
export const AGENT_TABS = ['sessions', 'self-improvement', 'tools', 'environment', 'files'] as const;
export type AgentTab = (typeof AGENT_TABS)[number];

export type Route =
  | { kind: 'legacy'; page: LegacyPage }
  | { kind: 'tree'; run: string | null }
  | { kind: 'live'; run: string }
  | { kind: 'agent'; run: string; agent: string; tab: AgentTab; session: string | null };

export const DEMO = import.meta.env.VITE_DEMO === '1';
export const DEFAULT_HASH = DEMO ? '#/agents/run/n1/self-improvement' : '#/overview';

export function parseRoute(hash: string): Route {
  const parts = hash.replace(/^#\/?/, '').split('/').filter(Boolean).map(decodeURIComponent);
  if (!parts.length) return parseRoute(DEFAULT_HASH);
  if (parts[0] === 'agents') {
    const [, run, second, third, session] = parts;
    if (!run) return { kind: 'tree', run: null };
    if (!second) return { kind: 'tree', run };
    if (second === 'live') return { kind: 'live', run };
    const tab = (AGENT_TABS as readonly string[]).includes(third) ? third as AgentTab : 'sessions';
    return { kind: 'agent', run, agent: second, tab, session: session ?? null };
  }
  const page = (LEGACY_PAGES as readonly string[]).includes(parts[0]) ? parts[0] as LegacyPage : 'overview';
  return { kind: 'legacy', page };
}

const e = encodeURIComponent;
export const hrefs = {
  tree: (run: string) => `#/agents/${e(run)}`,
  live: (run: string) => `#/agents/${e(run)}/live`,
  agent: (run: string, agent: string, tab: AgentTab = 'sessions', session?: string | null) =>
    `#/agents/${e(run)}/${e(agent)}/${tab}${session ? `/${e(session)}` : ''}`,
  page: (page: LegacyPage) => `#/${page}`,
};
