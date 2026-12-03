# ClipForge web (Next.js frontend)

Talks to the Python backend only through a server-side proxy at `/api/*` (`app/api/[...path]/route.ts`).
The browser never sees the backend URL or password, and there is no CORS to configure.

## Install into your project
You created the project with `create-next-app` (TypeScript, Tailwind, App Router). Copy these into it (into `src/` if your project has one):
`app/`, `components/`, `lib/`. **Overwrite** the default `app/layout.tsx`, `app/page.tsx` and `app/globals.css`.
The design is plain CSS in `app/globals.css` (no Tailwind classes), so it works with any Tailwind version; the font is Instrument Sans via `next/font/google`, which needs internet during `npm run build`.
Copy `.env.local.example` to `.env.local`.

```powershell
cd clipforge-web
copy .env.local.example .env.local
npm run dev            # http://localhost:3000
```
In another terminal start the backend: `cd clipforge\backend; python -m app.serve`.

## Pages
| Route | What |
|---|---|
| `/` | Landing + the four industry presets |
| `/create` | Brief → storyboard editing (rewrite/reorder/add/delete scenes, AI-clip cost confirm) → Build timeline |
| `/editor` | Video workspace: media bin, viewer, inspector, time-proportional timeline with playhead (click the ruler to seek, Space, S to split, drag a clip's right edge to trim, drag clips to reorder), music/logo, AI command bar, Undo/Redo (Ctrl+Z), Preview, Render final, Download |
| `/guide` | "How to use" page: what ClipForge is, quick start, Library/Create/Editor, shortcuts, free vs AI, FAQ |
| `/library` | Upload (drag & drop) and browse media |
The header badge shows backend status: Demo mode (free) / Live AI / Degraded / Offline.

## Environment variables
**Next.js side** (`.env.local` locally; hosting dashboard when deployed). Both are server-only:
| Variable | Local value | Deployed value |
|---|---|---|
| `CLIPFORGE_API_URL` | `http://127.0.0.1:8000` | `https://your-backend.example.com` (no trailing path) |
| `CLIPFORGE_API_AUTH` | *(leave unset)* | `demo:password`, only if the backend has `CLIPFORGE_BASIC_AUTH` |

**Backend side** (`backend/.env` or the backend host's dashboard), for a public demo:
```
CLIPFORGE_BASIC_AUTH=demo:choose-a-password     # same value as CLIPFORGE_API_AUTH above
CLIPFORGE_DAILY_AI_BUDGET_USD=2
CLIPFORGE_HOST=0.0.0.0                          # (Docker sets this)
# optional real AI:
# GEMINI_API_KEY=...   CLIPFORGE_LLM=gemini   CLIPFORGE_PROVIDER=gemini
```
`CLIPFORGE_CORS_ORIGINS` is **not needed** with this proxy.

## Deploying
1. Backend: build the Docker image from the repo root and run it on a host with a persistent disk (Render, Fly.io, VPS). Check `https://backend/health`.
2. Frontend: deploy the Next.js project (Vercel or a Node host) and set `CLIPFORGE_API_URL` (+ `CLIPFORGE_API_AUTH`).
3. **Vercel limit:** serverless functions accept request bodies up to about 4.5 MB, so large photo/video uploads through the proxy will fail there. Either self-host Next.js (`npm run build && npm start`) next to the backend (e.g. a VPS or a second Render service), or keep uploads small for the demo.

## What is verified and what is not
Verified (in my workspace): I bundled the real pages with esbuild, stubbing only `next/link` and `next/navigation`, and ran them in Chromium against the live Python backend. The full flow worked with no console errors: landing, library, Create (brief, storyboard), Build timeline, Preview render, ruler seek, Split, Undo, trim handle, AI command. I looked at screenshots and fixed layout problems this way. The proxy route (`app/api/[...path]/route.ts`) was also run against the backend with a password.
**Not verified:** `next build` itself, type-checking against the real React and Next types, the Instrument Sans font (my screenshots used the system fallback font), and the proxy running inside Next. Run `npm run build` and send me the output if anything fails. The proxy assumes Next 15 or newer (`params` is a Promise).
