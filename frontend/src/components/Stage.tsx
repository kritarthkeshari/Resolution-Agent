// Right stage column: status header + the live resolution stream.
// Author: Kritarth Keshari
import { useEffect, useRef } from "react";
import type { ResolverState } from "../useResolver";
import { CheckCircle } from "../icons";
import Timeline from "./Timeline";
import Hero from "./Hero";

export default function Stage({ state }: { state: ResolverState }) {
  const streamRef = useRef<HTMLDivElement>(null);
  const { items, status, statusText, mode, turn, hero } = state;

  // keep the newest step in view as the stream grows
  useEffect(() => {
    const el = streamRef.current;
    if (el) requestAnimationFrame(() => (el.scrollTop = el.scrollHeight));
  }, [items, hero]);

  const dotClass =
    "status-dot " +
    (status === "running"
      ? "is-running"
      : status === "done"
        ? "is-done"
        : status === "error"
          ? "is-error"
          : "");

  const idle = status === "idle";

  return (
    <section className="panel stage">
      <div className="stage-head">
        <div className="stage-status">
          <span className={dotClass} />
          <span className="status-text">{statusText}</span>
        </div>
        <div className="stage-meta">
          <span className="meta-tag">{mode}</span>
          <span className="meta-sep">·</span>
          <span className="meta-tag">
            turn {turn.n} / {turn.max}
          </span>
        </div>
      </div>

      <div className="stream" ref={streamRef}>
        {idle ? (
          <div className="empty">
            <div className="empty-mark">
              <CheckCircle size={54} />
            </div>
            <h3>Ready to resolve</h3>
            <p>
              Pick a seeded order or write a complaint. Watch the agent reason, call its
              tools, and clear the guardrails — one step at a time.
            </p>
          </div>
        ) : (
          <>
            <Timeline items={items} />
            {hero && <Hero hero={hero} />}
          </>
        )}
      </div>
    </section>
  );
}
