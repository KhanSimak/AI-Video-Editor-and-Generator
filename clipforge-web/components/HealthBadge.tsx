"use client";
import { useEffect, useState } from "react";
import { api, type Health } from "../lib/api";

export default function HealthBadge() {
  const [h, setH] = useState<Health | null>(null);
  const [down, setDown] = useState(false);
  useEffect(() => {
    let alive = true;
    const tick = () => api<Health>("GET", "/health").then((v) => { if (alive) { setH(v); setDown(false); } }).catch(() => alive && setDown(true));
    tick(); const id = setInterval(tick, 30000);
    return () => { alive = false; clearInterval(id); };
  }, []);
  const live = !!h && (h.video_provider.name !== "mock" || h.script_writer.name !== "mock");
  const tone = down ? "bad" : h?.status === "ok" ? "ok" : h ? "warn" : "";
  const text = down ? "Backend offline" : !h ? "Connecting" : h.status !== "ok" ? "Backend degraded" : live ? "Live AI" : "Demo mode, no AI cost";
  return <span className="health" title={h?.problems.join("\n") || ""}><i className={`dot ${tone}`} />{text}</span>;
}
