"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, type Preset } from "../lib/api";

const STEPS = [
  ["Brief", "Pick an industry, describe the product, choose photos."],
  ["Storyboard", "Edit captions, order and length of every scene."],
  ["Timeline", "Trim, retime, add music and a logo."],
  ["Render", "Preview in seconds, export when it looks right."],
];

export default function Home() {
  const [presets, setPresets] = useState<Preset[]>([]);
  const [error, setError] = useState("");
  useEffect(() => { api<Preset[]>("GET", "/presets").then(setPresets).catch((e) => setError(e.message)); }, []);
  return (
    <div className="container">
      <section className="hero">
        <div>
          <h1>Make the video, then steer it by typing.</h1>
          <p>ClipForge turns a description and your photos into a storyboard and a finished video. Fine-tune it on a real timeline, or tell the editor what to change.</p>
          <div className="row">
            <Link href="/create" className="btn primary lg">Create a video</Link>
            <Link href="/guide" className="btn lg">How to use it</Link>
          </div>
        </div>
        <div className="demo" aria-hidden>
          <div className="demo-view"><div className="demo-frame"><div className="demo-cap">Open house, Saturday 11am</div></div></div>
          <div className="demo-tl">
            <div className="demo-track">
              <i style={{ left: "0%", width: "24%", background: "var(--clip-photo)" }} /><i style={{ left: "25%", width: "20%", background: "var(--clip-photo)" }} />
              <i style={{ left: "46%", width: "26%", background: "var(--clip-video)" }} /><i style={{ left: "73%", width: "27%", background: "var(--clip-photo)" }} />
            </div>
            <div className="demo-track" style={{ height: 14 }}><i style={{ left: "2%", width: "30%", background: "var(--bar-title)" }} /></div>
            <div className="demo-track" style={{ height: 14 }}><i style={{ left: "10%", width: "22%", background: "var(--bar-caption)" }} /><i style={{ left: "48%", width: "30%", background: "var(--bar-caption)" }} /></div>
            <div className="demo-ph" />
          </div>
        </div>
      </section>

      <section className="section">
        <h2>Starting points</h2>
        <p>Each industry sets the story structure, pace, format and caption style. You can change all of it afterwards.</p>
        {error && <div style={{ marginTop: 16 }}><p role="alert" className="alert">{error}</p></div>}
        <div className="table">
          {presets.map((p) => (
            <Link key={p.key} href={`/create?preset=${p.key}`} className="table-row">
              <b>{p.label}</b><span>{p.blurb}</span><span>{p.aspect_ratio} video, about {p.scene_s}s per scene</span>
            </Link>
          ))}
        </div>
      </section>

      <section className="section">
        <h2>How it works</h2>
        <p>Four steps from idea to export. <Link href="/guide" style={{ textDecoration: "underline" }}>Read the full guide</Link>.</p>
        <ol className="steps">
          {STEPS.map(([title, text], i) => <li key={title}><span className="n">{i + 1}</span><b>{title}</b><span>{text}</span></li>)}
        </ol>
      </section>
    </div>
  );
}
