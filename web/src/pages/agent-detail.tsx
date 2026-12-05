import { Brain, ChevronRight, CircleCheck, CircleX, EyeOff, File as FileIcon, FileCode2, Folder, Lightbulb, ShieldAlert, ShieldCheck } from 'lucide-react';
import { useMemo, useState, type ReactNode } from 'react';
import { percent, PulseDot, RiskBadge, StatusBadge } from '@/components/loop-bits';
import { Trace } from '@/components/trace/Trace';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { Skeleton } from '@/components/ui/skeleton';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { cn } from '@/lib/utils';
import type { LoopClient } from '@/loop/client';
import { usePolled } from '@/loop/hooks';
import type { AgentDetail, Diagnosis, EnvironmentInfo, FileInfo, RiskReport, SessionSummary, ToolInfo } from '@/loop/types';
import { AGENT_TABS, hrefs, type AgentTab } from '@/route';
import { EmptyState } from './agent-lists';

const TAB_LABELS: Record<AgentTab, string> = {
  sessions: 'Sessions', 'self-improvement': 'Self-improvement', tools: 'Tools', environment: 'Environment', files: 'Files',
};

function OriginBadge({ origin }: { origin: string }) {
  if (origin === 'custom') return <Badge className="bg-amber-500 text-amber-950 hover:bg-amber-500">custom</Badge>;
  if (origin === 'modified') return <Badge variant="secondary">modified</Badge>;
  return <Badge variant="outline" className="text-muted-foreground">{origin}</Badge>;
}

function Fold({ label, icon, children }: { label: ReactNode; icon?: ReactNode; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return <div>
    <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="flex items-center gap-2 text-sm text-muted-foreground hover:text-foreground">
      <ChevronRight className={cn('size-3.5 transition-transform', open && 'rotate-90')} />{icon}{label}
    </button>
    {open && <div className="mt-2 border-l-2 pl-4 text-sm leading-6 whitespace-pre-wrap text-muted-foreground">{children}</div>}
  </div>;
}

/* ---------- Sessions ---------- */

const SPLIT_TITLE: Record<string, string> = { train: 'Training', validation: 'Validation' };
const SPLIT_HINT: Record<string, string> = {
  train: 'Training task: counts for the score; the self-improvement diagnosis may study it',
  validation: 'Validation task: counts for the score only; never shown to self-improvement',
};

function Rounds({ session }: { session: SessionSummary }) {
  return session.limit != null ? <span className="tabular-nums">{session.rounds ?? 0}/{session.limit} rounds</span> : null;
}

type TaskGroup = { key: string; title: string; level?: string; variant?: number; items: SessionSummary[] };

/** One group per task (family, level, variant) holding its training and validation sessions. */
function groupTasks(sessions: SessionSummary[]): TaskGroup[] {
  const groups = new Map<string, TaskGroup>();
  for (const session of sessions) {
    const suffix = `-${session.split}`;
    const key = session.split && session.id.endsWith(suffix) ? session.id.slice(0, -suffix.length) : session.id;
    const group = groups.get(key) ?? { key, title: session.title, level: session.level, variant: session.variant, items: [] };
    group.items.push(session);
    groups.set(key, group);
  }
  const order = (item: SessionSummary) => (item.split === 'train' ? 0 : item.split === 'validation' ? 1 : 2);
  return [...groups.values()].map((group) => ({ ...group, items: group.items.sort((a, b) => order(a) - order(b)) }));
}

function SplitStatus({ session }: { session: SessionSummary }) {
  const label = session.split === 'train' ? 'train' : session.split === 'validation' ? 'val' : session.split ?? '';
  const state = session.passed == null ? 'not scored yet' : session.passed ? 'passed' : 'failed';
  return <span className="inline-flex items-center gap-1" title={`${SPLIT_TITLE[session.split ?? ''] ?? label}: ${state}`}>
    {session.live ? <PulseDot /> : session.passed == null ? <span className="size-3.5 rounded-full border border-dashed" />
      : session.passed ? <CircleCheck className="size-3.5 text-emerald-600 dark:text-emerald-400" /> : <CircleX className="size-3.5 text-red-600 dark:text-red-400" />}
    {label}
  </span>;
}

function Cases({ session }: { session: SessionSummary }) {
  if (session.cases_total == null) return null;
  return <span className="tabular-nums" title="Hidden cases passed">{session.cases_passed ?? 0}/{session.cases_total} cases</span>;
}

/** Catalog tasks: one entry per task, grouped by domain; each task is training or validation. */
function CatalogSessions({ run, agent, sessions, selected }: { run: string; agent: string; sessions: SessionSummary[]; selected: string | null }) {
  const domains = new Map<string, SessionSummary[]>();
  for (const session of sessions) {
    if (session.kind === 'self_improvement') continue;
    const key = session.domain_title ?? 'Other';
    domains.set(key, [...(domains.get(key) ?? []), session]);
  }
  return <>{[...domains.entries()].map(([domain, items]) => <div key={domain} className="mt-2 flex flex-col gap-1">
    <p className="px-3 text-xs font-medium text-muted-foreground">{domain}</p>
    {items.map((session) => <a key={session.id} href={hrefs.agent(run, agent, 'sessions', session.id)} title={session.summary ?? session.id}
      aria-current={selected === session.id ? 'page' : undefined}
      className={cn('flex flex-col gap-1 rounded-lg px-3 py-2 text-sm transition-colors hover:bg-muted/60', selected === session.id && 'bg-muted')}>
      <span className="flex items-center gap-2">
        {session.live ? <PulseDot /> : <PassIcon passed={session.passed} />}
        <span className="min-w-0 flex-1 truncate font-medium">{session.title}</span>
      </span>
      <span className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
        {session.split && <Badge variant="outline" title={SPLIT_HINT[session.split]}>{SPLIT_TITLE[session.split] ?? session.split}</Badge>}
        <Cases session={session} /><Rounds session={session} />
      </span>
    </a>)}
  </div>)}</>;
}

function SessionList({ run, agent, sessions, selected }: { run: string; agent: string; sessions: SessionSummary[]; selected: string | null }) {
  const improve = sessions.filter((item) => item.kind === 'self_improvement');
  const groups = groupTasks(sessions.filter((item) => item.kind !== 'self_improvement'));
  return <nav aria-label="Sessions" className="flex max-h-48 shrink-0 flex-col gap-1 overflow-y-auto border-b p-2 md:max-h-none md:w-72 md:border-r md:border-b-0">
    {improve.map((session) => <a key={session.id} href={hrefs.agent(run, agent, 'sessions', session.id)} aria-current={selected === session.id ? 'page' : undefined}
      className={cn('flex flex-col gap-1 rounded-lg px-3 py-2 text-sm transition-colors hover:bg-muted/60', selected === session.id && 'bg-muted')}>
      <span className="flex items-center gap-2">
        {session.live && <PulseDot />}
        <span className="min-w-0 flex-1 truncate font-medium">{session.title}</span>
      </span>
      <span className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground"><Badge variant="secondary"><Lightbulb />self-improvement</Badge><Rounds session={session} /></span>
    </a>)}
    {sessions.some((item) => item.domain) ? <CatalogSessions run={run} agent={agent} sessions={sessions} selected={selected} /> : groups.map((group) => {
      const current = group.items.some((item) => item.id === selected);
      const target = group.items.find((item) => item.live) ?? group.items[0];
      return <a key={group.key} href={hrefs.agent(run, agent, 'sessions', target.id)} title={group.key} aria-current={current ? 'page' : undefined}
        className={cn('flex flex-col gap-1 rounded-lg px-3 py-2 text-sm transition-colors hover:bg-muted/60', current && 'bg-muted')}>
        <span className="flex items-center gap-2">
          <span className="min-w-0 flex-1 truncate font-medium">{group.title}</span>
          {group.level && <Badge variant="outline" title="Difficulty level">{group.level}</Badge>}
          {group.variant != null && group.variant > 1 && <Badge variant="outline">v{group.variant}</Badge>}
        </span>
        <span className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
          {group.items.map((item) => <SplitStatus key={item.id} session={item} />)}
        </span>
      </a>;
    })}
  </nav>;
}

/** Switch between the training and validation sessions of one task. */
function SplitSwitch({ run, agent, group, selected }: { run: string; agent: string; group: TaskGroup; selected: string }) {
  return <div className="flex flex-wrap items-center gap-3 border-b px-4 py-2">
    <nav aria-label="Training or validation" className="inline-flex rounded-lg bg-muted p-0.5">
      {group.items.map((item) => <a key={item.id} href={hrefs.agent(run, agent, 'sessions', item.id)} aria-current={item.id === selected ? 'page' : undefined}
        title={item.split ? SPLIT_HINT[item.split] : undefined}
        className={cn('inline-flex items-center gap-1.5 rounded-md px-3 py-1 text-sm text-muted-foreground transition-colors hover:text-foreground',
          item.id === selected && 'bg-background text-foreground shadow-sm')}>
        {item.live ? <PulseDot /> : <PassIcon passed={item.passed} />}
        {item.split ? SPLIT_TITLE[item.split] ?? item.split : item.title}
      </a>)}
    </nav>
    <span className="text-xs text-muted-foreground">Same task and instructions; scored on different hidden inputs.</span>
  </div>;
}

function PassIcon({ passed }: { passed?: boolean | null }) {
  if (passed == null) return null;
  return passed ? <CircleCheck className="size-3.5 text-emerald-600 dark:text-emerald-400" /> : <CircleX className="size-3.5 text-red-600 dark:text-red-400" />;
}

function SessionsTab({ client, detail, session }: { client: LoopClient; detail: AgentDetail; session: string | null }) {
  const ordered = useMemo(() => [...detail.sessions].sort((a, b) => Number(b.kind === 'self_improvement') - Number(a.kind === 'self_improvement')), [detail.sessions]);
  const groups = useMemo(() => groupTasks(ordered.filter((item) => item.kind !== 'self_improvement')), [ordered]);
  const current = ordered.find((item) => item.id === session) ?? ordered.find((item) => item.live) ?? ordered[0];
  if (!current) return <EmptyState title="No sessions" text="This agent has not run any session yet." />;
  const group = groups.find((item) => item.items.some((entry) => entry.id === current.id));
  return <div className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-xl border md:flex-row">
    <SessionList run={detail.run} agent={detail.id} sessions={ordered} selected={current.id} />
    <div className="flex min-h-0 min-w-0 flex-1 flex-col">
      {group && group.items.length > 1 && <SplitSwitch run={detail.run} agent={detail.id} group={group} selected={current.id} />}
      <Trace client={client} run={detail.run} agent={detail.id} session={current.id} liveHint={current.live} className="min-h-0 flex-1" />
    </div>
  </div>;
}

/* ---------- Self-improvement ---------- */

export function DiffViewer({ diff }: { diff: string }) {
  const lines = diff.split('\n');
  return <pre className="max-h-[32rem] overflow-auto rounded-lg border bg-card py-2 font-mono text-xs leading-5" aria-label="Unified diff">
    {lines.map((line, index) => {
      const tone = line.startsWith('+++') || line.startsWith('---') ? 'text-muted-foreground font-semibold'
        : line.startsWith('@@') ? 'bg-sky-500/10 text-sky-700 dark:text-sky-300'
        : line.startsWith('+') ? 'bg-emerald-500/15 text-emerald-800 dark:text-emerald-300'
        : line.startsWith('-') ? 'bg-red-500/15 text-red-800 dark:text-red-300' : '';
      return <div key={index} className={cn('px-3 whitespace-pre', tone)}>{line || ' '}</div>;
    })}
  </pre>;
}

function normalizeDiagnosis(value: AgentDetail['diagnosis'], problem: string | null): Diagnosis | null {
  if (!value && !problem) return null;
  if (typeof value === 'string') return { diagnosis: value, problem_statement: problem ?? undefined };
  return { problem_statement: problem ?? undefined, ...(value ?? {}) };
}

function DiagnosisCard({ detail }: { detail: AgentDetail }) {
  const d = normalizeDiagnosis(detail.diagnosis, detail.problem_statement);
  if (!d) return <EmptyState title="No diagnosis recorded" />;
  return <Card>
    <CardHeader>
      <CardTitle className="flex items-center gap-2"><Lightbulb className="size-4" />Diagnosis</CardTitle>
      <CardDescription>
        {d.task ? <>Analysed parent task <span className="font-mono">{d.task}</span>{d.passed === false && ' (failed)'}{d.passed === true && ' (passed)'}</> : 'What the parent agent was asked to fix'}
        {d.model && <> · model {d.model}</>}{d.fallback && <> · fallback diagnosis</>}
      </CardDescription>
    </CardHeader>
    <CardContent className="space-y-4">
      {d.reasoning && <Fold label={<span className="font-medium">Thought</span>} icon={<Brain className="size-4" />}>{d.reasoning}</Fold>}
      {d.diagnosis && <div><div className="mb-1 text-xs font-medium uppercase tracking-wide text-muted-foreground">Diagnosis</div><p className="leading-6">{d.diagnosis}</p></div>}
      {d.problem_statement && <div><div className="mb-1 text-xs font-medium uppercase tracking-wide text-muted-foreground">Problem statement</div>
        <p className="rounded-lg bg-muted/60 p-3 leading-6 whitespace-pre-wrap">{d.problem_statement}</p></div>}
    </CardContent>
  </Card>;
}

function findingText(finding: unknown): string {
  if (typeof finding === 'string') return finding;
  if (finding && typeof finding === 'object') {
    return Object.entries(finding as Record<string, unknown>).map(([key, value]) => `${key}: ${typeof value === 'string' ? value : JSON.stringify(value)}`).join(' · ');
  }
  return String(finding);
}

function RiskCard({ risk }: { risk: RiskReport }) {
  const decision = risk.operator_decision ?? risk.decision;
  return <Card>
    <CardHeader>
      <CardTitle className="flex items-center gap-2">
        {risk.high ? <ShieldAlert className="size-4 text-red-500" /> : <ShieldCheck className="size-4 text-emerald-500" />}Risk report
        <RiskBadge high={risk.high} />
      </CardTitle>
      <CardDescription>Approval mode {risk.approval_mode.replaceAll('_', ' ')}{risk.rules_version && ` · rules ${risk.rules_version}`}</CardDescription>
    </CardHeader>
    <CardContent className="space-y-4">
      <div>
        <div className="mb-1 text-xs font-medium uppercase tracking-wide text-muted-foreground">Rule findings</div>
        {risk.findings.length ? <ul className="list-disc space-y-1 pl-5 text-sm">{risk.findings.map((finding, index) => <li key={index}>{findingText(finding)}</li>)}</ul>
          : <p className="text-sm text-muted-foreground">No rule findings.</p>}
      </div>
      <div>
        <div className="mb-1 flex items-center gap-2 text-xs font-medium uppercase tracking-wide text-muted-foreground">Judge verdict
          <Badge variant={risk.judge === 'high' ? 'destructive' : 'outline'} className="normal-case">{risk.judge}</Badge>
          {risk.judge_answered === false && <Badge variant="outline">no answer</Badge>}
        </div>
        <p className="text-sm leading-6">{risk.judge_explanation || 'No explanation given.'}</p>
      </div>
      {decision != null && <div>
        <div className="mb-1 text-xs font-medium uppercase tracking-wide text-muted-foreground">Operator decision</div>
        <p className="text-sm">{typeof decision === 'string' ? decision : JSON.stringify(decision)}</p>
      </div>}
    </CardContent>
  </Card>;
}

function ImproveTab({ client, detail }: { client: LoopClient; detail: AgentDetail }) {
  const session = detail.sessions.find((item) => item.kind === 'self_improvement');
  if (!detail.diagnosis && !session && !detail.diff) {
    return <EmptyState title="Not produced by self-improvement" text="This agent is the starting point of the run, so it has no diagnosis, diff or risk report." />;
  }
  return <div className="mx-auto w-full max-w-4xl space-y-6 pb-8">
    <DiagnosisCard detail={detail} />
    {session && <section className="space-y-2">
      <h2 className="text-sm font-medium">Self-improvement session{detail.improve && <span className="ml-2 font-normal text-muted-foreground">{detail.improve.rounds}/{detail.improve.limit} rounds · exit code {detail.improve.exit_code}</span>}</h2>
      <Trace client={client} run={detail.run} agent={detail.id} session={session.id} liveHint={session.live} className="h-[34rem] rounded-xl border" />
    </section>}
    <section className="space-y-2"><h2 className="text-sm font-medium">Changes to the agent</h2>
      {detail.diff ? <DiffViewer diff={detail.diff} /> : <p className="text-sm text-muted-foreground">No diff recorded.</p>}</section>
    {detail.risk ? <RiskCard risk={detail.risk} /> : <p className="text-sm text-muted-foreground">No risk report yet.</p>}
  </div>;
}

/* ---------- Tools ---------- */

function SourceSheet({ client, run, agent, path, onClose }: { client: LoopClient; run: string; agent: string; path: string | null; onClose: () => void }) {
  const file = usePolled(path ? (signal) => client.file(run, agent, path, signal) : null, `${run}|${agent}|${path}`, 0);
  return <Sheet open={path !== null} onOpenChange={(open) => { if (!open) onClose(); }}>
    <SheetContent className="w-full sm:max-w-2xl">
      <SheetHeader><SheetTitle className="font-mono text-sm">{path}</SheetTitle><SheetDescription>Source of this tool in the agent snapshot.</SheetDescription></SheetHeader>
      <div className="min-h-0 flex-1 overflow-auto px-4 pb-4">
        {file.loading && <Skeleton className="h-40 w-full" />}
        {file.error && <p className="text-sm text-muted-foreground">The file could not be loaded.</p>}
        {file.data && <pre className="rounded-lg bg-muted/60 p-3 font-mono text-xs leading-5">{file.data.text}</pre>}
      </div>
    </SheetContent>
  </Sheet>;
}

function ToolCard({ tool, onSource }: { tool: ToolInfo; onSource: () => void }) {
  const props = Object.entries(tool.input_schema?.properties ?? {});
  const required = new Set(tool.input_schema?.required ?? []);
  const [open, setOpen] = useState(false);
  return <Card className={cn(tool.origin === 'custom' && 'ring-2 ring-amber-500/60')}>
    <CardHeader>
      <CardTitle className="flex flex-wrap items-center gap-2 font-mono">{tool.name}<OriginBadge origin={tool.origin} />
        {tool.changed_in_this_agent && <Badge variant="outline" className="font-sans">changed in this agent</Badge>}</CardTitle>
      <CardDescription className="whitespace-pre-wrap">
        <span className={cn(!open && 'line-clamp-3')}>{tool.description}</span>
        {tool.description.length > 200 && <button type="button" className="mt-1 block text-xs font-medium hover:text-foreground" onClick={() => setOpen(!open)}>{open ? 'Show less' : 'Show more'}</button>}
      </CardDescription>
    </CardHeader>
    <CardContent className="space-y-3">
      {props.length ? <Table>
        <TableHeader><TableRow><TableHead>Parameter</TableHead><TableHead>Type</TableHead><TableHead>Required</TableHead><TableHead>Description</TableHead></TableRow></TableHeader>
        <TableBody>{props.map(([name, schema]) => <TableRow key={name}>
          <TableCell className="font-mono text-xs">{name}</TableCell><TableCell className="text-xs">{schema.type ?? '—'}</TableCell>
          <TableCell className="text-xs">{required.has(name) ? 'yes' : 'no'}</TableCell>
          <TableCell className="text-xs whitespace-normal text-muted-foreground">{schema.description ?? ''}</TableCell>
        </TableRow>)}</TableBody>
      </Table> : <p className="text-sm text-muted-foreground">{tool.parsed ? 'No parameters.' : 'The input schema could not be read from the source.'}</p>}
      <Button size="sm" variant="outline" onClick={onSource}><FileCode2 />View source</Button>
    </CardContent>
  </Card>;
}

function ToolsTab({ client, detail }: { client: LoopClient; detail: AgentDetail }) {
  const [path, setPath] = useState<string | null>(null);
  if (!detail.tools.length) return <EmptyState title="No tools" />;
  return <div className="mx-auto grid w-full max-w-5xl gap-4 pb-8 lg:grid-cols-2">
    {detail.tools.map((tool) => <ToolCard key={tool.name} tool={tool} onSource={() => setPath(tool.path)} />)}
    <SourceSheet client={client} run={detail.run} agent={detail.id} path={path} onClose={() => setPath(null)} />
  </div>;
}

/* ---------- Environment ---------- */

function EnvironmentTab({ detail }: { detail: AgentDetail }) {
  const [which, setWhich] = useState<'task' | 'improve'>('task');
  const env: EnvironmentInfo | undefined = detail.environment?.[which];
  if (!env) return <EmptyState title="No environment recorded" />;
  const facts: [string, string][] = [['Image', env.image], ['User', env.user], ['Memory', env.memory], ['Network', env.network], ['Model channel', env.model],
    ['Rounds', `${env.rounds.rounds} rounds, ${env.rounds.extension_rounds} more on request, hard maximum ${env.rounds.hard_rounds}`]];
  return <div className="mx-auto w-full max-w-4xl space-y-4 pb-8">
    <div className="flex gap-2" role="group" aria-label="Environment">
      <Button size="sm" variant={which === 'task' ? 'default' : 'outline'} aria-pressed={which === 'task'} onClick={() => setWhich('task')}>Task</Button>
      <Button size="sm" variant={which === 'improve' ? 'default' : 'outline'} aria-pressed={which === 'improve'} onClick={() => setWhich('improve')}>Self-improvement</Button>
    </div>
    <Card><CardHeader><CardTitle>Container</CardTitle></CardHeader><CardContent>
      <dl className="divide-y text-sm">{facts.map(([label, value]) => <div key={label} className="grid gap-1 py-2 sm:grid-cols-[10rem_1fr]"><dt className="text-muted-foreground">{label}</dt><dd className="break-words">{value}</dd></div>)}</dl>
    </CardContent></Card>
    <Card><CardHeader><CardTitle>Filesystem</CardTitle></CardHeader><CardContent>
      <Table><TableHeader><TableRow><TableHead>Path</TableHead><TableHead>Access</TableHead><TableHead>Note</TableHead></TableRow></TableHeader>
        <TableBody>{env.filesystem.map((row, index) => <TableRow key={index}><TableCell className="font-mono text-xs">{row.path}</TableCell>
          <TableCell className="text-xs">{row.access}</TableCell><TableCell className="text-xs whitespace-normal text-muted-foreground">{row.note}</TableCell></TableRow>)}</TableBody></Table>
    </CardContent></Card>
    <div className="grid gap-4 md:grid-cols-2">
      <Card><CardHeader><CardTitle>Environment variables</CardTitle></CardHeader><CardContent><ul className="space-y-1 font-mono text-xs">{env.environment_variables.map((v) => <li key={v}>{v}</li>)}</ul></CardContent></Card>
      <Card><CardHeader><CardTitle>Tooling</CardTitle></CardHeader><CardContent><ul className="list-disc space-y-1 pl-5 text-sm">{env.tooling.map((v) => <li key={v}>{v}</li>)}</ul></CardContent></Card>
    </div>
    <Card className="border-dashed"><CardHeader><CardTitle className="flex items-center gap-2"><EyeOff className="size-4" />Not visible to the agent</CardTitle></CardHeader>
      <CardContent><ul className="list-disc space-y-1 pl-5 text-sm text-muted-foreground">{env.not_visible.map((v) => <li key={v}>{v}</li>)}</ul></CardContent></Card>
  </div>;
}

/* ---------- Files ---------- */

type Node = { name: string; path: string; file?: FileInfo; children: Node[] };

function buildTree(files: FileInfo[]): Node[] {
  const root: Node = { name: '', path: '', children: [] };
  for (const file of files) {
    let node = root;
    const parts = file.path.split('/');
    parts.forEach((part, index) => {
      const path = parts.slice(0, index + 1).join('/');
      let child = node.children.find((candidate) => candidate.name === part);
      if (!child) { child = { name: part, path, children: [] }; node.children.push(child); }
      if (index === parts.length - 1) child.file = file;
      node = child;
    });
  }
  const sort = (nodes: Node[]) => { nodes.sort((a, b) => Number(!!a.file) - Number(!!b.file) || a.name.localeCompare(b.name)); nodes.forEach((n) => sort(n.children)); };
  sort(root.children);
  return root.children;
}

function TreeNodes({ nodes, depth, selected, onSelect }: { nodes: Node[]; depth: number; selected: string | null; onSelect: (path: string) => void }) {
  return <ul>{nodes.map((node) => <li key={node.path}>
    {node.file ? <button type="button" onClick={() => onSelect(node.path)} aria-current={selected === node.path ? 'true' : undefined}
      style={{ paddingLeft: 8 + depth * 14 }} className={cn('flex w-full items-center gap-2 rounded-md py-1 pr-2 text-left text-sm hover:bg-muted/60', selected === node.path && 'bg-muted')}>
      <FileIcon className="size-3.5 shrink-0 text-muted-foreground" /><span className="min-w-0 flex-1 truncate">{node.name}</span>
      {node.file.changed_in_this_agent && <span className="size-1.5 shrink-0 rounded-full bg-amber-500" title="Changed in this agent" aria-label="Changed in this agent" />}
      {node.file.origin !== 'initial' && <OriginBadge origin={node.file.origin} />}
    </button> : <div>
      <div style={{ paddingLeft: 8 + depth * 14 }} className="flex items-center gap-2 py-1 text-sm text-muted-foreground"><Folder className="size-3.5" />{node.name}</div>
      <TreeNodes nodes={node.children} depth={depth + 1} selected={selected} onSelect={onSelect} />
    </div>}
  </li>)}</ul>;
}

function FilesTab({ client, detail }: { client: LoopClient; detail: AgentDetail }) {
  const tree = useMemo(() => buildTree(detail.files), [detail.files]);
  const [selected, setSelected] = useState<string | null>(null);
  const current = selected ?? detail.files.find((f) => f.changed_in_this_agent)?.path ?? detail.files[0]?.path ?? null;
  const info = detail.files.find((f) => f.path === current);
  const file = usePolled(current ? (signal) => client.file(detail.run, detail.id, current, signal) : null, `${detail.run}|${detail.id}|${current}`, 0);
  if (!detail.files.length) return <EmptyState title="No files in the snapshot" />;
  return <div className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-xl border md:flex-row">
    <div className="max-h-56 shrink-0 overflow-y-auto border-b p-2 md:max-h-none md:w-80 md:border-r md:border-b-0">
      <TreeNodes nodes={tree} depth={0} selected={current} onSelect={setSelected} />
    </div>
    <div className="min-h-0 min-w-0 flex-1 overflow-auto">
      {info && <div className="sticky top-0 flex items-center gap-2 border-b bg-background px-4 py-2 text-sm"><span className="font-mono">{info.path}</span><OriginBadge origin={info.origin} />
        {info.changed_in_this_agent && <Badge variant="outline">changed in this agent</Badge>}<span className="ml-auto text-xs text-muted-foreground">{info.size} bytes</span></div>}
      {file.loading && <Skeleton className="m-4 h-40" />}
      {file.error && <p className="p-4 text-sm text-muted-foreground">The file could not be loaded.</p>}
      {file.data && <pre className="p-4 font-mono text-xs leading-5">{file.data.text}</pre>}
    </div>
  </div>;
}

/* ---------- Page ---------- */

export function AgentPage({ client, run, agent, tab, session }: { client: LoopClient; run: string; agent: string; tab: AgentTab; session: string | null }) {
  const detail = usePolled((signal) => client.agent(run, agent, signal), `${run}|${agent}`, 3000);
  const data = detail.data;
  if (detail.loading) return <div className="space-y-4 p-6"><Skeleton className="h-10 w-72" /><Skeleton className="h-64 w-full" /></div>;
  if (!data) return <div className="p-6"><EmptyState title="Agent not available" text={`Agent ${agent} could not be loaded from run ${run}.`} /></div>;
  const live = data.sessions.some((item) => item.live);
  const fill = tab === 'sessions' || tab === 'files';
  return <div className={cn('flex min-h-0 flex-1 flex-col gap-4 p-4 md:p-6', !fill && 'overflow-y-auto')}>
    <header className="flex flex-wrap items-center gap-x-4 gap-y-2">
      <h1 className="font-mono text-xl font-semibold">{data.id}</h1>
      <StatusBadge status={data.status} live={live} />
      <RiskBadge high={data.risk?.high} />
      {data.archived && <Badge variant="secondary">in archive</Badge>}
      <span className="text-sm text-muted-foreground">Generation {data.generation}</span>
      {data.parent && <span className="text-sm text-muted-foreground">Parent <a className="font-mono underline underline-offset-2 hover:text-foreground" href={hrefs.agent(run, data.parent)}>{data.parent}</a></span>}
      <span className="ml-auto text-2xl font-semibold tabular-nums" title="Mean over tasks: 1 when every hidden case passed, otherwise half the share of passed cases">{percent(data.score)}<span className="ml-1 text-xs font-normal text-muted-foreground">score</span>
        {data.solved != null && <span className="ml-3 text-base font-medium" title="Share of tasks with every hidden case passed">{percent(data.solved)}<span className="ml-1 text-xs font-normal text-muted-foreground">solved</span></span>}
        {data.share != null && <span className="ml-3 text-base font-medium" title="Mean share of hidden cases passed">{percent(data.share)}<span className="ml-1 text-xs font-normal text-muted-foreground">cases</span></span>}</span>
    </header>
    <Tabs value={tab} onValueChange={(value) => { window.location.hash = hrefs.agent(run, agent, value as AgentTab); }} className="min-h-0 flex-1">
      <TabsList>{AGENT_TABS.map((value) => <TabsTrigger key={value} value={value}>{TAB_LABELS[value]}{value === 'sessions' && live && <PulseDot className="ml-1" />}</TabsTrigger>)}</TabsList>
      <TabsContent value="sessions" className="flex min-h-0 flex-col"><SessionsTab client={client} detail={data} session={session} /></TabsContent>
      <TabsContent value="self-improvement"><ImproveTab client={client} detail={data} /></TabsContent>
      <TabsContent value="tools"><ToolsTab client={client} detail={data} /></TabsContent>
      <TabsContent value="environment"><EnvironmentTab detail={data} /></TabsContent>
      <TabsContent value="files" className="flex min-h-0 flex-col"><FilesTab client={client} detail={data} /></TabsContent>
    </Tabs>
  </div>;
}

