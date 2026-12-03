# Next.js frontend: how it connects to the backend when deployed

**Status:** the Next.js app itself is *not written yet*. The build workspace has no access to the npm registry, so I could
not install, build or test Next.js there, and I will not hand you a large untested app. The current editor
(`backend/app/static/editor/`, plain JS) is tested and is served by the backend at `/editor/`. This page is the connection design
the Next.js app will use, and the backend side (CORS) is already implemented and tested.

## The backend is the API
Everything the editor does is plain JSON over HTTP: `/assets`, `/assets/{id}/file`, `/presets`, `/storyboards...`, `/renders`,
`/jobs`, `/jobs/{id}/video`, `/edits`, `/timelines/validate`, `/health`. A Next.js app only needs to call these.

## Two ways to connect (pick one)

**A. Same-origin proxy (recommended; no CORS, works with the password).** Browser talks only to Next.js; Next.js forwards `/api/*` to the backend.

`next.config.js`:
```js
module.exports = {
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${process.env.CLIPFORGE_API_URL}/:path*` }];
  },
};
```
Env var in the Next.js host (Vercel etc.): `CLIPFORGE_API_URL=https://your-backend.example.com`. In code, call `fetch("/api/presets")`.
Caveat: Vercel limits request body size and duration; large video uploads and long renders are better sent straight to the backend (option B for uploads only).

**B. Direct calls with CORS.** Next.js calls the backend URL (`NEXT_PUBLIC_API_URL=https://your-backend.example.com`). On the backend set:
```
CLIPFORGE_CORS_ORIGINS=https://your-app.vercel.app
```
(comma-separated exact origins; `*` allows all). Preflight requests are answered without the password. If you also use
`CLIPFORGE_BASIC_AUTH`, send the `Authorization: Basic ...` header yourself; browsers will not prompt cross-origin.

## Where each part runs
| Part | Where | Why |
|---|---|---|
| Backend (FastAPI, FFmpeg, SQLite, storage) | A container host with a persistent disk (Docker image in this repo): Render, Fly.io, a VPS | needs FFmpeg, long-running worker, files on disk |
| Next.js frontend | Vercel / Netlify / same VPS | static UI + rewrites |

Do not run the backend on serverless functions: renders take tens of seconds and need FFmpeg and local files.

## Backend settings for a public demo
`CLIPFORGE_BASIC_AUTH`, `CLIPFORGE_DAILY_AI_BUDGET_USD`, `CLIPFORGE_CORS_ORIGINS` (option B), plus `GEMINI_API_KEY` only if you want real AI.
Verify with `https://your-backend/health`.

## What I need from you to build the Next.js app
Run `npx create-next-app@latest clipforge-web --ts` on your machine, then send me any install/build errors as we go; I will write the
pages against the API above and you run `npm run dev` (with `CLIPFORGE_API_URL=http://127.0.0.1:8000`) to test.
