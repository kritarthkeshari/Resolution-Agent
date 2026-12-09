// useResolver — runs a resolution and exposes the live event stream as React state.
// Author: Kritarth Keshari
//
// POSTs to /api/resolve and reads the newline-delimited JSON (NDJSON) body as it
// streams in, translating each agent event into timeline items, a running status,
// the turn counter, and the final resolution hero.

import { useCallback, useRef, useState } from "react";
import type {
  AgentEvent,
  EscalationReason,
  HeroState,
  Resolution,
  RunStatus,
  TimelineItem,
} from "./types";

let _id = 0;
const nextId = () => ++_id;

// One id per browser tab, sent as X-Session-ID so the server's logs can follow a
// single user across many requests. Kept in sessionStorage (survives reloads,
// not shared between tabs); falls back to a per-page id if storage is blocked.
function makeId(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return crypto.randomUUID().replace(/-/g, "");
  }
  return Array.from({ length: 32 }, () => Math.floor(Math.random() * 16).toString(16)).join("");
}

let _sessionId: string | null = null;
function getSessionId(): string {
  if (_sessionId) return _sessionId;
  try {
    _sessionId = sessionStorage.getItem("resolution.session_id");
    if (!_sessionId) {
      _sessionId = makeId();
      sessionStorage.setItem("resolution.session_id", _sessionId);
    }
  } catch {
    _sessionId = _sessionId ?? makeId();
  }
  return _sessionId;
}

const RES_LABEL: Record<Resolution, string> = {
  exchange: "Exchange confirmed",
  refund: "Refund issued",
  return: "Return opened",
  not_found: "Order not found",
  escalated: "Escalated",
};

// Fallback copy for escalations from servers that don't send their own text.
const ESCALATION_TEXT: Record<EscalationReason, (max: number) => string> = {
  max_iterations: (max) =>
    `The agent reached its ${max}-turn safety ceiling without resolving the request, so the session was halted and flagged for a human specialist.`,
  deadline: () =>
    "The resolution ran out of its time budget, so the session was halted and flagged for a human specialist.",
  llm_unavailable: () =>
    "The AI service could not be reached, so the session was handed to a human specialist instead of guessing.",
};

export interface ResolverState {
  items: TimelineItem[];
  status: RunStatus;
  statusText: string;
  mode: string;
  turn: { n: number; max: number };
  hero: HeroState | null;
}

export function useResolver() {
  const [state, setState] = useState<ResolverState>({
    items: [],
    status: "idle",
    statusText: "Idle",
    mode: "demo",
    turn: { n: 0, max: 5 },
    hero: null,
  });

  // accumulated tool results, used to assemble the hero stats
  const acc = useRef<{
    lookup?: Record<string, unknown>;
    refund?: Record<string, unknown>;
    notify?: Record<string, unknown>;
  }>({});
  const terminal = useRef(false);

  const patch = (p: Partial<ResolverState>) => setState((s) => ({ ...s, ...p }));

  const resolve = useCallback(async (message: string, mode: string) => {
    _id = 0;
    acc.current = {};
    terminal.current = false;

    setState({
      items: [
        { kind: "customer", id: nextId(), text: message },
        { kind: "thinking", id: nextId() },
      ],
      status: "running",
      statusText: "Resolving…",
      mode,
      turn: { n: 0, max: 5 },
      hero: null,
    });

    // helper: drop the trailing thinking row, optionally append rows, re-add thinking
    const withRows = (
      prev: TimelineItem[],
      rows: TimelineItem[],
      keepThinking: boolean,
    ): TimelineItem[] => {
      const base = prev.filter((i) => i.kind !== "thinking");
      const next = [...base, ...rows];
      if (keepThinking) next.push({ kind: "thinking", id: nextId() });
      return next;
    };

    const buildHero = (
      resolution: Resolution,
      text: string,
      details?: Record<string, unknown>,
    ): HeroState => {
      const lk = { ...(acc.current.lookup || {}), ...(details || {}) } as Record<
        string,
        unknown
      >;
      const rf = acc.current.refund || {};
      const nt = acc.current.notify || {};
      const str = (v: unknown, fallback = "—") =>
        v === undefined || v === null || v === "" ? fallback : String(v);
      const stats: { label: string; value: string }[] = [];
      if (resolution === "exchange") {
        stats.push(
          { label: "Customer", value: str(lk.customer_name) },
          { label: "Item", value: str(lk.item_name) },
          { label: "Reference", value: str(details?.exchange_reference) },
          {
            label: "Email sent",
            value: str(nt.delivered_to ?? lk.customer_email),
          },
        );
      } else if (resolution === "return") {
        stats.push(
          { label: "Customer", value: str(lk.customer_name) },
          { label: "Item", value: str(lk.item_name) },
          { label: "Return ref", value: str(details?.return_reference) },
          {
            label: "Email sent",
            value: str(nt.delivered_to ?? lk.customer_email),
          },
        );
      } else if (resolution === "refund") {
        const amt = (details?.amount ?? lk.amount) as number | undefined;
        stats.push(
          {
            label: "Refunded",
            value: amt != null ? "$" + Number(amt).toFixed(2) : "—",
          },
          {
            label: "Reference",
            value: str(details?.refund_reference ?? rf.refund_reference),
          },
          { label: "Order", value: str(lk.order_id ?? details?.order_id) },
          {
            label: "Email sent",
            value: str(nt.delivered_to ?? lk.customer_email),
          },
        );
      }
      return { resolution, text, stats };
    };

    const handle = (ev: AgentEvent) => {
      switch (ev.type) {
        case "start":
          patch({ mode: ev.mode });
          break;
        case "notice":
          setState((s) => ({
            ...s,
            items: withRows(
              s.items,
              [{ kind: "banner", id: nextId(), variant: "notice", text: ev.text }],
              true,
            ),
          }));
          break;
        case "turn":
          patch({ turn: { n: ev.n, max: ev.max } });
          break;
        case "tool":
          if (ev.name === "lookup_order" && !ev.is_error) acc.current.lookup = ev.result;
          if (ev.name === "process_refund" && !ev.is_error) acc.current.refund = ev.result;
          if (ev.name === "notify_customer" && !ev.is_error)
            acc.current.notify = { ...ev.result, message: ev.input?.message };
          setState((s) => ({
            ...s,
            items: withRows(
              s.items,
              [
                {
                  kind: "tool",
                  id: nextId(),
                  name: ev.name,
                  input: ev.input,
                  result: ev.result,
                  isError: ev.is_error,
                  cached: !!ev.cached,
                },
              ],
              true,
            ),
          }));
          break;
        case "final": {
          terminal.current = true;
          const res = ev.resolution || inferResolution(acc.current);
          setState((s) => ({
            ...s,
            items: s.items.filter((i) => i.kind !== "thinking"),
            status: "done",
            statusText: RES_LABEL[res],
            hero: buildHero(res, ev.text, ev.details),
          }));
          break;
        }
        case "escalated":
          terminal.current = true;
          setState((s) => ({
            ...s,
            items: s.items.filter((i) => i.kind !== "thinking"),
            status: "error",
            statusText: "Escalated",
            hero: {
              resolution: "escalated",
              text: ev.text ?? ESCALATION_TEXT[ev.reason ?? "max_iterations"](ev.max),
              stats: [],
            },
          }));
          break;
        case "error":
          terminal.current = true;
          setState((s) => ({
            ...s,
            items: withRows(
              s.items,
              [{ kind: "banner", id: nextId(), variant: "error", text: ev.message }],
              false,
            ),
            status: "error",
            statusText: "Error",
          }));
          break;
        case "done":
          break;
      }
    };

    try {
      const res = await fetch("/api/resolve", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Session-ID": getSessionId(),
        },
        body: JSON.stringify({ message, mode }),
      });
      // Non-streaming failures (429 rate limit, 422 validation) come back as a
      // single JSON object, not NDJSON — surface their message as an error.
      if (!res.ok) {
        let msg = `Request failed (HTTP ${res.status})`;
        try {
          const body = (await res.json()) as { message?: string; error?: string };
          msg = body.message ?? body.error ?? msg;
        } catch {
          /* keep the generic message */
        }
        // The request id lets a support engineer find this exact request in the logs.
        const rid = res.headers.get("X-Request-ID");
        if (rid) msg += ` (request id: ${rid})`;
        handle({ type: "error", message: msg });
        return;
      }
      if (!res.body) throw new Error("no response stream");
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        const lines = buf.split("\n");
        buf = lines.pop() ?? "";
        for (const line of lines) {
          if (!line.trim()) continue;
          try {
            handle(JSON.parse(line) as AgentEvent);
          } catch {
            /* ignore partial / malformed line */
          }
        }
      }
    } catch (err) {
      handle({ type: "error", message: "Connection error: " + (err as Error).message });
    }

    // stream ended: tidy up any lingering thinking row and settle the status
    setState((s) => ({
      ...s,
      items: s.items.filter((i) => i.kind !== "thinking"),
      status: terminal.current ? s.status : "done",
      statusText: terminal.current ? s.statusText : "Done",
    }));
  }, []);

  return { state, resolve };
}

function inferResolution(acc: {
  lookup?: unknown;
  refund?: unknown;
  notify?: unknown;
}): Resolution {
  if (acc.refund) return "refund";
  if (acc.notify && !acc.refund) return "exchange";
  if (!acc.lookup) return "not_found";
  return "exchange";
}
