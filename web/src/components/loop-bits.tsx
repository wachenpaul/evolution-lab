import { Archive, Check, CircleAlert, CircleDot, CircleOff, PauseCircle, type LucideIcon } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { cn } from '@/lib/utils';

export function PulseDot({ className }: { className?: string }) {
  return <span className={cn('relative flex size-2 shrink-0', className)} aria-hidden="true">
    <span className="absolute inline-flex size-full animate-ping rounded-full bg-emerald-500 opacity-70" />
    <span className="relative inline-flex size-2 rounded-full bg-emerald-500" />
  </span>;
}

export function LiveBadge({ className }: { className?: string }) {
  return <Badge variant="outline" className={cn('gap-1.5 border-emerald-500/40 text-emerald-600 dark:text-emerald-400', className)}>
    <PulseDot />Live
  </Badge>;
}

const statusIcons: Record<string, { icon: LucideIcon; className: string; label: string }> = {
  archived: { icon: Check, className: 'text-emerald-600 dark:text-emerald-400', label: 'Archived' },
  discarded: { icon: CircleOff, className: 'text-muted-foreground', label: 'Discarded' },
  parked: { icon: PauseCircle, className: 'text-amber-500', label: 'Parked' },
  failed: { icon: CircleAlert, className: 'text-red-500', label: 'Failed' },
};

/** Status marker used in the sidebar and cards: live pulse, archived check, grey/amber/red dots. */
export function AgentStatusIcon({ status, live, className }: { status: string; live?: boolean; className?: string }) {
  if (live) return <PulseDot className={cn('m-1', className)} />;
  const entry = statusIcons[status];
  const Icon = entry?.icon ?? CircleDot;
  return <Icon className={cn('size-4 shrink-0', entry?.className ?? 'text-muted-foreground', className)} aria-label={entry?.label ?? status} />;
}

export function StatusBadge({ status, live }: { status: string; live?: boolean }) {
  if (live) return <LiveBadge />;
  const tone: Record<string, string> = {
    archived: 'border-emerald-500/40 text-emerald-700 dark:text-emerald-400',
    parked: 'border-amber-500/50 text-amber-700 dark:text-amber-400',
    failed: 'border-red-500/50 text-red-600 dark:text-red-400',
    discarded: 'text-muted-foreground',
  };
  const Icon = statusIcons[status]?.icon ?? Archive;
  return <Badge variant="outline" className={cn('capitalize', tone[status])}><Icon />{status}</Badge>;
}

export function RiskBadge({ high }: { high: boolean | null | undefined }) {
  if (high == null) return null;
  return high
    ? <Badge variant="destructive">High risk</Badge>
    : <Badge variant="outline" className="text-muted-foreground">Low risk</Badge>;
}

export function percent(score: number | null | undefined) {
  return score == null ? '—' : `${Math.round(score * 1000) / 10}%`;
}
