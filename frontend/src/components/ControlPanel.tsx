// Left control column: composer, seeded orders, toolchain legend, guardrails.
// Author: Kritarth Keshari
import type React from "react";
import { useState } from "react";
import type { SeededOrder } from "../types";
import { ArrowIcon } from "../icons";

const EMOJI: Record<string, string> = {
  "ORD-1001": "👕",
  "ORD-1002": "🎧",
  "ORD-1003": "☕",
  "ORD-9999": "❓",
};

const LEGEND = [
  { tool: "lookup_order", note: "read order" },
  { tool: "check_inventory", note: "read stock" },
  { tool: "initiate_exchange", note: "writes exchange" },
  { tool: "request_return", note: "opens return" },
  { tool: "process_refund", note: "moves money" },
  { tool: "notify_customer", note: "sends email" },
];

const GUARDRAILS = [
  "Arg validation",
  "Refund money-safety",
  "Exchange idempotency",
  "Whitelist dispatch",
  "5-turn ceiling",
  "Timeouts + deadline",
  "Model fallback",
  "Rate limiting",
  "Payload pruning",
  "Redis TTL cache",
];

interface Props {
  orders: SeededOrder[];
  running: boolean;
  onResolve: (message: string) => void;
}

export default function ControlPanel({ orders, running, onResolve }: Props) {
  const [message, setMessage] = useState("");

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    const msg = message.trim();
    if (msg && !running) onResolve(msg);
  };

  const pick = (o: SeededOrder) => {
    setMessage(o.text);
    if (!running) onResolve(o.text);
  };

  return (
    <section className="panel control">
      <div className="panel-head">
        <h2>New resolution</h2>
        <span className="muted">Describe the customer's issue</span>
      </div>

      <form className="composer" onSubmit={submit} autoComplete="off">
        <textarea
          className="field"
          rows={4}
          spellCheck={false}
          placeholder="e.g. Hi, my order ORD-1001 arrived damaged and I'd like it sorted out."
          value={message}
          onChange={(e) => setMessage(e.target.value)}
        />
        <button className="resolve-btn" type="submit" disabled={running}>
          <span className="btn-label">{running ? "Resolving…" : "Resolve"}</span>
          {!running && (
            <span className="btn-icon">
              <ArrowIcon size={18} />
            </span>
          )}
        </button>
      </form>

      <div className="block">
        <div className="block-head">
          <span className="block-title">Try a seeded order</span>
          <span className="muted tiny">each exercises a different branch</span>
        </div>
        <div className="samples">
          {orders.map((o) => (
            <button key={o.id} type="button" className="sample" onClick={() => pick(o)}>
              <span className="sample-badge">{EMOJI[o.id] ?? "📦"}</span>
              <span className="sample-main">
                <span className="sample-id">{o.id}</span>
                <span className="sample-meta">
                  {o.item} · {o.hint}
                </span>
              </span>
              <span className={"sample-out out-" + o.outcome}>{o.outcome.replace("_", " ")}</span>
            </button>
          ))}
        </div>
      </div>

      <div className="block">
        <div className="block-head">
          <span className="block-title">Toolchain</span>
          <span className="muted tiny">the only actions the agent can take</span>
        </div>
        <ul className="legend">
          {LEGEND.map((l) => (
            <li key={l.tool} data-tool={l.tool}>
              <span className="swatch" />
              {l.tool}
              <span className="legend-note">{l.note}</span>
            </li>
          ))}
        </ul>
      </div>

      <div className="block">
        <div className="block-head">
          <span className="block-title">Active guardrails</span>
        </div>
        <div className="chips">
          {GUARDRAILS.map((g) => (
            <span className="chip" key={g}>
              <span className="chip-dot" />
              {g}
            </span>
          ))}
        </div>
      </div>
    </section>
  );
}
