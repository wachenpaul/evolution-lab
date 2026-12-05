import { GitBranch, Radio } from 'lucide-react';
import { useMemo } from 'react';
import { AgentStatusIcon, LiveBadge, percent, RiskBadge, StatusBadge } from '@/components/loop-bits';
import { TracePreview } from '@/components/trace/Trace';
import { Badge } from '@/components/ui/badge';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import type { LoopClient } from '@/loop/client';
import { usePolled } from '@/loop/hooks';
import type { AgentSummary, LoopRun, LoopRunSummary } from '@/loop/types';
import { hrefs } from '@/route';
import { cn } from '@/lib/utils';

export function EmptyState({ icon: Icon = GitBranch, title, text }: { icon?: typeof GitBranch; title: string; text?: string }) {
  return <div className="flex min-h-48 flex-col items-center justify-center gap-2 rounded-xl border border-dashed p-8 text-center">
    <Icon className="size-6 text-muted-foreground" />
    <p className="font-medium">{title}</p>
    {text && <p className="max-w-md text-sm text-muted-foreground">{text}</p>}
  </div>;
}

export function PageTitle({ title, description, children }: { title: string; description?: string; children?: React.ReactNode }) {
  return <div className="flex flex-wrap items-end justify-between gap-3">
    <div><h1 className="text-2xl font-semibold tracking-tight">{title}</h1>{description && <p className="text-sm text-muted-foreground">{description}</p>}</div>
    {children && <div className="flex flex-wrap items-center gap-2">{children}</div>}
  </div>;
}

function AgentCard({ run, agent }: { run: string; agent: AgentSummary }) {
  return <a href={hrefs.agent(run, agent.id)} className="block w-60 shrink-0 rounded-xl outline-none focus-visible:ring-2 focus-visible:ring-ring">
    <Card size="sm" className={cn('h-full transition-shadow hover:shadow-md', agent.live && 'ring-emerald-500/50')}>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 font-mono text-sm"><AgentStatusIcon status={agent.status} live={agent.live} />{agent.id}</CardTitle>
        <p className="text-xs text-muted-foreground">{agent.parent ? <>from <span className="font-mono">{agent.parent}</span></> : 'Root agent'}</p>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="flex items-end justify-between">
          <span className="text-3xl font-semibold tracking-tight tabular-nums">{percent(agent.score)}</span>
          <span className="pb-1 text-xs text-muted-foreground tabular-nums">{agent.tasks_passed}/{agent.tasks_done} tasks passed</span>
        </div>
        <div className="flex flex-wrap gap-1.5"><StatusBadge status={agent.status} live={agent.live} /><RiskBadge high={agent.risk_high} /></div>
      </CardContent>
    </Card>
  </a>;
}

export function TreePage({ run, summary }: { run: LoopRun | null; summary: LoopRunSummary | undefined }) {
  const generations = useMemo(() => {
    const map = new Map<number, AgentSummary[]>();
    for (const agent of run?.agents ?? []) map.set(agent.generation, [...(map.get(agent.generation) ?? []), agent]);
    return [...map.entries()].sort((a, b) => a[0] - b[0]);
  }, [run]);
  if (!run) return <div className="space-y-4 p-6"><Skeleton className="h-8 w-64" /><Skeleton className="h-40 w-full" /></div>;
  return <div className="space-y-6 p-6">
    <PageTitle title="Evolution tree" description={`Run ${run.id} · generation ${run.generation}${summary ? ` of ${summary.generations}` : ''} · ${run.agents.length} agents`}>
      {summary?.live && <LiveBadge />}
      {run.stopped && <Badge variant="outline">Stopped</Badge>}
      {summary && <Badge variant="secondary">Approval: {summary.approval_mode.replaceAll('_', ' ')}</Badge>}
    </PageTitle>
    {!generations.length && <EmptyState title="No agents yet" text="Agents appear here once the loop has evaluated the initial agent." />}
    <div className="space-y-5">
      {generations.map(([generation, agents]) => <section key={generation} aria-label={`Generation ${generation}`} className="flex items-start gap-4">
        <div className="w-24 shrink-0 pt-2 text-sm font-medium text-muted-foreground">Generation {generation}</div>
        <div className="flex flex-wrap gap-3 border-l pl-4">{agents.map((agent) => <AgentCard key={agent.id} run={run.id} agent={agent} />)}</div>
      </section>)}
    </div>
  </div>;
}

function LiveAgentSessions({ client, run, agent }: { client: LoopClient; run: string; agent: string }) {
  const detail = usePolled((signal) => client.agent(run, agent, signal), `${run}|${agent}`, 3000);
  const live = detail.data?.sessions.filter((session) => session.live) ?? [];
  return <>{live.map((session) => <a key={session.id} href={hrefs.agent(run, agent, session.kind === 'self_improvement' ? 'self-improvement' : 'sessions', session.id)}
    className="block rounded-xl outline-none focus-visible:ring-2 focus-visible:ring-ring">
    <Card size="sm" className="h-full ring-emerald-500/40 transition-shadow hover:shadow-md">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-sm"><LiveBadge /><span className="font-mono">{agent}</span></CardTitle>
        <p className="truncate text-xs text-muted-foreground">{session.title}{session.limit ? ` · round ${session.rounds ?? 0}/${session.limit}` : ''}</p>
      </CardHeader>
      <CardContent className="max-h-56 overflow-hidden"><TracePreview client={client} run={run} agent={agent} session={session.id} /></CardContent>
    </Card>
  </a>)}</>;
}

export function LivePage({ client, run }: { client: LoopClient; run: LoopRun | null }) {
  if (!run) return <div className="space-y-4 p-6"><Skeleton className="h-8 w-64" /><Skeleton className="h-40 w-full" /></div>;
  const liveAgents = run.agents.filter((agent) => agent.live);
  return <div className="space-y-6 p-6">
    <PageTitle title="Live now" description={`Sessions running right now in run ${run.id}`} />
    {!liveAgents.length ? <EmptyState icon={Radio} title="Nothing is running" text="No agent has a live session. Running sessions show up here with a live trace preview." />
      : <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">{liveAgents.map((agent) => <LiveAgentSessions key={agent.id} client={client} run={run.id} agent={agent.id} />)}</div>}
  </div>;
}
