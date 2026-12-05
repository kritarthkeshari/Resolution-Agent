// Small presentational helpers: syntax-highlighted JSON + key/value result grid.
// Author: Kritarth Keshari

function escapeAngles(s: string): string {
  return s.replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" })[c] as string);
}

export function JsonView({ value }: { value: unknown }) {
  const json = JSON.stringify(value ?? {}, null, 2);
  const html = escapeAngles(json)
    .replace(/"([^"]+)":/g, '<span class="k">"$1"</span>:')
    .replace(/: "([^"]*)"/g, ': <span class="s">"$1"</span>')
    .replace(/: (true|false)/g, ': <span class="b">$1</span>')
    .replace(/: (-?\d+\.?\d*)/g, ': <span class="n">$1</span>');
  return <div className="io-box" dangerouslySetInnerHTML={{ __html: html }} />;
}

export function KvView({ data }: { data: Record<string, unknown> }) {
  return (
    <div className="kv">
      {Object.entries(data).map(([k, v]) => {
        let cls = "";
        let val: string;
        if (typeof v === "boolean") {
          cls = v ? "ok" : "no";
          val = v ? "yes" : "no";
        } else if (typeof v === "number") {
          cls = "num";
          val = String(v);
        } else {
          val = String(v);
        }
        return (
          <div className="kv-row" key={k}>
            <span className="kk">{k}</span>
            <span className={"vv " + cls}>{val}</span>
          </div>
        );
      })}
    </div>
  );
}
