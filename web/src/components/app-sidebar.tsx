import {
  Activity, Archive, Beaker, BookOpen, Boxes, ChevronRight, ChevronsUpDown, CircleHelp, FlaskConical, GitFork, LayoutGrid, Radio, Settings2,
  SlidersHorizontal, Waypoints, type LucideIcon,
} from 'lucide-react';
import { useEffect, useMemo } from 'react';
import { AgentStatusIcon } from '@/components/loop-bits';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuTrigger } from '@/components/ui/dropdown-menu';
import {
  Sidebar, SidebarContent, SidebarFooter, SidebarGroup, SidebarGroupLabel, SidebarHeader, SidebarMenu, SidebarMenuBadge, SidebarMenuButton,
  SidebarMenuItem, SidebarMenuSub, SidebarMenuSubButton, SidebarMenuSubItem, SidebarRail, useSidebar,
} from '@/components/ui/sidebar';
import type { LoopRun, LoopRunSummary } from '@/loop/types';
import { hrefs, type LegacyPage, type Route } from '@/route';

export const PAGE_GROUPS: { label: string; pages: { id: LegacyPage; label: string; icon: LucideIcon }[] }[] = [
  { label: 'Experiments', pages: [
    { id: 'overview', label: 'Overview', icon: LayoutGrid },
    { id: 'control', label: 'Experiment control', icon: SlidersHorizontal },
    { id: 'live', label: 'Live session', icon: Radio },
    { id: 'artifacts', label: 'Artifacts', icon: Archive },
  ] },
  { label: 'Research', pages: [
    { id: 'evolution', label: 'Evolution reviews', icon: Waypoints },
    { id: 'benchmarks', label: 'Benchmarks', icon: BookOpen },
    { id: 'capabilities', label: 'Capabilities', icon: Boxes },
  ] },
  { label: 'System', pages: [
    { id: 'runtime', label: 'Runtime', icon: Activity },
    { id: 'settings', label: 'Settings', icon: Settings2 },
  ] },
];

export function pageLabel(page: LegacyPage) {
  for (const group of PAGE_GROUPS) for (const item of group.pages) if (item.id === page) return { group: group.label, label: item.label };
  return { group: 'Experiments', label: 'Overview' };
}

function RunSwitcher({ runs, current }: { runs: LoopRunSummary[]; current: string | null }) {
  const active = runs.find((run) => run.id === current);
  return <SidebarMenu>
    <SidebarMenuItem>
      <DropdownMenu>
        <DropdownMenuTrigger render={<SidebarMenuButton size="lg" aria-label="DGM loop run" className="data-popup-open:bg-sidebar-accent" />}>
          <div className="flex aspect-square size-8 items-center justify-center rounded-lg bg-sidebar-primary text-sidebar-primary-foreground"><Beaker className="size-4" /></div>
          <div className="grid flex-1 text-left text-sm leading-tight">
            <span className="truncate font-semibold">Evolution Lab</span>
            <span className="truncate text-xs text-muted-foreground">{active ? `Run ${active.id}` : runs.length ? 'Select a run' : 'No loop runs'}</span>
          </div>
          <ChevronsUpDown className="ml-auto size-4" />
        </DropdownMenuTrigger>
        <DropdownMenuContent className="min-w-60" align="start" side="bottom">
          <DropdownMenuLabel>DGM loop runs</DropdownMenuLabel>
          {!runs.length && <DropdownMenuItem disabled>No runs available</DropdownMenuItem>}
          {runs.map((run) => <DropdownMenuItem key={run.id} onClick={() => { window.location.hash = hrefs.tree(run.id); }}>
            {run.live ? <AgentStatusIcon status="live" live /> : <GitFork className="size-4" />}
            <span className="flex-1 truncate">{run.id}</span>
            <span className="text-xs text-muted-foreground">gen {run.generation}/{run.generations} · {run.agents} agents</span>
          </DropdownMenuItem>)}
        </DropdownMenuContent>
      </DropdownMenu>
    </SidebarMenuItem>
  </SidebarMenu>;
}

export function AppSidebar({ route, runs, runId, run, status }: {
  route: Route; runs: LoopRunSummary[]; runId: string | null; run: LoopRun | null; status: string;
}) {
  const { setOpenMobile } = useSidebar();
  const routeKey = JSON.stringify(route);
  useEffect(() => { setOpenMobile(false); }, [routeKey, setOpenMobile]);  // the mobile sheet closes after navigation
  const generations = useMemo(() => {
    const map = new Map<number, LoopRun['agents']>();
    for (const agent of run?.agents ?? []) map.set(agent.generation, [...(map.get(agent.generation) ?? []), agent]);
    return [...map.entries()].sort((a, b) => a[0] - b[0]);
  }, [run]);
  const liveCount = run?.agents.filter((agent) => agent.live).length ?? 0;
  const activeAgent = route.kind === 'agent' ? route.agent : null;
  const activeGeneration = run?.agents.find((agent) => agent.id === activeAgent)?.generation;

  return <Sidebar collapsible="icon">
    <SidebarHeader><RunSwitcher runs={runs} current={runId} /></SidebarHeader>
    <SidebarContent>
      <SidebarGroup>
        <SidebarGroupLabel>Agents</SidebarGroupLabel>
        <SidebarMenu>
          <SidebarMenuItem>
            <SidebarMenuButton tooltip="Evolution tree" isActive={route.kind === 'tree'} render={runId ? <a href={hrefs.tree(runId)} /> : <button type="button" disabled />}>
              <GitFork /><span>Evolution tree</span>
            </SidebarMenuButton>
          </SidebarMenuItem>
          <SidebarMenuItem>
            <SidebarMenuButton tooltip="Live now" isActive={route.kind === 'live'} render={runId ? <a href={hrefs.live(runId)} /> : <button type="button" disabled />}>
              <Radio /><span>Live now</span>
            </SidebarMenuButton>
            {liveCount > 0 && <SidebarMenuBadge className="text-emerald-600 dark:text-emerald-400">{liveCount}</SidebarMenuBadge>}
          </SidebarMenuItem>
          {generations.map(([generation, agents]) => <Collapsible key={`${runId}-${generation}-${activeGeneration === generation}`}
            defaultOpen={activeGeneration === generation || generation === (run?.generation ?? 0) || generations.length <= 3} render={<SidebarMenuItem />}>
            <CollapsibleTrigger render={<SidebarMenuButton tooltip={`Generation ${generation}`} className="group/gen" />}>
              <FlaskConical /><span>Generation {generation}</span>
              <ChevronRight className="ml-auto transition-transform group-data-panel-open/gen:rotate-90" />
            </CollapsibleTrigger>
            <CollapsibleContent>
              <SidebarMenuSub>
                {agents.map((agent) => <SidebarMenuSubItem key={agent.id}>
                  <SidebarMenuSubButton isActive={activeAgent === agent.id} render={<a href={hrefs.agent(run!.id, agent.id)} />}>
                    <AgentStatusIcon status={agent.status} live={agent.live} /><span>{agent.id}</span>
                  </SidebarMenuSubButton>
                </SidebarMenuSubItem>)}
              </SidebarMenuSub>
            </CollapsibleContent>
          </Collapsible>)}
        </SidebarMenu>
      </SidebarGroup>
      {PAGE_GROUPS.map((group) => <SidebarGroup key={group.label}>
        <SidebarGroupLabel>{group.label}</SidebarGroupLabel>
        <SidebarMenu>
          {group.pages.map(({ id, label, icon: Icon }) => <SidebarMenuItem key={id}>
            <SidebarMenuButton tooltip={label} isActive={route.kind === 'legacy' && route.page === id} render={<a href={hrefs.page(id)} aria-label={label} />}>
              <Icon /><span>{label}</span>
            </SidebarMenuButton>
          </SidebarMenuItem>)}
        </SidebarMenu>
      </SidebarGroup>)}
    </SidebarContent>
    <SidebarFooter>
      <div className="flex items-center gap-2 px-2 py-1 text-xs text-muted-foreground group-data-[collapsible=icon]:justify-center">
        <CircleHelp className="size-4" /><span className="group-data-[collapsible=icon]:hidden">Local API · {status}</span>
      </div>
    </SidebarFooter>
    <SidebarRail />
  </Sidebar>;
}
