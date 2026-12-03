// Server-side proxy: the browser only talks to Next.js (/api/*); this forwards to the Python backend.
// Benefits: no CORS, and the backend password (CLIPFORGE_API_AUTH) stays on the server, never in the browser.
import { NextRequest } from "next/server";

const BASE = (process.env.CLIPFORGE_API_URL ?? "http://127.0.0.1:8000").replace(/\/$/, "");
const AUTH = process.env.CLIPFORGE_API_AUTH; // "user:password" if the backend has CLIPFORGE_BASIC_AUTH

type Ctx = { params: Promise<{ path: string[] }> };

async function proxy(req: NextRequest, ctx: Ctx): Promise<Response> {
  const { path } = await ctx.params;
  const url = `${BASE}/${path.join("/")}${req.nextUrl.search}`;
  const headers = new Headers();
  for (const name of ["content-type", "accept", "range"]) {
    const v = req.headers.get(name);
    if (v) headers.set(name, v);
  }
  if (AUTH) headers.set("authorization", "Basic " + Buffer.from(AUTH).toString("base64"));
  const hasBody = req.method !== "GET" && req.method !== "HEAD";
  // Buffer the body so the backend receives a normal Content-Length (a streamed body would be sent chunked).
  const body = hasBody ? await req.arrayBuffer() : undefined;
  try {
    const upstream = await fetch(url, {
      method: req.method,
      headers,
      body,
      redirect: "manual",
      cache: "no-store",
    } as RequestInit);
    const out = new Headers();
    for (const name of ["content-type", "content-length", "content-range", "accept-ranges", "content-disposition"]) {
      const v = upstream.headers.get(name);
      if (v) out.set(name, v);
    }
    return new Response(upstream.body, { status: upstream.status, headers: out });
  } catch {
    return Response.json({ detail: `Cannot reach the ClipForge backend at ${BASE}. Is it running?` }, { status: 502 });
  }
}

export { proxy as GET, proxy as POST, proxy as PATCH, proxy as DELETE };
