import { Activity, ArrowRight, ArrowUpRight, CircleDot, LockKeyhole, Pause, Play, RotateCcw, Waypoints } from 'lucide-react';
import { useCallback, useState, type FormEvent } from 'react';
import { type AuditEvent, type Health, type LabApi, type RecordSummary, type RunControl } from './api';
import { eventLabel, JobTable, TelemetryPanel } from './Control';
import { ArtifactsPanel } from './Artifacts';
import { ResearchReview } from './ResearchReview';
import { useResource, useRunEvents, type Resource } from './resources';
import { count, Empty, FieldList, formatTime, MetricStrip, PageHeading, Panel, ResourceNotice, RunFacts, Status, title } from './ui';

export function Overview({ api, run, runs, refresh, health, onSelectRun, openControl, openSettings, loadMore, hasMore, loadingMore }: {
  api: LabApi; run: RunControl | null; runs: Resource<RunControl[]>; refresh: number; health: Health | null;
  onSelectRun: (id: string) => void; openControl: () => void; openSettings: () => void;
  loadMore: () => void; hasMore: boolean; loadingMore: boolean;
}) {
  return <>
    <PageHeading section="Workspace" title="Overview" description="Monitor run activity, worker state and resource use."
      actions={<button className="primary" onClick={openControl}>Experiment control <ArrowUpRight size={16} /></button>} />
    <MetricStrip entries={[
      { label: 'Runs listed', value: count(runs.data?.length), detail: runs.data ? 'Local run archive' : 'Archive data unavailable' },
      { label: 'Active or unknown jobs', value: count(run?.active_or_unknown_jobs), detail: run ? `${count(run.max_jobs)} job limit` : 'Select a run' },
      { label: 'Tokens used', value: count(run?.tokens_used), detail: run ? `${count(run.tokens_reserved)} reserved` : 'Select a run' },
      { label: 'Steps used', value: count(run?.steps_used), detail: run ? `${count(run.steps_reserved)} reserved` : 'Select a run' },
    ]} />
    <div className="work-grid overview-grid">
      <TelemetryPanel api={api} runId={run?.id ?? null} refresh={refresh} openSettings={openSettings} compact />
      <Panel title="Current run" subtitle={run ? 'Selected from the local archive' : 'Experiment status'}
        actions={run && <Status value={run.state} />}>
        {run ? <RunFacts run={run} /> : <div className="run-empty-panel">
          <Empty title="No run selected" text="Run identity and admission details appear here for the selected run." />
          <FieldList entries={[
            ['Local API', <Status value={health ? 'Connected' : 'Unavailable'} />],
            ['Runtime approval', health ? health.runtime_enabled ? <Status value="Available" /> : <Status value="Unavailable" /> : 'Unknown'],
          ]} />
        </div>}
      </Panel>
    </div>
    <Panel title="Run archive" subtitle="Saved runs from the local control ledger">
      {runs.data?.length ? <>
        <div className="table-scroll"><table><thead><tr><th>Run ID</th><th>State</th><th>Revision</th><th>Jobs</th><th>Tokens used</th><th><span className="sr-only">Open</span></th></tr></thead><tbody>
          {runs.data.map((item) => <tr key={item.id} className={run?.id === item.id ? 'selected-row' : undefined}>
            <td><button className="table-link" onClick={() => onSelectRun(item.id)}>{item.id}</button></td>
            <td><Status value={item.state} /></td><td className="numbers">{count(item.revision)}</td>
            <td className="numbers">{count(item.active_or_unknown_jobs)}</td><td className="numbers">{count(item.tokens_used)}</td>
            <td className="end"><button className="icon-button" aria-label={`Control for ${item.id}`} onClick={() => { onSelectRun(item.id); openControl(); }}><ArrowUpRight size={16} /></button></td>
          </tr>)}
        </tbody></table></div>
        {hasMore && <div className="panel-controls"><button className="subtle" onClick={loadMore} disabled={loadingMore}>{loadingMore ? 'Loading runs' : 'Load more runs'}</button></div>}
      </> : <ResourceNotice resource={runs} empty="No runs in the archive" text="Runs from the trusted supervisor will appear here." openSettings={openSettings} />}
    </Panel>
  </>;
}

function worker(event: AuditEvent) {
  const identifier = event.payload.worker_id ?? event.payload.job_id;
  return typeof identifier === 'string' ? identifier : '';
}

function ReplayWorkspace({ api, runId, refresh, openSettings }: { api: LabApi; runId: string; refresh: number; openSettings: () => void }) {
  const { timeline, status, paused, togglePause, replayFromStart } = useRunEvents(api, runId);
  const [filter, setFilter] = useState('');
  const [selected, setSelected] = useState<number | null>(null);
  const jobs = useResource(useCallback((signal: AbortSignal) => api.jobs(runId, signal), [api, runId, refresh]));
  const activity = useResource(useCallback((signal: AbortSignal) => api.activity(runId, signal), [api, runId, refresh]));
  const summary = useResource(useCallback((signal: AbortSignal) => api.observer(runId, signal), [api, runId, refresh]));
  const experience = useResource(useCallback((signal: AbortSignal) => api.experience(runId, signal), [api, runId, refresh]));
  const workers = [...new Set([...timeline.map(worker).filter(Boolean), ...(jobs.data?.items.map(({ id }) => id) ?? [])])].sort();
  const displayedFilter = workers.includes(filter) ? filter : '';
  const events = displayedFilter ? timeline.filter((item) => worker(item) === displayedFilter) : timeline;
  const inspected = events.find(({ seq }) => seq === selected) ?? events.at(-1);

  return <>
    <div className="work-grid replay-grid">
      <Panel title="Event timeline" subtitle="Recorded events in cursor order" actions={<Status value={status} />}>
        <div className="panel-controls live-controls">
          <label>Worker or job <select value={displayedFilter} onChange={(event) => setFilter(event.target.value)}>
            <option value="">All workers</option>{workers.map((id) => <option value={id} key={id}>{id}</option>)}
          </select></label>
          <div className="row">
            <button className="subtle" onClick={togglePause}>{paused ? <Play size={14} /> : <Pause size={14} />}{paused ? 'Follow events' : 'Pause replay'}</button>
            <button className="icon-button" aria-label="Replay from start" title="Replay from start" onClick={replayFromStart}><RotateCcw size={15} /></button>
          </div>
        </div>
        {events.length ? <ol className="timeline" aria-label="Run events">{[...events].reverse().map((item) => <li key={item.seq}>
          <button type="button" className="event-row" aria-pressed={inspected?.seq === item.seq} onClick={() => setSelected(item.seq)}>
            <span className="event-icon" aria-hidden="true"><CircleDot size={15} /></span>
            <span className="event-title"><strong>{eventLabel(item.kind)}</strong><small>{worker(item) || 'Run event'}</small></span>
            <span className="event-time">{formatTime(item.at)}<small>#{count(item.seq)}</small></span>
          </button>
        </li>)}</ol> : status === 'Access required' ?
          <Empty icon={<LockKeyhole size={21} />} title="Operator access required" text="Connect an operator token in Settings to resume replay."
            action={<button className="subtle" onClick={openSettings}>Open Settings <ArrowRight size={15} /></button>} /> :
          <Empty title={status === 'Connecting' ? 'Connecting to the stream' : status === 'Reconnecting' ? 'Reconnecting to the stream' : 'No events recorded'}
            text={displayedFilter ? 'This worker has no matching events in the loaded replay.' : 'The local API returns events as they are recorded.'} />}
        {timeline.length > 0 && <div className="caption">{count(events.length)} recent {events.length === 1 ? 'event' : 'events'} shown</div>}
      </Panel>
      <Panel title="Event inspector" subtitle="Source and recorded payload">
        {inspected ? <>
          <FieldList entries={[
            ['Event cursor', <code>{inspected.seq}</code>], ['Event type', <code>{inspected.kind}</code>],
            ['Source', worker(inspected) || 'Trusted run ledger'], ['Recorded', formatTime(inspected.at)],
          ]} />
          <pre className="event-payload" tabIndex={0} aria-label="Recorded event payload">{JSON.stringify(inspected.payload, null, 2)}</pre>
        </> : <Empty icon={<Activity size={20} />} title="Select an event" text="Inspect the source and recorded payload here." />}
      </Panel>
    </div>
    <Panel title="Workers and jobs" subtitle="Recorded from the scheduler">
      {jobs.data?.items.length ? <JobTable jobs={jobs.data.items} /> : <ResourceNotice resource={jobs} empty="No jobs recorded" openSettings={openSettings} />}
    </Panel>
    <Panel title="Archived activity" subtitle="Trusted activity metadata">
      {activity.data?.items.length ? <div className="table-scroll"><table>
        <thead><tr><th>Activity</th><th>Job</th><th>Turn</th><th>Recorded</th></tr></thead>
        <tbody>{activity.data.items.map((item) => <tr key={item.cursor}>
          <td>{eventLabel(item.kind.replaceAll('_', ' '))}</td><td><code>{item.job_id ?? '—'}</code></td>
          <td><code>{item.turn_id ?? '—'}</code></td><td>{formatTime(item.occurred_at)}</td>
        </tr>)}</tbody>
      </table></div> : <ResourceNotice resource={activity} empty="No archived activity" openSettings={openSettings} />}
    </Panel>
    <Panel title="Observer summary" subtitle="Approved training activity"
      actions={summary.data?.source_sha256 && <Status value={summary.data.status} />}>
      {summary.data?.source_sha256 ? <>
        <FieldList entries={(summary.data.event_counts ?? []).map(([kind, total]) => [eventLabel(kind.replaceAll('_', ' ')), count(total)])} />
        <details className="metric-details"><summary>Source events</summary>
          <ul>{summary.data.sources?.map((item) => <li key={item.cursor}><code>#{item.cursor} {item.job_id}</code> {eventLabel(item.kind.replaceAll('_', ' '))}</li>)}</ul>
        </details>
      </> : <ResourceNotice resource={summary} empty="No approved training activity" openSettings={openSettings} />}
    </Panel>
    <Panel title="Training opportunities" subtitle="Patterns in approved training tool activity">
      {experience.data?.items.length ? <div className="table-scroll"><table>
        <thead><tr><th>Pattern</th><th>Occurrences</th><th>Observed time</th><th>Validation and risk</th><th>Evidence</th></tr></thead>
        <tbody>{experience.data.items.map((item) => <tr key={JSON.stringify([item.kind, item.tools, item.error, item.sources])}>
          <td>{title(item.kind.replaceAll('_', ' '))}</td><td>{count(item.occurrences)}</td>
          <td>{count(item.observed_seconds)} s</td><td>{item.validation}<br />{item.regression_risk}</td>
          <td><details><summary>Evidence citations</summary><ul>
            {item.sources.map((source) => <li key={`${source.trace_sha256}:${source.events.join(',')}`}>
              <code className="digest">{source.trace_sha256}</code> · {source.events.map((event) => `#${event}`).join(', ')}
            </li>)}
          </ul></details></td>
        </tr>)}</tbody>
      </table></div> : <ResourceNotice resource={experience} empty="No training opportunities recorded" openSettings={openSettings} />}
    </Panel>
  </>;
}

export function LiveView({ api, run, refresh, openControl, openSettings }: {
  api: LabApi; run: RunControl | null; refresh: number; openControl: () => void; openSettings: () => void;
}) {
  return <>
    <PageHeading section="Workspace" title="Live session" description="Follow run events, filter by worker and inspect the recorded payload."
      actions={<button className="subtle" onClick={openControl}>Experiment control <ArrowUpRight size={16} /></button>} />
    {run ? <ReplayWorkspace key={run.id} api={api} runId={run.id} refresh={refresh} openSettings={openSettings} /> :
      <Panel title="Run replay"><Empty icon={<Activity size={21} />} title="No run selected" text="Choose a saved run to follow or replay its events." /></Panel>}
  </>;
}

const collections = {
  evolution: { title: 'Evolution', section: 'Research', description: 'Inspect lineage and reviewed candidate changes for the selected run.', panel: 'Run lineage', empty: 'No lineage recorded', scope: 'run' },
  benchmarks: { title: 'Benchmarks', section: 'Research', description: 'Inspect registered benchmark families and independent evaluation records.', panel: 'Benchmark registry', empty: 'No benchmarks registered', scope: 'global' },
  factory: { title: 'Factory', section: 'Research', description: 'Inspect the review status of proposed benchmark families.', panel: 'Benchmark factory', empty: 'No proposed benchmarks', scope: 'global' },
  capabilities: { title: 'Capabilities', section: 'Research', description: 'Inspect reviewed capabilities and versioned provenance.', panel: 'Capability library', empty: 'No capabilities registered', scope: 'global' },
  artifacts: { title: 'Artifacts', section: 'Workspace', description: 'Inspect the trusted artifact index for the selected run.', panel: 'Run artifacts', empty: 'No artifacts recorded', scope: 'run' },
  profiles: { title: 'Profiles', section: 'System', description: 'Inspect approved model and engine profiles.', panel: 'Profile registry', empty: 'No profiles registered', scope: 'global' },
} as const;

export type RecordViewName = Exclude<keyof typeof collections, 'profiles' | 'factory'>;

function RecordTable({ records, review }: { records: RecordSummary[]; review?: (id: string) => void }) {
  return <div className="table-scroll"><table><thead><tr><th>Record</th><th>Kind</th><th>Status</th><th>Detail</th>
    {review && <th><span className="sr-only">Review</span></th>}</tr></thead><tbody>
    {records.map((item) => <tr key={item.id}><td><strong>{item.label}</strong><br /><code className="muted">{item.id}</code></td>
      <td>{item.kind}</td><td><Status value={item.status} /></td><td className="wrapping-cell">{item.detail || '—'}</td>
      {review && <td><button className="subtle" aria-label={`Review ${item.label}`} onClick={() => review(item.id)}>Review</button></td>}</tr>)}
  </tbody></table></div>;
}

function RecordPanel({ api, name, runId, refresh, openSettings }: {
  api: LabApi; name: keyof typeof collections; runId?: string; refresh: number; openSettings: () => void;
}) {
  const config = collections[name];
  const [selected, setSelected] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);
  const load = useCallback((signal: AbortSignal) => api.records(name, signal, runId), [api, name, runId, refresh, revision]);
  const available = config.scope === 'global' || Boolean(runId);
  const records = useResource(available ? load : null);
  return <><Panel title={config.panel}>
    {records.data?.items.length ? <>
      <RecordTable records={records.data.items} review={name === 'factory' || name === 'evolution' ? setSelected : undefined} />
      {records.data.next_cursor && <p className="caption">Showing the first page of available records.</p>}
    </> : <ResourceNotice resource={records} empty={available ? config.empty : 'No run selected'}
      text={available ? 'Published records will appear here.' : 'Choose a saved run to inspect its records.'} openSettings={openSettings} />}
  </Panel>
    {selected && (name === 'factory' || name === 'evolution') && <ResearchReview key={selected} api={api} id={selected}
      kind={name === 'factory' ? 'factory' : 'mutation'} runId={runId} openSettings={openSettings}
      onChange={() => setRevision((value) => value + 1)} />}
  </>;
}

function CurriculumPanel({ api, runId, refresh, openSettings }: {
  api: LabApi; runId: string; refresh: number; openSettings: () => void;
}) {
  const load = useCallback((signal: AbortSignal) => api.curriculum(runId, signal), [api, runId, refresh]);
  const curriculum = useResource(load);
  const data = curriculum.data?.report;
  return <Panel title="Curriculum" subtitle="Reference-run evidence for the selected run">
    {data ? <>
      <FieldList entries={[
        ['Eligible training cases', count(data.eligible_cases)], ['Minimum fresh cases per level', count(data.minimum_fresh_cases)],
        ['Suite', <code className="digest">{data.suite_sha256}</code>], ['Anchor', <code className="digest">{data.anchor_sha256}</code>],
        ['Archived report', <code className="digest">{curriculum.data?.source_sha256}</code>],
      ]} />
      <div className="table-scroll"><table><thead><tr><th>Family</th><th>Level</th><th>Fresh passes</th>
        <th>Anchor passes</th><th>Invalid</th><th>Frontier recommendation</th></tr></thead><tbody>
        {data.frontiers.map(({ capability, difficulty, assessment }) => <tr key={`${capability}:${difficulty}`}>
          <td>{title(capability)}</td><td>L{difficulty}</td><td>{assessment.passes} of {assessment.cases}</td>
          <td>{assessment.anchor_passes} of {assessment.anchor_cases}</td><td>{assessment.invalid_cases}</td>
          <td>{title(assessment.action)}{assessment.next_difficulty !== difficulty && ` · L${assessment.next_difficulty}`}</td>
        </tr>)}
      </tbody></table></div>
    </> : <ResourceNotice resource={curriculum} empty="No curriculum report recorded" openSettings={openSettings} />}
  </Panel>;
}

export function RecordsView({ api, name, run, refresh, openSettings }: {
  api: LabApi; name: RecordViewName; run: RunControl | null; refresh: number; openSettings: () => void;
}) {
  const config = collections[name];
  return <>
    <PageHeading section={config.section} title={config.title} description={config.description} />
    {name === 'artifacts' ? <ArtifactsPanel key={run?.id} api={api} runId={run?.id} refresh={refresh} openSettings={openSettings} /> :
      <RecordPanel key={`${name}:${run?.id ?? ''}`} api={api} name={name} runId={config.scope === 'run' ? run?.id : undefined}
        refresh={refresh} openSettings={openSettings} />}
    {name === 'benchmarks' && <RecordPanel api={api} name="factory" refresh={refresh} openSettings={openSettings} />}
    {name === 'benchmarks' && run && <CurriculumPanel key={run.id} api={api} runId={run.id} refresh={refresh} openSettings={openSettings} />}
    {name === 'evolution' && run && <Panel title="Selected run" actions={<Waypoints size={17} className="muted" />}><RunFacts run={run} /></Panel>}
  </>;
}

export function RuntimeView({ api, run, health, refresh, openSettings }: {
  api: LabApi; run: RunControl | null; health: Health | null; refresh: number; openSettings: () => void;
}) {
  return <>
    <PageHeading section="System" title="Runtime" description="Inspect inference metrics, engine profiles and readiness." />
    <div className="work-grid">
      <TelemetryPanel api={api} runId={run?.id ?? null} refresh={refresh} openSettings={openSettings} />
      <Panel title="Runtime health" subtitle="Reported readiness">
        <FieldList entries={[
          ['API', <Status value={health ? 'Connected' : 'Unavailable'} />],
          ['Control runtime', <Status value={health?.runtime_enabled ? 'Available' : 'Unavailable'} />],
          ['Service schema', health ? count(health.schema_version) : 'Unknown'],
        ]} />
      </Panel>
    </div>
    <RecordPanel api={api} name="profiles" refresh={refresh} openSettings={openSettings} />
  </>;
}

export type Theme = 'system' | 'light' | 'dark';

export function SettingsView({ api, tokenConfigured, onToken, refresh, theme, onTheme }: {
  api: LabApi; tokenConfigured: boolean; onToken: (token: string) => void; refresh: number;
  theme: Theme; onTheme: (theme: Theme) => void;
}) {
  const [token, setToken] = useState('');
  function submit(event: FormEvent) {
    event.preventDefault();
    if (!token.trim()) return;
    onToken(token.trim());
    setToken('');
  }
  return <>
    <PageHeading section="System" title="Settings" description="Configure workspace appearance and connect operator access." />
    <div className="work-grid settings-grid">
      <Panel title="Operator access" subtitle="Connect to protected API routes" actions={<Status value={tokenConfigured ? 'Token supplied' : 'No token supplied'} />}>
        <form className="settings-form" onSubmit={submit}>
          <label className="input-label">Operator token<input type="password" autoComplete="off" spellCheck={false} value={token}
            onChange={(event) => setToken(event.target.value)} required /></label>
          <p>Access is held in memory for this tab and sent to the same-origin API.</p>
          <div className="row"><button type="submit" className="primary" disabled={!token.trim()}>Connect token</button>
            {tokenConfigured && <button type="button" className="subtle" onClick={() => { setToken(''); onToken(''); }}>Disconnect</button>}</div>
        </form>
      </Panel>
      <Panel title="Appearance" subtitle="Workspace theme">
        <div className="settings-form"><label className="input-label">Color scheme<select value={theme}
          onChange={(event) => onTheme(event.target.value as Theme)}><option value="system">System</option><option value="light">Light</option><option value="dark">Dark</option></select></label></div>
      </Panel>
    </div>
    <RecordPanel api={api} name="profiles" refresh={refresh} openSettings={() => document.querySelector<HTMLInputElement>('input[type=password]')?.focus()} />
  </>;
}
