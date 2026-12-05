// Resolution Console — app shell. Loads meta, owns mode, drives the resolver.
// Author: Kritarth Keshari
import { useEffect, useState } from "react";
import type { Meta } from "./types";
import { useResolver } from "./useResolver";
import TopBar from "./components/TopBar";
import ControlPanel from "./components/ControlPanel";
import Stage from "./components/Stage";

export default function App() {
  const [meta, setMeta] = useState<Meta | null>(null);
  const [mode, setMode] = useState("demo");
  const { state, resolve } = useResolver();

  useEffect(() => {
    fetch("/api/meta")
      .then((r) => r.json())
      .then((m: Meta) => setMeta(m))
      .catch((e) => console.error("meta load failed", e));
  }, []);

  const liveAvailable = meta?.live_available ?? false;
  const model = meta?.model ?? "claude-haiku-5-5";
  const orders = meta?.orders ?? [];

  return (
    <>
      <div className="bg">
        <div className="blob blob-a" />
        <div className="blob blob-b" />
        <div className="blob blob-c" />
        <div className="grid-lines" />
        <div className="grain" />
      </div>

      <TopBar model={model} liveAvailable={liveAvailable} mode={mode} onMode={setMode} />

      <main className="layout">
        <ControlPanel
          orders={orders}
          running={state.status === "running"}
          onResolve={(msg) => resolve(msg, mode)}
        />
        <Stage state={state} />
      </main>
    </>
  );
}
