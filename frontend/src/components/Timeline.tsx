// Renders the ordered list of timeline items (customer, turns, tools, etc).
// Author: Kritarth Keshari
import type { TimelineItem } from "../types";
import { ChatIcon } from "../icons";
import ToolCard from "./ToolCard";

function CustomerRow({ text }: { text: string }) {
  return (
    <div className="row">
      <span className="node" style={{ borderColor: "#818cf8" }}>
        <span className="node-core" style={{ background: "#818cf8", boxShadow: "0 0 8px #818cf8" }} />
      </span>
      <div className="tool-card">
        <div className="tool-top">
          <div className="tool-ico" style={{ background: "linear-gradient(140deg,#c4b5fd,#818cf8)" }}>
            <ChatIcon size={16} />
          </div>
          <div className="tool-head-main">
            <span className="tool-name sans">Customer</span>
            <span className="tool-sub">incoming request</span>
          </div>
        </div>
        <div className="tool-body one-col">
          <div className="hero-text sm">{text}</div>
        </div>
      </div>
    </div>
  );
}

function TurnRow({ n, max }: { n: number; max: number }) {
  return (
    <div className="turn-row">
      <span className="turn-chip">
        <span className="n">{n}</span>
        model invocation · {n} / {max}
      </span>
    </div>
  );
}

function Thinking() {
  return (
    <div className="row thinking">
      <div className="bar" />
      <div className="bar" />
    </div>
  );
}

function Banner({ variant, text }: { variant: "notice" | "error"; text: string }) {
  return (
    <div className={"row banner " + variant}>
      <div className="banner-inner">{text}</div>
    </div>
  );
}

export default function Timeline({ items }: { items: TimelineItem[] }) {
  return (
    <div className="timeline">
      {items.map((it) => {
        switch (it.kind) {
          case "customer":
            return <CustomerRow key={it.id} text={it.text} />;
          case "turn":
            return <TurnRow key={it.id} n={it.n} max={it.max} />;
          case "tool":
            return (
              <ToolCard
                key={it.id}
                name={it.name}
                input={it.input}
                result={it.result}
                isError={it.isError}
                cached={it.cached}
              />
            );
          case "thinking":
            return <Thinking key={it.id} />;
          case "banner":
            return <Banner key={it.id} variant={it.variant} text={it.text} />;
        }
      })}
    </div>
  );
}
