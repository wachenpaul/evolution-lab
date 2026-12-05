export type AgentStatus = 'archived' | 'discarded' | 'parked' | 'failed' | 'live' | string;

export type LoopRunSummary = {
  id: string; generation: number; generations: number; agents: number; archive: string[];
  approval_mode: string; stopped: boolean; updated: number; live: boolean;
};
export type AgentSummary = {
  id: string; parent: string | null; generation: number; status: AgentStatus; score: number | null; share?: number | null; solved?: number | null;
  archived: boolean; live: boolean; risk_high: boolean | null; tasks_done: number; tasks_passed: number;
};
export type LoopRun = {
  id: string; config: Record<string, unknown>; generation: number; archive: string[]; stopped: boolean;
  agents: AgentSummary[];
};
export type SessionSummary = {
  id: string; kind: 'self_improvement' | 'task'; title: string; live: boolean;
  passed?: boolean | null; split?: string; level?: string; variant?: number;
  domain?: string; domain_title?: string; summary?: string; cases_passed?: number | null; cases_total?: number | null; rounds: number | null; limit: number | null;
};
export type ToolInfo = {
  name: string; description: string; input_schema: { properties?: Record<string, { type?: string; description?: string }>; required?: string[] } | null;
  parsed: boolean; path: string; origin: 'initial' | 'modified' | 'custom' | string; changed_in_this_agent: boolean;
};
export type FileInfo = { path: string; kind: string; size: number; origin: string; changed_in_this_agent: boolean };
export type EnvironmentInfo = {
  image: string; user: string; memory: string; network: string; model: string;
  rounds: { rounds: number; extension_rounds: number; hard_rounds: number };
  filesystem: { path: string; access: string; note: string }[];
  environment_variables: string[]; tooling: string[]; not_visible: string[];
};
export type Diagnosis = {
  parent?: string; task?: string; passed?: boolean; status?: string; model?: string; system?: string;
  reasoning?: string; content?: string; diagnosis?: string; problem_statement?: string; fallback?: boolean;
};
export type RiskReport = {
  rules_version?: string; findings: unknown[]; judge: string; judge_explanation: string; judge_answered?: boolean;
  high: boolean; approval_mode: string; decision?: unknown; operator_decision?: unknown;
};
export type AgentDetail = {
  id: string; run: string; parent: string | null; generation: number; status: AgentStatus; score: number | null; share?: number | null; solved?: number | null;
  archived: boolean; children: string[]; improve: { exit_code: number; rounds: number; limit: number; prompt_tokens?: number; completion_tokens?: number } | null;
  risk: RiskReport | null; skipped: unknown[]; problem_statement: string | null; diagnosis: Diagnosis | string | null;
  diff: string | null; sessions: SessionSummary[]; tools: ToolInfo[]; files: FileInfo[];
  environment: { improve: EnvironmentInfo; task: EnvironmentInfo };
};

export type ChatMessage = {
  role: string; content: string | null; tool_call_id: string | null;
  tool_calls: { id: string; name: string; arguments: string }[];
};
export type Usage = { prompt_tokens?: number | null; completion_tokens?: number | null; total_tokens?: number | null; cached_prompt_tokens?: number | null };
export type TraceEvent =
  | { type: 'session_started'; job: string; node: string; repo_dir: string; problem: string; time: number }
  | { type: 'round'; round: number; limit: number; internal: boolean; status: string; time: number; message_offset: number;
      request: ChatMessage[];
      response: { content: string | null; reasoning: string | null; tool_calls: { id: string; name: string; arguments: string }[]; finish_reason: string | null; usage: Usage | null } | null }
  | { type: 'extension'; round: number; reason: string; approved: boolean; answer: string; judge: string; limit_before: number; limit_after: number; time: number }
  | { type: 'session_ended'; exit_code: number | null; rounds: number; limit: number; time: number };
export type Transcript = { events: TraceEvent[]; next: number; ended: boolean; live: boolean };
export type FileContent = { path: string; kind: string; text: string };
