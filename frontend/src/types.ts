// Shared types for the Resolution Console.
// Author: Kritarth Keshari

export type ToolName =
  | "lookup_order"
  | "check_inventory"
  | "initiate_exchange"
  | "request_return"
  | "process_refund"
  | "notify_customer";

export type Resolution = "exchange" | "refund" | "return" | "not_found" | "escalated";

// Why a session was handed to a human (see agent.py run_agent).
export type EscalationReason = "max_iterations" | "deadline" | "llm_unavailable";

export interface SeededOrder {
  id: string;
  customer: string;
  item: string;
  outcome: "exchange" | "refund" | "return" | "not_found";
  hint: string;
  text: string;
}

export interface Meta {
  model: string;
  max_iterations: number;
  live_available: boolean;
  orders: SeededOrder[];
}

// ---- streaming events from POST /api/resolve (one JSON object per line) ----
export type AgentEvent =
  | { type: "start"; mode: string; model: string }
  | { type: "notice"; text: string }
  | { type: "turn"; n: number; max: number }
  | {
      type: "tool";
      name: ToolName;
      input: Record<string, unknown>;
      result: Record<string, unknown>;
      is_error: boolean;
      cached?: boolean;
    }
  | {
      type: "final";
      resolution?: Resolution;
      text: string;
      details?: Record<string, unknown>;
    }
  | { type: "escalated"; max: number; reason?: EscalationReason; text?: string }
  | { type: "error"; message: string }
  | { type: "done" };

// ---- what the timeline actually renders ----
export type TimelineItem =
  | { kind: "customer"; id: number; text: string }
  | { kind: "turn"; id: number; n: number; max: number }
  | {
      kind: "tool";
      id: number;
      name: ToolName;
      input: Record<string, unknown>;
      result: Record<string, unknown>;
      isError: boolean;
      cached: boolean;
    }
  | { kind: "thinking"; id: number }
  | { kind: "banner"; id: number; variant: "notice" | "error"; text: string };

export type RunStatus = "idle" | "running" | "done" | "error";

export interface HeroState {
  resolution: Resolution;
  text: string;
  stats: { label: string; value: string }[];
}
