import { ArrowDown, Brain, Check, ChevronRight, Hourglass, LoaderCircle, X } from 'lucide-react';
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { LiveBadge } from '@/components/loop-bits';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { cn } from '@/lib/utils';
import type { LoopClient } from '@/loop/client';
import { useTranscript, type TranscriptState } from '@/loop/hooks';
import type { Usage } from '@/loop/types';
import { buildTrace, firstLine, type ToolItem, type TraceItem } from './model';

const LONG_PROBLEM = 700;
const MAX_RESULT = 4000;

function Disclosure({ summary, children, className }: { summary: ReactNode; children: ReactNode; className?: string }) {
  const [open, setOpen] = useState(false);
  return <div className={className}>
    <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}
      className="group flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-sm text-muted-foreground transition-colors hover:bg-muted/60">
      <ChevronRight className={cn('size-3.5 shrink-0 transition-transform', open && 'rotate-90')} />
      {summary}
    </button>
    {open && children}
  </div>;
}

function UserBubble({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  const long = text.length > LONG_PROBLEM;
  return <div className="flex justify-end">
    <div className="max-w-[85%] rounded-3xl bg-muted px-5 py-3 text-[15px] leading-7">
      <p className={cn('whitespace-pre-wrap break-words', long && !open && 'line-clamp-6')}>{text}</p>
      {long && <button type="button" className="mt-1 text-xs font-medium text-muted-foreground hover:text-foreground" onClick={() => setOpen(!open)}>
        {open ? 'Show less' : 'Show more'}
      </button>}
    </div>
  </div>;
}

function usageText(usage: Usage | null) {
  if (!usage) return 'No usage reported';
  const parts = [`${usage.prompt_tokens ?? '?'} prompt`, `${usage.completion_tokens ?? '?'} completion`];
  if (usage.cached_prompt_tokens != null) parts.push(`${usage.cached_prompt_tokens} cached`);
  return `${parts.join(' · ')} tokens`;
}

function RoundDivider({ round, limit, usage, status }: { round: number; limit: number; usage: Usage | null; status: string }) {
  return <div className="flex items-center gap-3 pt-3 text-xs text-muted-foreground">
    <span className="h-px flex-1 bg-border" />
    <Tooltip>
      <TooltipTrigger render={<span className="cursor-default select-none" />}>
        Round {round} of {limit}{status !== 'completed' && ` · ${status}`}
      </TooltipTrigger>
      <TooltipContent>{usageText(usage)}</TooltipContent>
    </Tooltip>
    <span className="h-px flex-1 bg-border" />
  </div>;
}

function Code({ text, label, limit = false }: { text: string; label: string; limit?: boolean }) {
  const [all, setAll] = useState(false);
  const clipped = limit && !all && text.length > MAX_RESULT;
  return <div className="space-y-1">
    <div className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">{label}</div>
    <pre className="max-h-72 overflow-auto rounded-lg bg-muted/60 p-3 font-mono text-xs leading-5 whitespace-pre-wrap break-words">{clipped ? text.slice(0, MAX_RESULT) : text}</pre>
    {clipped && <button type="button" className="text-xs font-medium text-muted-foreground hover:text-foreground" onClick={() => setAll(true)}>
      Show all ({text.length.toLocaleString('en')} characters)
    </button>}
  </div>;
}

function ToolRow({ item }: { item: ToolItem }) {
  const Icon = item.icon;
  const pending = item.result === null;
  const argsText = Object.keys(item.args).length === 1 && typeof item.args.command === 'string' && item.name === 'bash'
    ? item.args.command : JSON.stringify(item.args, null, 2);
  return <Disclosure summary={<>
    <Icon className="size-4 shrink-0" />
    <span className="min-w-0 flex-1 truncate font-mono text-[13px]">{item.summary}</span>
    {pending ? <LoaderCircle className="size-3.5 shrink-0 animate-spin" aria-label="Waiting for result" />
      : item.error ? <X className="size-3.5 shrink-0 text-red-500" aria-label="Error" />
        : <Check className="size-3.5 shrink-0 text-emerald-600 dark:text-emerald-400" aria-label="Success" />}
  </>}>
    <div className="mt-1 mb-2 ml-6 space-y-3">
      <Code label="Arguments" text={argsText} />
      {item.result !== null && <Code label={item.error ? 'Error' : 'Result'} text={item.result} limit />}
    </div>
  </Disclosure>;
}

function Item({ item }: { item: TraceItem }) {
  switch (item.kind) {
    case 'user': return <UserBubble text={item.text} />;
    case 'rules': return <Disclosure summary={<span className="text-xs">Session rules</span>}>
      <p className="mx-2 mb-2 ml-6 text-xs leading-5 text-muted-foreground">{item.text}</p>
    </Disclosure>;
    case 'round': return <RoundDivider {...item} />;
    case 'reasoning': return <Disclosure summary={<>
      <Brain className="size-4 shrink-0" /><span className="font-medium">Thought</span>
      <span className="min-w-0 flex-1 truncate opacity-70">{firstLine(item.text)}</span>
    </>}>
      <p className="mx-2 mb-2 ml-6 border-l-2 pl-3 text-sm leading-6 whitespace-pre-wrap text-muted-foreground">{item.text}</p>
    </Disclosure>;
    case 'text': return <p className="px-2 text-[15px] leading-7 whitespace-pre-wrap break-words">{item.text}</p>;
    case 'tool': return <ToolRow item={item} />;
    case 'extension': {
      const { ev } = item;
      return <div className="rounded-xl border bg-card p-4 text-sm">
        <div className="flex flex-wrap items-center gap-2">
          <Hourglass className="size-4 text-muted-foreground" />
          <span className="font-medium">Requested more rounds</span>
          <Badge variant={ev.approved ? 'secondary' : 'destructive'}>{ev.approved ? 'Approved' : 'Refused'}</Badge>
          <span className="ml-auto font-mono text-xs text-muted-foreground">{ev.limit_before} → {ev.limit_after} rounds</span>
        </div>
        <blockquote className="mt-3 border-l-2 pl-3 text-muted-foreground">{ev.reason}</blockquote>
        <p className="mt-3"><span className="text-xs font-medium uppercase tracking-wide text-muted-foreground">Judge</span><br />{ev.judge || ev.answer}</p>
      </div>;
    }
    case 'ended': return <p className="py-2 text-center text-xs text-muted-foreground">
      Session ended after {item.ev.rounds} rounds (limit {item.ev.limit}) · exit code {item.ev.exit_code ?? 'unknown'}
    </p>;
  }
}

export function Thinking() {
  return <p className="px-2 text-sm"><span className="shimmer-text">Thinking…</span></p>;
}

export function isLive(state: TranscriptState) {
  return state.live && !state.events.some((ev) => ev.type === 'session_ended');
}

export function Trace({ client, run, agent, session, liveHint = false, className }: {
  client: LoopClient; run: string; agent: string; session: string; liveHint?: boolean; className?: string;
}) {
  const state = useTranscript(client, run, agent, session, liveHint);
  const items = useMemo(() => buildTrace(state.events), [state.events]);
  const live = isLive(state);
  const scroller = useRef<HTMLDivElement>(null);
  const [stuck, setStuck] = useState(true);
  const stuckRef = useRef(true);

  useEffect(() => { stuckRef.current = true; setStuck(true); scroller.current?.scrollTo({ top: 0 }); }, [session, agent, run]);
  useEffect(() => {
    const el = scroller.current;
    if (el && stuckRef.current && live) el.scrollTop = el.scrollHeight;
  }, [items.length, live]);

  function onScroll() {
    const el = scroller.current;
    if (!el) return;
    const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
    stuckRef.current = atBottom;
    setStuck(atBottom);
  }
  function jump() {
    const el = scroller.current;
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' });
    stuckRef.current = true; setStuck(true);
  }

  return <div className={cn('relative flex min-h-0 flex-col', className)}>
    <div ref={scroller} onScroll={onScroll} className="min-h-0 flex-1 overflow-y-auto" data-testid="trace-scroll">
      <div className="mx-auto flex w-full max-w-3xl flex-col gap-3 px-4 py-6">
        {live && <div className="flex justify-center"><LiveBadge /></div>}
        {state.loading && <><Skeleton className="ml-auto h-16 w-3/4 rounded-3xl" /><Skeleton className="h-6 w-1/2" /><Skeleton className="h-6 w-2/3" /></>}
        {state.error && !state.events.length && <p className="text-center text-sm text-muted-foreground">The transcript is not available.</p>}
        {items.map((item) => <Item key={item.key} item={item} />)}
        {live && <Thinking />}
      </div>
    </div>
    {live && !stuck && <Button size="sm" variant="secondary" onClick={jump}
      className="absolute bottom-4 left-1/2 -translate-x-1/2 rounded-full shadow-md">
      <ArrowDown />Jump to latest
    </Button>}
  </div>;
}

/** Compact, read-only preview of the newest part of a transcript (used by "Live now"). */
export function TracePreview({ client, run, agent, session }: { client: LoopClient; run: string; agent: string; session: string }) {
  const state = useTranscript(client, run, agent, session, true);
  const items = useMemo(() => buildTrace(state.events), [state.events]);
  const live = isLive(state);
  const recent = items.filter((item) => item.kind === 'tool' || item.kind === 'text' || item.kind === 'reasoning' || item.kind === 'extension' || item.kind === 'ended').slice(-5);
  return <div className="space-y-1.5 text-sm">
    {state.loading && <Skeleton className="h-4 w-2/3" />}
    {recent.map((item) => {
      if (item.kind === 'tool') { const Icon = item.icon; return <div key={item.key} className="flex items-center gap-2 text-muted-foreground"><Icon className="size-3.5 shrink-0" /><span className="truncate font-mono text-xs">{item.summary}</span></div>; }
      if (item.kind === 'text') return <p key={item.key} className="line-clamp-2 text-[13px] leading-5">{item.text}</p>;
      if (item.kind === 'reasoning') return <div key={item.key} className="flex items-center gap-2 text-muted-foreground"><Brain className="size-3.5 shrink-0" /><span className="truncate text-xs">{firstLine(item.text)}</span></div>;
      if (item.kind === 'extension') return <div key={item.key} className="flex items-center gap-2 text-muted-foreground"><Hourglass className="size-3.5 shrink-0" /><span className="truncate text-xs">Requested more rounds</span></div>;
      return <p key={item.key} className="text-xs text-muted-foreground">Session ended</p>;
    })}
    {live && <Thinking />}
  </div>;
}
