import Link from "next/link";
import type { Metadata } from "next";

export const metadata: Metadata = { title: "How to use ClipForge" };

const SHORTCUTS: [string, string][] = [
  ["Space", "Play or pause the preview"], ["S", "Split the clip at the playhead"], ["Left / Right arrow", "Move the playhead 0.1 s (hold Shift for 1 s)"],
  ["Home", "Jump to the start"], ["Delete", "Remove the selected clip, title or caption"], ["Ctrl+Z / Ctrl+Shift+Z", "Undo / redo"],
];
const COMMANDS = ["Make the intro shorter", "Make clip 2 longer by 2 seconds", "Swap clips 1 and 3", 'Add a title "Summer Sale" at the start', "Use dissolve transitions", "Add zoom to all photos", "Make it vertical", "Lower the music", "Remove the logo"];
const FAQ: [string, string][] = [
  ["Do I need an AI key to try it?", "No. Without a key, ClipForge runs in demo mode: the script is written from a template and your photos are animated by the editor, all free. A key adds a real AI writer and, optionally, AI video clips."],
  ["What does it cost?", "Animating your photos is free. AI video clips cost money per second of video; ClipForge shows an estimate and asks you to confirm before it spends anything."],
  ["Why does it say “Preview is out of date”?", "The preview is a real render of your timeline. After you change something, press Preview again to see the new version."],
  ["Can I undo a mistake or an AI edit?", "Yes. Undo and Redo cover every change, including changes made by typing a command. Each AI edit also lists exactly what it changed."],
  ["How long can a video be?", "Up to 3 minutes."],
];

export default function Guide() {
  return (
    <div className="container guide">
      <header className="guide-head">
        <h1>How to use ClipForge</h1>
        <p>ClipForge turns a description and your photos into a finished video. It writes a storyboard, builds the video, and gives you a timeline editor to fine-tune it. You can also change the video by typing what you want, such as “make the intro shorter”.</p>
      </header>

      <div className="guide-grid">
        <nav className="guide-toc" aria-label="On this page">
          <a href="#quick">Quick start</a><a href="#library">Library</a><a href="#create">Create</a><a href="#editor">Editor</a><a href="#modes">Free or AI clips</a><a href="#faq">Questions</a>
        </nav>

        <div className="guide-body">
          <section id="quick">
            <h2>Quick start</h2>
            <ol className="guide-steps">
              <li><b>Add photos.</b> Open <Link href="/library">Library</Link> and upload pictures of your product or property.</li>
              <li><b>Describe the video.</b> Open <Link href="/create">Create</Link>, pick an industry, write one or two sentences, and choose your photos.</li>
              <li><b>Edit the storyboard.</b> Change captions, order and length, then press Build timeline.</li>
              <li><b>Preview and refine.</b> In the <Link href="/editor">Editor</Link>, press Preview. Adjust on the timeline or type what to change.</li>
              <li><b>Export.</b> Press Render final, then Download.</li>
            </ol>
          </section>

          <section id="library">
            <h2>Library: your media</h2>
            <p>Everything you upload lives here and is available in Create and the Editor. It accepts pictures (JPG, PNG, WebP), videos (MP4, MOV, WebM) and music (MP3, WAV, M4A).</p>
            <ul>
              <li>Drag files onto the dashed area, or press Upload files.</li>
              <li>Use sharp, landscape photos where you can. The video is only as good as the pictures you give it.</li>
              <li>Add a logo image here too, then pick it in the Editor.</li>
            </ul>
          </section>

          <section id="create">
            <h2>Create: from a description to a storyboard</h2>
            <p>Use this when you are starting a new video.</p>
            <ol className="guide-steps">
              <li><b>Pick an industry.</b> Real estate, E-commerce, Social media or Marketing. Each one sets the story structure, pace, video shape and caption style.</li>
              <li><b>Describe it.</b> For example: “Sunny 3-bedroom villa with a private pool, 5 minutes from the beach.”</li>
              <li><b>Choose photos.</b> Click a photo to include or exclude it. Leave the length blank to let ClipForge decide.</li>
              <li><b>Write storyboard.</b> You get a list of scenes, each with a caption and a picture.</li>
              <li><b>Edit the scenes.</b> Change the caption, rewrite one scene (add a hint if you like), move scenes up or down, insert or delete scenes, and set how long each lasts.</li>
              <li><b>Build timeline.</b> This opens the Editor with your video ready to preview.</li>
            </ol>
          </section>

          <section id="editor">
            <h2>Editor: fine-tune the video</h2>
            <p>The Editor has the media on the left, the video in the middle, settings on the right and the timeline along the bottom.</p>
            <h3>Preview and export</h3>
            <p>Preview is a fast, lower-quality render. Render final makes the full-quality video and shows a Download button.</p>
            <h3>The timeline</h3>
            <ul>
              <li>Click a clip to edit its length, motion, fit and transition on the right.</li>
              <li>Drag a clip to reorder it. Drag its right edge to make it shorter or longer.</li>
              <li>Click the ruler to move the red playhead, then press Split to cut a clip in two.</li>
              <li>Add titles and captions, then set when they appear. Choose music and a logo under Project (click empty space to see it).</li>
            </ul>
            <h3>Tell the editor what to change</h3>
            <p>Type a request under the video and press Apply. The editor lists exactly what it changed, and Undo reverses it. Try:</p>
            <div className="guide-chips">{COMMANDS.map((c) => <span key={c}>{c}</span>)}</div>
            <p>You can combine requests: “make the intro shorter and add a caption ‘Call now’ at the end”.</p>
            <h3>Keyboard shortcuts</h3>
            <dl className="guide-keys">{SHORTCUTS.map(([k, d]) => <div key={k}><dt>{k}</dt><dd>{d}</dd></div>)}</dl>
          </section>

          <section id="modes">
            <h2>Free or AI clips</h2>
            <p>When you create a video you choose how it is made.</p>
            <div className="guide-compare">
              <div><b>Animate my photos</b><span>Free. Your photos get slow zoom and pan, transitions, captions and music. Best when you already have good photos.</span></div>
              <div><b>Generate AI video clips</b><span>Costs money per second. An AI model makes a video clip for each scene, starting from your photo if you chose one. ClipForge shows an estimated cost and asks before it spends anything.</span></div>
            </div>
          </section>

          <section id="faq">
            <h2>Questions</h2>
            <dl className="guide-faq">{FAQ.map(([q, a]) => <div key={q}><dt>{q}</dt><dd>{a}</dd></div>)}</dl>
            <p className="guide-cta"><Link href="/create" className="btn primary lg">Create a video</Link></p>
          </section>
        </div>
      </div>
    </div>
  );
}
