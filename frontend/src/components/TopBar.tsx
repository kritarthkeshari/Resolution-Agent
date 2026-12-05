// The top bar: brand, model pill, and the Demo / Live mode switch.
// Author: Kritarth Keshari

interface Props {
  model: string;
  liveAvailable: boolean;
  mode: string;
  onMode: (mode: string) => void;
}

export default function TopBar({ model, liveAvailable, mode, onMode }: Props) {
  return (
    <header className="topbar">
      <div className="brand">
        <div className="brand-mark" aria-hidden="true">
          <span className="orbit" />
          <span className="core" />
        </div>
        <div className="brand-text">
          <div className="brand-title">Resolution Console</div>
          <div className="brand-sub">Decision-Making Agent · autonomous order resolver</div>
        </div>
      </div>

      <div className="topbar-right">
        <div className="model-pill" title="Model powering the agent">
          <span className="dot" />
          <span className="mono">{model}</span>
        </div>
        <div className="mode-switch" role="group" aria-label="Resolution mode">
          <button
            type="button"
            className={"mode-btn" + (mode === "demo" ? " is-active" : "")}
            onClick={() => onMode("demo")}
          >
            Demo
          </button>
          <button
            type="button"
            className={
              "mode-btn" +
              (mode === "live" ? " is-active" : "") +
              (liveAvailable ? "" : " is-disabled")
            }
            onClick={() => onMode("live")}
            title={liveAvailable ? "Run the real LLM loop" : "Set ANTHROPIC_API_KEY to enable the real LLM loop"}
          >
            Live <span className="mode-sub">{liveAvailable ? "LLM" : "no key"}</span>
          </button>
        </div>
      </div>
    </header>
  );
}
