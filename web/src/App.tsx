import { Activity, Archive, Beaker, BookOpen, Boxes, ChevronRight, CircleHelp, LayoutGrid, Moon, Radio, RefreshCw, Settings2, SlidersHorizontal, Sun, Waypoints } from 'lucide-react';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { LabApi, type Collection, type RunControl } from './api';
import { ControlView } from './Control';
import { useResource } from './resources';
import { Overview, LiveView, RecordsView, RuntimeView, SettingsView, type Theme } from './Views';
import { Status } from './ui';

const groups = [
  { label: 'Workspace', pages: [
    { id: 'overview', label: 'Overview', icon: LayoutGrid },
    { id: 'live', label: 'Live session', icon: Radio },
    { id: 'artifacts', label: 'Artifacts', icon: Archive },
  ] },
  { label: 'Research', pages: [
    { id: 'evolution', label: 'Evolution', icon: Waypoints },
    { id: 'benchmarks', label: 'Benchmarks', icon: BookOpen },
    { id: 'capabilities', label: 'Capabilities', icon: Boxes },
  ] },
  { label: 'System', pages: [
    { id: 'control', label: 'Experiment control', icon: SlidersHorizontal },
    { id: 'runtime', label: 'Runtime', icon: Activity },
    { id: 'settings', label: 'Settings', icon: Settings2 },
  ] },
] as const;
type Page = (typeof groups)[number]['pages'][number]['id'];

function readPage(): Page {
  const hash = window.location.hash.replace(/^#\/?/, '');
  for (const group of groups) {
    for (const page of group.pages) if (page.id === hash) return page.id;
  }
  return 'overview';
}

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
  const [page, setPage] = useState(readPage);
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
  const group = groups.find((candidate) => candidate.pages.some(({ id }) => id === page))!;
  const pageLabel = group.pages.find(({ id }) => id === page)!.label;

  useEffect(() => {
    function update() { setPage(readPage()); }
    window.addEventListener('hashchange', update);
    return () => window.removeEventListener('hashchange', update);
  }, []);

  useEffect(() => {
    document.title = `${pageLabel} · Evolution Lab`;
  }, [pageLabel]);

  function navigate(next: Page) {
    if (next === page) return;
    setPage(next);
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

  return <div className="workbench">
    <a className="skip-link" href="#workspace-main" onClick={(event) => {
      event.preventDefault();
      document.getElementById('workspace-main')?.focus();
    }}>Skip to workspace</a>
    <aside className="sidebar">
      <a className="brand" href="#/overview" aria-label="Evolution Lab overview" onClick={(event) => { event.preventDefault(); navigate('overview'); }}>
        <span className="brand-symbol" aria-hidden="true"><Beaker size={23} strokeWidth={1.7} /></span>
        <span className="brand-text"><strong>Evolution Lab</strong><small>Research workspace</small></span>
      </a>
      <nav aria-label="Workspace navigation">
        {groups.map((item) => <div className="nav-group" key={item.label}>
          <div className="eyebrow nav-heading">{item.label}</div>
          {item.pages.map(({ id, label, icon: Icon }) => <a key={id} href={`#/${id}`} aria-label={label} title={label}
            aria-current={page === id ? 'page' : undefined} onClick={(event) => { event.preventDefault(); navigate(id); }}>
            <Icon size={17} strokeWidth={1.75} /><span>{label}</span>
          </a>)}
        </div>)}
      </nav>
      <div className="sidebar-foot">
        <span className="connection-icon" aria-hidden="true"><CircleHelp size={17} /></span>
        <div><strong>Local API</strong><Status value={status} /></div>
      </div>
    </aside>
    <div className="workspace">
      <header className="topbar">
        <div className="breadcrumbs"><span>{group.label}</span><ChevronRight size={14} aria-hidden="true" /><strong>{pageLabel}</strong></div>
        <div className="row topbar-actions">
          <label className="run-picker"><span className="eyebrow">Run</span><select aria-label="Selected run" value={runId ?? ''}
            disabled={!runOptions.length} onChange={(event) => setSelectedId(event.target.value)}>
            {!runOptions.length && <option value="">No runs available</option>}
            {runOptions.map(({ id }) => <option value={id} key={id}>{id}</option>)}
          </select></label>
          <button type="button" className="icon-button topbar-button" title="Refresh data" aria-label="Refresh data" onClick={requestRefresh}><RefreshCw size={17} /></button>
          <button type="button" className="icon-button topbar-button" title={`Switch to ${effective === 'dark' ? 'light' : 'dark'} theme`}
            aria-label={`Switch to ${effective === 'dark' ? 'light' : 'dark'} theme`} onClick={() => setTheme(effective === 'dark' ? 'light' : 'dark')}>
            {effective === 'dark' ? <Sun size={18} /> : <Moon size={18} />}
          </button>
        </div>
      </header>
      <main id="workspace-main" className="content" tabIndex={-1}>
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
      </main>
    </div>
  </div>;
}

export default function App() {
  const [access, setAccess] = useState({ token: '', session: 0 });
  const api = useMemo(() => new LabApi(access.token), [access.token]);
  function onToken(token: string) { setAccess((current) => ({ token, session: current.session + 1 })); }
  return <Dashboard key={access.session} api={api} tokenConfigured={access.token !== ''} onToken={onToken} />;
}
