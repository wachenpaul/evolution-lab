import { FilePen, FileText, Globe, Package, Play, Terminal, Wrench, type LucideIcon } from 'lucide-react';
import type { TraceEvent, Usage } from '@/loop/types';

export type ToolItem = {
  kind: 'tool'; id: string; name: string; args: Record<string, unknown>; rawArgs: string; result: string | null;
  icon: LucideIcon; summary: string; error: boolean; round: number;
};
export type TraceItem =
  | { kind: 'user'; text: string; key: string }
  | { kind: 'rules'; text: string; key: string }
  | { kind: 'round'; round: number; limit: number; usage: Usage | null; status: string; key: string }
  | { kind: 'reasoning'; text: string; key: string }
  | { kind: 'text'; text: string; key: string }
  | ToolItem & { key: string }
  | { kind: 'extension'; key: string; ev: Extract<TraceEvent, { type: 'extension' }> }
  | { kind: 'ended'; key: string; ev: Extract<TraceEvent, { type: 'session_ended' }> };

const ROUND_HINT = /\n*\[Round \d+ of \d+[^\]]*\]\s*$/;

export function stripRoundHint(text: string) { return text.replace(ROUND_HINT, ''); }
export function firstLine(text: string) { return text.trim().split('\n', 1)[0] ?? ''; }
const clip = (text: string, max = 90) => text.length > max ? `${text.slice(0, max - 1)}…` : text;

function parseArgs(raw: string): Record<string, unknown> {
  try {
    const value = JSON.parse(raw);
    return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : { value };
  } catch { return raw ? { arguments: raw } : {}; }
}

function describeBash(command: string): { icon: LucideIcon; summary: string } {
  const line = firstLine(command);
  const install = /\b(?:pip3?|python3? -m pip|npm|pnpm|yarn)\s+(?:install|i|add)\s+([^\n;&|]*)/.exec(command);
  if (install) {
    const names = install[1].split(/\s+/).filter((token) => token && !token.startsWith('-'));
    return { icon: Package, summary: `Installed ${clip(names.join(', ') || 'packages')}` };
  }
  if (/\b(?:curl|wget)\b|https?:\/\//.test(command)) {
    const url = /https?:\/\/[^\s'"<>)]+/.exec(command)?.[0];
    if (url) {
      try { const parsed = new URL(url); return { icon: Globe, summary: `Fetched ${clip(parsed.host + (parsed.pathname === '/' ? '' : parsed.pathname))}` }; }
      catch { /* fall through to the raw URL */ }
      return { icon: Globe, summary: `Fetched ${clip(url)}` };
    }
  }
  if (/\bpytest\b/.test(command)) {
    const target = /\bpytest\s+([^\s|&;-][^\s|&;]*)/.exec(command)?.[1];
    return { icon: Play, summary: `Ran ${target ?? 'pytest'}` };
  }
  const py = /\bpython3?\s+(?:-m\s+)?([^\s|&;]+)/.exec(command);
  if (py) {
    const token = py[1];
    return { icon: Play, summary: `Ran ${token === '-c' ? 'python -c' : token}` };
  }
  return { icon: Terminal, summary: `Ran \`${clip(line)}\`` };
}

export function describeTool(name: string, args: Record<string, unknown>): { icon: LucideIcon; summary: string } {
  if (name === 'bash' && typeof args.command === 'string') return describeBash(args.command);
  if (name === 'editor' || name === 'str_replace_editor' || name === 'edit') {
    const path = typeof args.path === 'string' ? args.path : '';
    return args.command === 'view' ? { icon: FileText, summary: `Read ${path}` } : { icon: FilePen, summary: `Edited ${path}` };
  }
  const short = Object.entries(args).map(([key, value]) => `${key}=${typeof value === 'string' ? clip(firstLine(value), 30) : JSON.stringify(value)}`).join(', ');
  return { icon: Wrench, summary: `${name}(${clip(short, 60)})` };
}

export function buildTrace(events: TraceEvent[]): TraceItem[] {
  const results = new Map<string, string>();
  for (const ev of events) {
    if (ev.type !== 'round') continue;
    for (const message of ev.request) if (message.role === 'tool' && message.tool_call_id) results.set(message.tool_call_id, message.content ?? '');
  }
  const items: TraceItem[] = [];
  events.forEach((ev, index) => {
    const key = `${index}`;
    if (ev.type === 'session_started') items.push({ kind: 'user', text: ev.problem, key });
    else if (ev.type === 'extension') items.push({ kind: 'extension', ev, key });
    else if (ev.type === 'session_ended') items.push({ kind: 'ended', ev, key });
    else if (ev.type === 'round') {
      if (ev.internal) return; // judge model calls are shown through the extension card
      ev.request.forEach((message, i) => {
        if (message.role === 'system') items.push({ kind: 'rules', text: message.content ?? '', key: `${key}.r${i}` });
        else if (message.role === 'user' && ev.round > 1 && message.content) items.push({ kind: 'user', text: message.content, key: `${key}.u${i}` });
      });
      items.push({ kind: 'round', round: ev.round, limit: ev.limit, usage: ev.response?.usage ?? null, status: ev.status, key: `${key}.round` });
      const response = ev.response;
      if (!response) return;
      if (response.reasoning?.trim()) items.push({ kind: 'reasoning', text: response.reasoning, key: `${key}.reason` });
      if (response.content?.trim()) items.push({ kind: 'text', text: response.content, key: `${key}.text` });
      for (const call of response.tool_calls) {
        if (call.name === 'request_extension') continue;
        const args = parseArgs(call.arguments);
        const raw = results.get(call.id);
        const result = raw === undefined ? null : stripRoundHint(raw);
        const { icon, summary } = describeTool(call.name, args);
        items.push({ kind: 'tool', id: call.id, name: call.name, args, rawArgs: call.arguments, result, icon, summary,
          error: result !== null && /^\s*Error/.test(result), round: ev.round, key: `${key}.t${call.id}` });
      }
    }
  });
  return items;
}
