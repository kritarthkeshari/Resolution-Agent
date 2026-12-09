// A single tool-call card in the resolution timeline.
// Author: Kritarth Keshari
import type { ToolName } from "../types";
import { TOOL_META } from "../icons";
import { JsonView, KvView } from "./DataViews";

interface Props {
  name: ToolName;
  input: Record<string, unknown>;
  result: Record<string, unknown>;
  isError: boolean;
  cached: boolean;
}

export default function ToolCard({ name, input, result, isError, cached }: Props) {
  const meta = TOOL_META[name];
  const { Icon } = meta;
  const isNotify = name === "notify_customer";

  return (
    <div className="row">
      <span className="node" style={{ borderColor: meta.color }}>
        <span className="node-core" style={{ background: meta.color, boxShadow: `0 0 8px ${meta.color}` }} />
      </span>
      <div className={"tool-card" + (isError ? " error" : "")}>
        <div className="tool-top">
          <div className="tool-ico" style={{ background: meta.color }}>
            <Icon size={16} />
          </div>
          <div className="tool-head-main">
            <span className="tool-name">{name}</span>
            <span className="tool-sub">{meta.sub}</span>
          </div>
          <div className="tool-flags">
            {isError ? (
              <span className="flag err">⚠ {String(result.error ?? "error")}</span>
            ) : (
              <>
                <span className="flag ok">✓ validated</span>
                {name === "process_refund" && <span className="flag ok">✓ money-safe</span>}
                {name === "initiate_exchange" && <span className="flag ok">✓ idempotent</span>}
                {cached && <span className="flag cache">⚡ cache hit</span>}
              </>
            )}
          </div>
        </div>

        {isNotify && !isError ? (
          <div className="tool-body">
            <div className="email-preview">
              <div className="io-label">Confirmation email</div>
              <div className="email-card">
                <div className="email-to">
                  <span className="lbl">TO</span>
                  <span className="addr">
                    {String(input.email ?? result.delivered_to ?? "")}
                  </span>
                </div>
                <div className="email-body">{String(input.message ?? "")}</div>
              </div>
            </div>
          </div>
        ) : (
          <div className="tool-body">
            <div>
              <div className="io-label">Input</div>
              <JsonView value={input} />
            </div>
            <div>
              <div className="io-label">{isError ? "Error" : "Result"}</div>
              {isError ? <JsonView value={result} /> : <KvView data={result} />}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
