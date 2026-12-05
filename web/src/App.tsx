import { Moon, RefreshCw, Sun } from 'lucide-react';
import { Fragment, useCallback, useEffect, useMemo, useState } from 'react';
import { AppSidebar, pageLabel } from '@/components/app-sidebar';
import { Breadcrumb, BreadcrumbItem, BreadcrumbLink, BreadcrumbList, BreadcrumbPage, BreadcrumbSeparator } from '@/components/ui/breadcrumb';
import { Button } from '@/components/ui/button';
import { SidebarInset, SidebarProvider, SidebarTrigger } from '@/components/ui/sidebar';
import { TooltipProvider } from '@/components/ui/tooltip';
import { LabApi, type Collection, type RunControl } from './api';
import { ControlView } from './Control';
import { LoopClient } from './loop/client';
import { usePolled } from './loop/hooks';
import { AgentPage } from './pages/agent-detail';
import { LivePage, TreePage } from './pages/agent-lists';
import { useResource } from './resources';
import { hrefs, parseRoute, type LegacyPage, type Route } from './route';
import { Overview, LiveView, RecordsView, RuntimeView, SettingsView, type Theme } from './Views';

function readRoute(): Route { return parseRoute(window.location.hash); }

function initialTheme(): Theme {
  try {
    const preference = localStorage.getItem('evolution-lab.theme');
    if (preference === 'light' || preference === 'dark') return preference;
  } catch { /* The system setting works when browser storage is disabled. */ }
  return 'system';
}

function useTheme() {
  const [theme, setTheme] = useState(initialTheme);
  const [darkSystem, setDarkSystem] = useState(() => matchMedia('(prefers-color-scheme: dark)').matches);
  useEffect(() => {
    const query = matchMedia('(prefers-color-scheme: dark)');
    function update(event: MediaQueryListEvent) { setDarkSystem(event.matches); }
    query.addEventListener('change', update);
    return () => query.removeEventListener('change', update);
  }, []);
  const effective = theme === 'system' ? darkSystem ? 'dark' : 'light' : theme;
  useEffect(() => {
    document.documentElement.dataset.theme = effective;
    document.documentElement.classList.toggle('dark', effective === 'dark');
    try { localStorage.setItem('evolution-lab.theme', theme); } catch { /* No persistent preference. */ }
  }, [effective, theme]);
  return { theme, effective, setTheme };
}

function useCurrentRun(api: LabApi, id: string | null, revision: number) {
  const [snapshot, setSnapshot] = useState<{ api: LabApi; id: string; data: RunControl | null; error: boolean } | null>(null);
  useEffect(() => {
    if (!id) return;
    const runId = id;
    let timer: ReturnType<typeof setTimeout>;
    const controller = new AbortController();
    async function read() {
      try {
        const data = await api.control(runId, controller.signal);
        if (!controller.signal.aborted) setSnapshot({ api, id: runId, data, error: false });
      } catch {
        if (!controller.signal.aborted) setSnapshot({ api, id: runId, data: null, error: true });
      }
      if (!controller.signal.aborted) timer = setTimeout(read, 5_000);
    }
    void read();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [api, id, revision]);
  return snapshot?.api === api && snapshot.id === id ? snapshot : null;
}

function Dashboard({ api, tokenConfigured, onToken }: { api: LabApi; tokenConfigured: boolean; onToken: (token: string) => void }) {
  const [route, setRoute] = useState(readRoute);
  const client = useMemo(() => new LoopClient(api), [api]);
  const [refresh, setRefresh] = useState(0);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [ack, setAck] = useState<RunControl | null>(null);
  const [extra, setExtra] = useState<{ first: Collection<RunControl>; items: RunControl[]; cursor: string | null } | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [paginationError, setPaginationError] = useState(false);
  const { theme, effective, setTheme } = useTheme();
  const healthRequest = useCallback((signal: AbortSignal) => api.health(signal), [api, refresh]);
  const runsRequest = useCallback((signal: AbortSignal) => api.runs(signal), [api, refresh]);
  const health = useResource(healthRequest);
  const runs = useResource(runsRequest);
  const recent = extra?.first === runs.data ? extra : null;
  const listed = [...(runs.data?.items ?? []), ...(recent?.items ?? [])];
  const listedCursor = runs.data?.next_cursor;
  const cursor = recent ? recent.cursor : typeof listedCursor === 'string' ? listedCursor : null;
  const runId = selectedId ?? listed.find((run) => ['RUNNING', 'PAUSING', 'DRAINING', 'STOPPING'].includes(run.state))?.id ?? listed[0]?.id ?? null;
  const control = useCurrentRun(api, runId, refresh);
  const fromList = listed.find((run) => run.id === runId) ?? null;
  const acknowledged = ack?.id === runId ? ack : null;
  const confirmed = control?.data && (!acknowledged || control.data.revision >= acknowledged.revision) ? control.data : acknowledged;
  const run = control?.error ? null : confirmed ?? fromList;
  const canAct = Boolean(run && tokenConfigured && health.data && confirmed && !control?.error);
  const status = health.data ? 'Connected' : health.pending ? 'Connecting' : 'Unavailable';
  const loopRuns = usePolled((signal) => client.runs(signal), 'runs', 5000);
  const loopRunList = loopRuns.data?.items ?? [];
  const routeRun = route.kind === 'tree' || route.kind === 'live' || route.kind === 'agent' ? route.run : null;
  const [lastLoopRun, setLastLoopRun] = useState<string | null>(null);
  useEffect(() => { if (routeRun) setLastLoopRun(routeRun); }, [routeRun]);
  const loopRunId = routeRun ?? lastLoopRun ?? loopRunList[0]?.id ?? null;
  const loopRun = usePolled(loopRunId ? (signal) => client.run(loopRunId, signal) : null, `run|${loopRunId}`, 3000);
  const loopSummary = loopRunList.find((item) => item.id === loopRunId);
  const page: LegacyPage | null = route.kind === 'legacy' ? route.page : null;
  const crumbs = breadcrumbs(route, loopRunId);
  const heading = crumbs[crumbs.length - 1].label;

  useEffect(() => {
    function update() { setRoute(readRoute()); }
    window.addEventListener('hashchange', update);
    return () => window.removeEventListener('hashchange', update);
  }, []);

  useEffect(() => {
    document.title = `${heading} · Evolution Lab`;
  }, [heading]);

  function navigate(next: LegacyPage) {
    if (page === next) return;
    window.location.hash = `/${next}`;
    window.scrollTo(0, 0);
  }

  function requestRefresh() {
    setPaginationError(false);
    setRefresh((prior) => prior + 1);
  }

  function acknowledge(updated: RunControl) {
    setAck(updated);
    requestRefresh();
  }

  async function loadMore() {
    const first = runs.data;
    if (!first || !cursor || loadingMore) return;
    setLoadingMore(true);
    setPaginationError(false);
    try {
      const batch = await api.runs(undefined, cursor);
      const known = new Set(listed.map((item) => item.id));
      setExtra({ first, items: [...(recent?.items ?? []), ...batch.items.filter((item) => !known.has(item.id))],
        cursor: typeof batch.next_cursor === 'string' ? batch.next_cursor : null });
    } catch { setPaginationError(true); }
    finally { setLoadingMore(false); }
  }

  const openSettings = () => navigate('settings');
  const openControl = () => navigate('control');
  const profile = { api, run, refresh, openSettings };
  const runOptions = runId && !listed.some(({ id }) => id === runId) ? [{ id: runId }, ...listed] : listed;

  const loopSection = route.kind !== 'legacy';
  return <TooltipProvider><SidebarProvider className="h-svh">
    <a className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:rounded-md focus:bg-background focus:px-3 focus:py-2" href="#workspace-main" onClick={(event) => {
      event.preventDefault();
      document.getElementById('workspace-main')?.focus();
    }}>Skip to workspace</a>
    <AppSidebar route={route} runs={loopRunList} runId={loopRunId} run={loopRun.data} status={status} />
    <SidebarInset className="min-w-0 overflow-hidden">
      <header className="flex h-14 shrink-0 items-center gap-2 border-b px-4">
        <SidebarTrigger className="-ml-1" />
        <Breadcrumb className="min-w-0 flex-1"><BreadcrumbList>
          {crumbs.map((crumb, index) => <Fragment key={index}>
            {index > 0 && <BreadcrumbSeparator />}
            <BreadcrumbItem>{index === crumbs.length - 1 || !crumb.href
              ? <BreadcrumbPage className={crumb.mono ? 'font-mono' : undefined}>{crumb.label}</BreadcrumbPage>
              : <BreadcrumbLink href={crumb.href} className={crumb.mono ? 'font-mono' : undefined}>{crumb.label}</BreadcrumbLink>}</BreadcrumbItem>
          </Fragment>)}
        </BreadcrumbList></Breadcrumb>
        <div className="flex items-center gap-2">
          {!loopSection && <label className="flex items-center gap-2 text-xs text-muted-foreground"><span className="hidden uppercase tracking-wider sm:inline">Run</span>
            <select aria-label="Selected run" value={runId ?? ''} disabled={!runOptions.length} onChange={(event) => setSelectedId(event.target.value)}
              className="h-8 w-40 max-w-full rounded-md border bg-background px-2 text-sm text-foreground">
              {!runOptions.length && <option value="">No runs available</option>}
              {runOptions.map(({ id }) => <option value={id} key={id}>{id}</option>)}
            </select></label>}
          {!loopSection && <Button variant="ghost" size="icon" title="Refresh data" aria-label="Refresh data" onClick={requestRefresh}><RefreshCw /></Button>}
          <Button variant="ghost" size="icon" title={`Switch to ${effective === 'dark' ? 'light' : 'dark'} theme`}
            aria-label={`Switch to ${effective === 'dark' ? 'light' : 'dark'} theme`} onClick={() => setTheme(effective === 'dark' ? 'light' : 'dark')}>
            {effective === 'dark' ? <Sun /> : <Moon />}
          </Button>
        </div>
      </header>
      <main id="workspace-main" tabIndex={-1} className="flex min-h-0 flex-1 flex-col overflow-y-auto outline-none">
        {route.kind === 'tree' && (loopRunId ? <TreePage run={loopRun.data} summary={loopSummary} />
          : <div className="p-6 text-sm text-muted-foreground">{loopRuns.loading ? 'Loading runs…' : 'No DGM loop runs are available yet.'}</div>)}
        {route.kind === 'live' && <LivePage client={client} run={loopRun.data} />}
        {route.kind === 'agent' && <AgentPage key={`${route.run}|${route.agent}`} client={client} run={route.run} agent={route.agent} tab={route.tab} session={route.session} />}
        {page && <div className="legacy"><div className="content">
          {page === 'overview' && <Overview {...profile} health={health.data} onSelectRun={setSelectedId} openControl={openControl}
            runs={{ data: runs.data ? listed : null, error: runs.error, pending: runs.pending }}
            hasMore={Boolean(cursor)} loadingMore={loadingMore} loadMore={loadMore} />}
          {page === 'overview' && paginationError && <p className="notice warning" role="alert">Could not load additional runs. Refresh the archive or try again.</p>}
          {page === 'control' && <ControlView {...profile} health={health.data} canAct={canAct} onAck={acknowledge} onRefresh={requestRefresh}
            openLive={() => navigate('live')} openEvolution={() => navigate('evolution')} />}
          {page === 'live' && <LiveView {...profile} openControl={openControl} />}
          {page === 'runtime' && <RuntimeView {...profile} health={health.data} />}
          {page === 'settings' && <SettingsView api={api} tokenConfigured={tokenConfigured} onToken={onToken} refresh={refresh} theme={theme} onTheme={setTheme} />}
          {(page === 'evolution' || page === 'benchmarks' || page === 'capabilities' || page === 'artifacts') && <RecordsView {...profile} name={page} />}
        </div></div>}
      </main>
    </SidebarInset>
  </SidebarProvider></TooltipProvider>;
}

type Crumb = { label: string; href?: string; mono?: boolean };
function breadcrumbs(route: Route, run: string | null): Crumb[] {
  if (route.kind === 'legacy') { const { group, label } = pageLabel(route.page); return [{ label: group }, { label }]; }
  const base: Crumb[] = [{ label: 'Agents', href: run ? hrefs.tree(run) : undefined }];
  if (route.kind === 'tree') return [...base, { label: 'Evolution tree' }];
  if (route.kind === 'live') return [...base, { label: route.run, href: hrefs.tree(route.run), mono: true }, { label: 'Live now' }];
  const tabs = { sessions: 'Sessions', 'self-improvement': 'Self-improvement', tools: 'Tools', environment: 'Environment', files: 'Files' } as const;
  return [...base, { label: route.run, href: hrefs.tree(route.run), mono: true },
    { label: route.agent, href: hrefs.agent(route.run, route.agent), mono: true }, { label: tabs[route.tab] }];
}

export default function App() {
  const [access, setAccess] = useState({ token: '', session: 0 });
  const api = useMemo(() => new LabApi(access.token), [access.token]);
  function onToken(token: string) { setAccess((current) => ({ token, session: current.session + 1 })); }
  return <Dashboard key={access.session} api={api} tokenConfigured={access.token !== ''} onToken={onToken} />;
}
