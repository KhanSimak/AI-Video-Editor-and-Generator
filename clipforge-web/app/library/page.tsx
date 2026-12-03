"use client";
import { useRef, useState } from "react";
import { assetUrl, uploadAsset } from "../../lib/api";
import { fmt } from "../../lib/timeline";
import { useAssets } from "../../lib/useAssets";
import { Button, ErrorNote } from "../../components/ui";

export default function Library() {
  const { assets, error, loading, reload } = useAssets();
  const [msg, setMsg] = useState(""); const [err, setErr] = useState(""); const [over, setOver] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  async function upload(files: FileList | File[]) {
    const problems: string[] = [];
    for (const f of Array.from(files)) {
      setMsg(`Uploading ${f.name}`);
      try { await uploadAsset(f); } catch (e) { problems.push(`${f.name}: ${(e as Error).message}`); }
    }
    setMsg(""); setErr(problems.join("\n")); reload();
  }
  return (
    <div className="container stack">
      <div className="page-head" style={{ marginBottom: 0 }}>
        <h1>Library</h1><span className="muted">{assets.length} files</span>
        <span className="grow" />
        <Button variant="primary" onClick={() => input.current?.click()}>Upload files</Button>
        <input ref={input} type="file" multiple hidden accept=".jpg,.jpeg,.png,.webp,.mp4,.mov,.webm,.mkv,.mp3,.wav,.m4a,.aac,.ogg"
          onChange={(e) => { if (e.target.files) upload(e.target.files); e.target.value = ""; }} />
      </div>
      <div className={`drop${over ? " over" : ""}`} onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); upload(e.dataTransfer.files); }}>
        {msg || "Drop pictures, videos or music here"}
      </div>
      <ErrorNote>{err || error}</ErrorNote>
      {loading ? <p className="muted">Loading</p> : assets.length === 0 ? <p className="muted">Nothing here yet. Upload photos to start a video.</p> : (
        <div className="tiles">
          {assets.map((a) => (
            <div key={a.id}>
              <div className="tile-media">
                {a.meta.media === "image" /* eslint-disable-next-line @next/next/no-img-element */ ? <img src={assetUrl(a.id)} alt={a.meta.name} loading="lazy" />
                  : a.meta.media === "video" ? <video src={assetUrl(a.id) + "#t=0.1"} muted preload="metadata" />
                  : <span>Audio</span>}
              </div>
              <div className="tile-name" title={a.meta.name}>{a.meta.name}</div>
              <div className="tile-meta">{[a.meta.media, a.meta.width ? `${a.meta.width}×${a.meta.height}` : "", a.duration_s ? fmt(a.duration_s) : ""].filter(Boolean).join(", ")}</div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
