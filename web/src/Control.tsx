import { AlertTriangle, ArrowUpRight, CheckCircle2, Hourglass, LoaderCircle, Pause, Play, ShieldCheck, Square } from 'lucide-react';
import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { ApiError, commandId, type CommandAction, type ControlCommand, type Health, type Job, type LabApi, type MetricWindow, type RunControl } from './api';
import { useResource } from './resources';
import { count, Empty, FieldList, formatTime, MetricSeries, MetricStrip, PageHeading, Panel, ResourceNotice, RunFacts, Status, title } from './ui';

type Intent = CommandAction | 'preflight';
const actions = [
  { intent: 'preflight', label: 'Run preflight', icon: ShieldCheck },
  { intent: 'start', label: 'Start', icon: Play }, { intent: 'pause', label: 'Pause', icon: Pause },
  { intent: 'drain', label: 'Drain', icon: Hourglass }, { intent: 'resume', label: 'Resume', icon: Play },
  { intent: 'stop', label: 'Stop', icon: Square },
] as const;

const commandDescriptions: Record<Intent, string> = {
  preflight: 'The supervisor checks the pinned configuration, runtime and resource limits.',
  start: 'Open admission for this approved run within its recorded limits.',
  pause: 'Close admission and request a checkpoint from active workers.',
  drain: 'Close admission and let active work finish within its reserved limits.',
  resume: 'Request a validated checkpoint and reopen admission within the remaining limits.',
  stop: 'Close admission and request cancellation of active work. The runtime confirms cleanup before marking the run stopped.',
};

function available(intent: Intent, run: RunControl, health: Health | null) {
  switch (intent) {
    case 'preflight': return health?.runtime_enabled && ['DRAFT', 'PREFLIGHT', 'READY'].includes(run.state);
    case 'start': return health?.runtime_enabled && run.state === 'READY' && run.clock_reliable;
    case 'resume': return health?.runtime_enabled && run.state === 'PAUSED' && run.clock_reliable;
    case 'pause':
    case 'drain': return run.state === 'RUNNING';
    case 'stop': return ['RUNNING', 'PAUSING', 'DRAINING', 'PAUSED', 'RECOVERY_REQUIRED'].includes(run.state);
  }
}

type Draft = { intent: Intent; runId: string; revision: number };

function ActionDialog({ draft, api, onCancel, onAck, onConflict }: {
  draft: Draft; api: LabApi; onCancel: () => void; onAck: (control: RunControl) => void; onConflict: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const inFlight = useRef(false);
  const [reason, setReason] = useState('');
  const [request, setRequest] = useState<ControlCommand | null>(null);
  const [pending, setPending] = useState(false);
  const [problem, setProblem] = useState<{ text: string; retry: boolean } | null>(null);
  const isPreflight = draft.intent === 'preflight';
  const label = actions.find(({ intent }) => intent === draft.intent)!.label;

  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (inFlight.current || (problem && !problem.retry)) return;
    const text = reason.trim();
    if (!isPreflight && !text) return;
    inFlight.current = true;
    setPending(true);
    setProblem(null);
    try {
      let updated: RunControl;
      if (draft.intent === 'preflight') {
        updated = await api.preflight(draft.runId, draft.revision);
      } else {
        const command = request ?? {
          command_id: commandId(), action: draft.intent, expected_revision: draft.revision,
          reason: text, ...(draft.intent === 'stop' ? { confirmed: true } : {}),
        };
        setRequest(command);
        updated = await api.command(draft.runId, command);
      }
      if (updated.id !== draft.runId || !Number.isSafeInteger(updated.revision) || updated.revision <= draft.revision) {
        throw new Error('Invalid acknowledgement.');
      }
      onAck(updated);
    } catch (error) {
      const status = error instanceof ApiError ? error.status : 0;
      if (status === 409) {
        onConflict();
        setProblem({ text: 'The revision changed. Close this dialog and review the current run state.', retry: false });
      } else if (status === 401 || status === 403) {
        setProblem({ text: 'The server did not authorize this action. Check operator access and the runtime approval in Settings.', retry: false });
      } else if (!status || status >= 500) {
        setProblem({ text: 'The acknowledgement could not be verified. You can retry the same request.', retry: true });
      } else {
        setProblem({ text: 'The server rejected this request. Close the dialog and check the current run state.', retry: false });
      }
    } finally {
      inFlight.current = false;
      setPending(false);
    }
  }

  return <dialog ref={dialog} className="dialog" aria-labelledby="confirmation-heading" onCancel={(event) => {
    event.preventDefault();
    if (!inFlight.current) onCancel();
  }}>
    <form onSubmit={submit}>
      <div className={`dialog-symbol ${draft.intent === 'stop' ? 'danger-symbol' : ''}`} aria-hidden="true">
        {draft.intent === 'stop' ? <Square size={20} /> : <ShieldCheck size={20} />}
      </div>
      <h2 id="confirmation-heading">{label}{isPreflight ? '' : ' run'}</h2>
      <p>{commandDescriptions[draft.intent]}</p>
      <div className="dialog-case"><code>{draft.runId}</code><span>Revision {count(draft.revision)}</span></div>
      {!isPreflight && <label className="input-label">Operator reason
        <textarea autoFocus value={request?.reason ?? reason} onChange={(event) => setReason(event.target.value)}
          disabled={pending || request !== null} required maxLength={240} placeholder="Record why this action is required" rows={3} />
      </label>}
      {problem && <p role="alert" className="form-error"><AlertTriangle size={16} />{problem.text}</p>}
      <div className="dialog-actions">
        <button type="button" className="subtle" disabled={pending} onClick={onCancel}>{problem && !problem.retry ? 'Close' : 'Cancel'}</button>
        <button type="submit" className={draft.intent === 'stop' ? 'danger' : 'primary'} autoFocus={isPreflight}
          disabled={pending || (!isPreflight && !reason.trim()) || Boolean(problem && !problem.retry)}>
          {pending && <LoaderCircle size={16} className="spinner" />}{pending ? 'Waiting for acknowledgement' : problem?.retry ? 'Retry request' : `Confirm ${draft.intent}`}
        </button>
      </div>
    </form>
  </dialog>;
}

function BudgetLine({ label, consumed, reserved, limit }: { label: string; consumed: number; reserved: number; limit: number }) {
  const consumedWidth = Math.min(100, 100 * consumed / limit);
  const reservedWidth = Math.min(100 - consumedWidth, 100 * reserved / limit);
  return <div className="budget-line">
    <div><strong>{label}</strong><span className="numbers">{count(consumed)} used · {count(reserved)} reserved</span></div>
    <div className="budget-track" aria-hidden="true"><i style={{ width: `${consumedWidth}%` }} /><i style={{ width: `${reservedWidth}%` }} /></div>
    <div className="budget-remaining"><span>{count(Math.max(0, limit - consumed - reserved))} remaining</span><span>{count(limit)} limit</span></div>
  </div>;
}

function SchedulerSlots({ run, api, onAck, onRefresh }: {
  run: RunControl; api: LabApi; onAck: (control: RunControl) => void; onRefresh: () => void;
}) {
  const [slots, setSlots] = useState(String(run.scheduler_slots ?? run.max_jobs));
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const requested = Number(slots);
  const valid = Number.isInteger(requested) && requested >= 1 && requested <= run.max_jobs;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (pending || !valid) return;
    setPending(true);
    setError('');
    try {
      const updated = await api.adjustScheduler(run.id, run.revision, requested);
      if (updated.id !== run.id || updated.revision <= run.revision || updated.scheduler_slots !== requested) {
        throw new Error('Invalid scheduler acknowledgement.');
      }
      onAck(updated);
    } catch (problem) {
      const conflict = problem instanceof ApiError && problem.status === 409;
      setError(conflict ? 'The scheduler request conflicted with the current run. Review the current limits.' :
        'The scheduler acknowledgement could not be verified.');
      onRefresh();
    } finally { setPending(false); }
  }

  return <form className="settings-form" onSubmit={submit}>
    <div className="row">
      <label className="input-label">Admission slots
        <input type="number" min="1" max={run.max_jobs} value={slots} onChange={(event) => setSlots(event.target.value)} />
      </label>
      <button className="subtle" disabled={pending || !valid || requested === (run.scheduler_slots ?? run.max_jobs)}>
        {pending ? 'Applying' : 'Apply slots'}
      </button>
    </div>
    {error && <p className="form-error" role="alert">{error}</p>}
  </form>;
}

export function JobTable({ jobs }: { jobs: Job[] }) {
  return <div className="table-scroll"><table><thead><tr><th>Job</th><th>Status</th><th>Tokens used</th><th>Reserved</th><th>Deadline</th></tr></thead><tbody>
    {jobs.map((job) => <tr key={job.id}><td><code>{job.id}</code></td><td><Status value={job.status} /></td>
      <td className="numbers">{count(job.tokens_used)}</td><td className="numbers">{count(job.tokens_reserved)}</td>
      <td>{job.deadline == null ? 'Unset' : formatTime(job.deadline)}</td></tr>)}
  </tbody></table></div>;
}

export function TelemetryPanel({ api, runId, refresh, openSettings, compact = false }: {
  api: LabApi; runId: string | null; refresh: number; openSettings: () => void; compact?: boolean;
}) {
  const [window, setWindow] = useState<MetricWindow>('run');
  const load = useCallback((signal: AbortSignal) => api.metrics(runId!, window, signal), [api, runId, window, refresh]);
  const measurements = useResource(runId ? load : null);
  return <Panel title={compact ? 'Run activity' : 'Inference and hardware telemetry'}
    subtitle={compact ? 'Measurements from the selected run' : 'Reported measurements and their sources'}
    actions={<div className="segments" aria-label="Telemetry time window">
      {(['5m', '15m', '1h', 'run'] as const).map((value) => <button key={value} aria-pressed={window === value}
        disabled={!runId} onClick={() => setWindow(value)}>{value === 'run' ? 'Run' : value}</button>)}
    </div>}>
    {measurements.data?.items.length ? <MetricSeries samples={measurements.data.items} compact={compact} /> :
      <ResourceNotice resource={measurements} empty={runId ? 'No telemetry recorded' : 'No run selected'}
        text={runId ? 'Measurements will appear when the connected run publishes them.' : 'Select a saved run to inspect its measurements.'} openSettings={openSettings} />}
  </Panel>;
}

export function ControlView({ run, health, api, refresh, canAct, onAck, onRefresh, openLive, openEvolution, openSettings }: {
  run: RunControl | null; health: Health | null; api: LabApi; refresh: number; canAct: boolean;
  onAck: (control: RunControl) => void; onRefresh: () => void; openLive: () => void; openEvolution: () => void; openSettings: () => void;
}) {
  const [draft, setDraft] = useState<Draft | null>(null);
  const [receipt, setReceipt] = useState<RunControl | null>(null);
  const runId = run?.id ?? null;
  const loadJobs = useCallback((signal: AbortSignal) => api.jobs(runId!, signal), [api, runId, refresh]);
  const jobs = useResource(runId ? loadJobs : null);
  function acknowledge(updated: RunControl) {
    setDraft(null);
    setReceipt(updated);
    onAck(updated);
  }

  return <>
    <PageHeading section="Operations" title="Experiment control" description="Manage admission, worker activity and resource limits."
      actions={run && <button className="subtle" onClick={openLive}>Open live session <ArrowUpRight size={16} /></button>} />
    {draft && <ActionDialog draft={draft} api={api} onCancel={() => setDraft(null)} onAck={acknowledge} onConflict={onRefresh} />}
    {receipt?.id === runId && <p className="notice success" role="status"><CheckCircle2 size={17} />
      Server acknowledgement received at revision {count(receipt.revision)}. <Status value={receipt.state} />
    </p>}
    <Panel title="Run control" subtitle={run ? `Revision ${count(run.revision)} · ${run.id}` : undefined}
      actions={run && <Status value={run.state} />}>
      {run ? <>
        {health?.runtime_enabled === false && <p className="notice inline"><ShieldCheck size={17} /> Runtime approval is unavailable. Preflight, start and resume are disabled.</p>}
        {(!run.clock_reliable || run.expired_active_jobs.length > 0) && <p className="notice inline warning" role="status"><AlertTriangle size={17} />
          {!run.clock_reliable ? 'The runtime clock is unreliable. Review the run before resuming.' : 'Worker deadlines require supervisor review.'}
        </p>}
        <div className="control-actions">
          {actions.map(({ intent, label, icon: Icon }) => <button key={intent}
            className={intent === 'stop' ? 'danger-outlined' : intent === 'start' ? 'primary' : 'subtle'}
            disabled={!canAct || !available(intent, run, health)}
            onClick={() => setDraft({ intent, runId: run.id, revision: run.revision })}>
            <Icon size={15} />{label}
          </button>)}
          <button className="text-button" onClick={openEvolution}>Run lineage <ArrowUpRight size={14} /></button>
        </div>
      </> : <Empty title="No run selected" text="Select a managed run to inspect its state and available actions." />}
    </Panel>
    {run && <>
      <MetricStrip entries={[
        { label: 'Active or unknown jobs', value: count(run.active_or_unknown_jobs), detail: `${count(run.max_jobs)} job limit` },
        { label: 'Admission', value: run.admission_open ? 'Open' : 'Closed', detail: 'Trusted scheduler' },
        { label: 'Tokens used', value: count(run.tokens_used), detail: `${count(run.tokens_reserved)} reserved` },
        { label: 'Steps used', value: count(run.steps_used), detail: `${count(run.steps_reserved)} reserved` },
      ]} />
      <div className="work-grid">
        <Panel title="Scheduler and budget" subtitle="Recorded run limits">
          <div className="budget">
            <BudgetLine label="Tokens" consumed={run.tokens_used} reserved={run.tokens_reserved} limit={run.token_limit} />
            <BudgetLine label="Steps" consumed={run.steps_used} reserved={run.steps_reserved} limit={run.step_limit} />
            <FieldList entries={[
              ['Wall time limit', `${count(run.wall_seconds)} s`], ['Parallel job limit', count(run.max_jobs)],
              ['Active scheduler slots', count(run.scheduler_slots ?? run.max_jobs)],
              ['Deadline', run.deadline == null ? 'Unset' : formatTime(run.deadline)],
            ]} />
          </div>
          {canAct && !['STOPPING', 'STOPPED', 'COMPLETED', 'FAILED', 'RECOVERY_REQUIRED'].includes(run.state) &&
            <SchedulerSlots key={run.id} run={run} api={api} onAck={acknowledge} onRefresh={onRefresh} />}
        </Panel>
        <Panel title="Run identity" subtitle="State from the trusted ledger"><RunFacts run={run} /></Panel>
      </div>
      <Panel title="Worker queue" subtitle="Active, settled and uncertain jobs">
        {jobs.data?.items.length ? <JobTable jobs={jobs.data.items} /> : <ResourceNotice resource={jobs} empty="No jobs recorded" openSettings={openSettings} />}
      </Panel>
    </>}
    <TelemetryPanel api={api} runId={runId} refresh={refresh} openSettings={openSettings} />
  </>;
}

export function eventLabel(kind: string) {
  return title(kind.replaceAll(/[./]/g, ' '));
}
