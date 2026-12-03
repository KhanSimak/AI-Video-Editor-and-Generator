# ClipForge — case study

**Problem.** Agencies and small businesses need product, listing and social videos fast, but AI video models are
costly, short (seconds) and hard to control.

**Solution.** A studio on one engine: describe a product and add photos, get an editable storyboard, then a video.
Free FFmpeg "Standard mode" turns photos into polished motion video; "AI mode" generates a clip per scene with a
provider, showing the cost first. Typed commands edit the video through a fixed, validated set of 14 operations with Undo.

**Design decisions.**
- Provider adapters (mock, Gemini) so a new model is one file; costs recorded per job.
- One Timeline JSON as the single source of truth; the AI can only emit validated operations, applied atomically, so it cannot corrupt a project.
- Mock providers make the whole product testable offline for free.
- Hosting safeguards: shared password, daily AI spend cap, `/health` self-check.

**Verified.** 220+ automated tests (renders checked by pixels, audio levels, lengths; browser tests drive real Chromium);
a 66-second 720p sample renders in about 37 s at $0; the create-flow, render and edit-command path ran end to end against the
running server with mock providers.

**Not yet verified.** Live Gemini text/video calls and pricing; FastAPI routing and Docker image in a real environment.

**Next.** Voice-over/captions, Kling adapter, accounts and Postgres/S3 if a client needs multi-user hosting.
