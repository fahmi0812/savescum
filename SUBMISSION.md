# SAVESCUM — Fly.io Hacksgiving 2026 Submission Packet

**Deadline:** Sunday, Nov 29, 2026 at 23:59 PST (Monday, Nov 30, 2026 at 14:59 WIB)  
**Target Tracks:** Grand Prize / Weird Uncle / Wildcard (*"Edge of Tomorrow"* Save-State Ops Agent)  
**Submission Form:** https://docs.google.com/forms/d/e/1FAIpQLSfZ_xearoDOSRXI3VjAbM4BJlObUdxSFO0SDwyZ8G6M2lapRQ/viewform

---

## 1. Ready-to-Copy Submission Form Fields

### Google Form Answers (10 Official Fields)
1. **Your name:** `(isi nama lengkap)`
2. **Email address:** `fahmihackthon@gmail.com`
3. **Fly.io account email:** `fahmiharun0812@gmail.com`
4. **Agent name:** `SAVESCUM`
5. **What does your agent do?:** `SAVESCUM turns a single persistent Fly.io Sprite into an Edge-of-Tomorrow save-state ops agent: it snapshots whole-disk ext4 (SLOT 1) before risky runs, writes failure vectors and a "Letter From My Dead Self" outside the rollback boundary when a script fails, rewinds the entire Linux filesystem in place, and avoids repeating past deaths across timelines.`
6. **Which Sprites connector(s) did you use?:** `Pinecone, GitHub (plus pluggable TypeSafeAI & Box gateway adapters)`
7. **Link to your code:** `https://github.com/fahmi0812/savescum`
8. **Link to your demo:** `https://savescum-b64ag.sprites.app`
9. **Link to your X/Bluesky/LinkedIn/Reddit post tagging `@flydotio`:** `(isi setelah post X dipublikasikan)`
10. **Anything else judges should know:** `Zero API keys on disk or os.environ (verified via GET /api/security/zero-secret = 0 hits and POST /api/security/probe-403), real ext4 sprite-env checkpoint restore verified by 4 Rollback Proofs (row/route integrity, sentinel cleared, out-of-workspace state restored, service_boot_id rotated), and a narrated 1080p60 demo video in demo-out/dark/full-tour.mp4.`

### Project Name
`SAVESCUM — Save-State Ops Agent`

### Tagline (One-Liner)
`An AI ops agent on a single Fly.io Sprite that checkpoints its entire Linux disk before risky runs, dies on real traps, rewinds ext4 in place, and recalls past deaths from outside the rollback boundary.`

### Architecture Summary
SAVESCUM splits an autonomous ops agent across two sides of a **hardware rollback boundary** inside one persistent Fly.io Sprite (`:8080`, single-worker FastAPI + SQLite + browser HUD):

1. **Inside the Rollback Boundary (Sprite SBD / ext4 Disk):**
   - `workspace/` (S1: 1,200-row personal expense SQLite ledger + 5 candidate scripts; S2: `proxy.json` + `/custom-webhook` + 4 hardening scripts)
   - Out-of-workspace OS side effects: `.agent_cache/`, symlinks (`active_schema.sql`, `active_policy.json`), file permissions (`chmod 0444`), `~/.config/savescum_agent/last_run.conf`, and `.savescum_pre_exec_sentinel`
   - `data/savescum.db` + `data/mission.lock` (`fcntl.flock` + `asyncio.Lock`, returning `HTTP 409` to concurrent tabs for live Spectator Mode)
   - Before every risky run, SAVESCUM snapshots `SLOT 1` via `sprite-env checkpoints create`. If a script corrupts data or fails semantic evaluation, the server writes post-mortem trauma outside the disk, returns `HTTP 202 Accepted`, and triggers an asynchronous `sprite-env checkpoints restore` to `SLOT 1`. The browser polls `GET /health` until `service_boot_id` rotates, then resumes via `POST /api/runs/{run_id}/continue` (`90s` pointer TTL) and verifies all **4 Rollback Proofs** (row/route integrity, sentinel gone, out-of-workspace config restored, `service_boot_id` rotated).

2. **Outside the Rollback Boundary (Fly.io Zero-Secret Gateway):**
   - **TypeSafe AI (`jev-1.14.0`)**: Runs `POST /v1/systemone` (`Noul`, `Score`, `Choice`) to catch silent regressions that exit `0` (e.g., TLS 1.0/HSTS downgrade + unauthenticated `/admin-compat` bypass in S2).
   - **Pinecone (`savescum-trauma`, `dim=64`, `cosine`)**: Stores failure vectors and blocks both exact traps (`migrate_v2.py`) and semantic twins (`fast_ledger_cutover.py`, `cosine >= 0.78`) without false positives on safe scripts (`cos < 0.50`). Uses `3x vectors/fetch` fallback and anti-bypass verification before promoting `VERIFIED_BAN`.
   - **Box**: Stores human-readable, 2-way editable Markdown ledgers (**"Letter From My Dead Self"** + `savescum_rules_*` overrides) and the single-file Resume Pointer. Supports `UNBAN` / `BAN` / `REVOKED_BY_HUMAN` directives while hard-blocking bans on verified safe scripts (`HTTP 400 SAFE_SCRIPT_BAN_FORBIDDEN`).

### Why Only a Fly.io Sprite
Conventional serverless sandboxes reset ephemeral containers from scratch or spin up throwaway VMs, losing either real OS side effects or continuity. SAVESCUM requires **one persistent Firecracker microVM with Sprites Block Device (SBD / ext4)**:
- **Whole-disk in-place rewind (`sprite-env checkpoints create/restore`):** Traps mutate 4 Linux surfaces at once (SQLite rows, `.agent_cache/`, symlinks + `chmod 0444`, and `~/.config/savescum_agent/last_run.conf`). Folder-level `git reset` cannot undo these; rewinding ext4 restores the entire machine state in place at the exact same URL while rotating `service_boot_id`.
- **Rollback Boundary Asymmetry:** Disk state is disposable and rewinds cleanly to `SLOT 1`, while trauma memory (Pinecone) and human-editable post-mortems/directives (Box) survive outside the rewind.
- **Zero-Secret Gateway + `$0.00` Idle:** No API keys touch disk or `os.environ` (`GET /api/security/zero-secret` reports `0` hits). Gateway policy is enforced by Fly.io's control plane (`POST /api/security/probe-403` proves `DELETE` on Box trauma files hits a live `HTTP 403`), and Tasks API leases (`/.sprite/api.sock`) are wrapped in `try/finally` so the Sprite sleeps to `$0.00` idle.

### Sprites Connectors Used (`savescum` / `label: hacksgiving`)
All external connector calls route through `https://api.sprites.dev/v1/gateway/...` with zero auth headers or API keys in code, disk, or `os.environ`:
- **Live connected on `savescum` (`label: hacksgiving`, `https://savescum-b64ag.sprites.app`):**
  - **Pinecone (`savescum-trauma`, `dim=64`, `cosine`):** Persists failure vector memory and **"Letter From My Dead Self"** across ext4 checkpoint rollbacks (`POST /indexes/*/vectors/upsert`, `POST /indexes/*/query`, `GET /indexes/*/vectors/fetch`, `POST /indexes/*/vectors/update`; blocks `POST /indexes`, `DELETE /indexes/*`).
  - **GitHub:** Zero-secret OAuth connector authorized on `hacksgiving`.
- **Pluggable zero-secret adapters also included in codebase** *(automatic deterministic Python hard-probe fallback when unattached)*:
  - **TypeSafeAI (`typesafe`, Jev System One semantic judge):** `POST /v1/systemone`, `GET /v1/models`
  - **Box (`box`, immutable trauma archive + 2-way human override):** `GET /2.0/folders/*/items`, `GET /2.0/files/*/content`, `POST /upload/files/content`; blocks `DELETE /2.0/files/*`, `DELETE /2.0/folders/*`
  - **Optional `ollama` / `openrouter`:** `POST /v1/chat/completions`, `POST /api/v1/chat/completions` (circuit-breaker fallback chain: `OLLAMA_LIVE -> OPENROUTER_LIVE -> JEV_CHOICE -> DETERMINISTIC_SAFE_FILTER`)

### Honest Disclosures
- **Synthetic Dataset:** Scenario 1's 1,200-transaction personal expense ledger (`720 USD`, `300 EUR`, `180 IDR`) is a synthetic-but-realistic SQLite database seeded into `golden/` at startup.
- **Default Demo Planner (`cost_greedy`) vs Live Toggle:** The primary `[▶ RUN MISSION]` action defaults to `planner_mode: "cost_greedy"` (`COST_GREEDY_HEURISTIC`) so Timeline #1 deterministically hits the single-pass trap during live demos and proves the checkpoint-rewind + cross-timeline memory loop. Judges can toggle `live` planner mode at any time inside the **`[⚙ TELEMETRY]`** drawer (in `live` mode, the planner may clear on Timeline #1 with `FIRST_TRY_CLEAR`).
- **Session Isolation:** Each browser tab generates an isolated `ns_<8hex>` namespace in `sessionStorage` (*"New tab = fresh memory. Run again in this tab = recalls death & clears T1."*).

---

## 2. Prepared Media & Demo Artifacts (`demo-out/`)

All video assets were rendered at **1920x1080 @ 60fps** (`H.264 High` + `AAC 48kHz mono`) with **Kokoro TTS** narration and verified against `demo-out/manifest.json` (zero scene errors, zero `>250ms` frame-gap overruns, `spoken` == `say`/`spotlight` call count on all 4 tour scenes):

| Artifact | Path | Details |
| :--- | :--- | :--- |
| **Full Narrated Tour** | `demo-out/dark/full-tour.mp4` | `89.04s` (`16.5 MB`), 1080p60, Kokoro TTS, referenced by `manifest.json` (`tours.dark`) & `demo-out/index.html` |
| **Scene 1 Clip** | `demo-out/dark/s1-death-and-rewind.mp4` | `28.08s` (`27.84s` manifest), 4 narrations — S1 trap wipes 1,200 → 0 rows, rewinds to `SLOT 1`, writes Dead-Self Letter, verifies 4 Rollback Proofs, clears T2 |
| **Scene 2 Clip** | `demo-out/dark/s1-never-dies-twice.mp4` | `13.97s` (`13.92s` manifest), 2 narrations — Same tab recalls `VERIFIED_BAN`, clears T1 with `DEATHS AVOIDED: 1` |
| **Scene 3 Clip** | `demo-out/dark/s2-jev-semantic-trap.mp4` | `18.05s` (`16.98s` manifest), 2 narrations — TypeSafe Jev catches `harden_proxy_oneshot.sh` (`exit 0` but downgrades TLS 1.0/HSTS + adds `/admin-compat`), clears via TLS 1.3 scripts |
| **Scene 4 Clip** | `demo-out/dark/box-override-zero-secret.mp4` | `25.57s` (`25.47s` manifest), 3 narrations — Box guardrail rejects `BAN` on safe script (`SAFE_SCRIPT_BAN_FORBIDDEN`), applies `UNBAN`, proves `0` env/disk secrets + live `HTTP 403` gateway probe |
| **Retina Stills (13 PNGs)** | `demo-out/dark/*.png` | 13 2x retina stills across the 4 tour scenes (`01-s1-ready.png` through `13-probe-403.png`, plus `smoke-smoke.png` = 14 total) |
| **Interactive Gallery** | `demo-out/index.html` | Local browser gallery loading `demo-out/manifest.json` with full tour player, hover/click scene playback, and still links |

---

## 3. Ready-to-Post Social Drafts (`@flydotio`)

### X (Twitter)
> Built **SAVESCUM** for @flydotio Hacksgiving 2026: an AI ops agent that turns a Fly.io Sprite into an *Edge of Tomorrow* save-state emulator.
>
> Before risky scripts run, it snapshots whole-disk ext4 (`SLOT 1`). When a migration wipes 1,200 SQLite rows or silently downgrades TLS, it writes a **"Letter From My Dead Self"** to Pinecone + Box, rewinds the entire Linux filesystem in place, and never dies the same way twice.
>
> Zero API keys on disk or env — enforced by Fly.io's Zero-Secret Gateway (live `403` when trying to delete trauma history).
>
> [Attach `demo-out/dark/full-tour.mp4` + https://github.com/fahmi0812/savescum + https://savescum-b64ag.sprites.app]

### Bluesky
> Built **SAVESCUM** for @flydotio Hacksgiving 2026 — a save-state ops agent running on a single Fly.io Sprite.
>
> Instead of resetting a folder, it checkpoints the whole SBD/ext4 disk before every risky run. When a trap wipes rows, breaks symlinks, or sneaks an auth bypass past `exit 0` (caught by TypeSafe Jev), the agent writes a warning outside the rollback boundary to Pinecone + Box, rewinds the disk in place, verifies 4 rollback proofs, and clears Timeline 2.
>
> Zero secrets on disk/env, live gateway `403` policy proof, `$0.00` idle.
>
> [Attach `demo-out/dark/full-tour.mp4` + https://github.com/fahmi0812/savescum + https://savescum-b64ag.sprites.app]

### LinkedIn
> For **@flydotio Hacksgiving 2026**, I built **SAVESCUM** — a save-state operations agent designed around a simple idea: *what happens when an AI agent's disk can rewind like a video game, while its memory lives outside the rollback boundary?*
>
> On a single persistent Fly.io Sprite (SBD/ext4 + Firecracker):
> - **Whole-Disk Checkpoints:** Scripts mutate SQLite, `.agent_cache/`, symlinks, `chmod 0444` files, and `~/.config/savescum_agent/last_run.conf`. Rewinding to `SLOT 1` restores all 4 Linux surfaces in place and rotates `service_boot_id`.
> - **Cross-Timeline Memory Outside the Rewind:** Before restoring, the agent writes trauma embeddings to **Pinecone** (blocking both exact traps and `cosine >= 0.78` variants) and a human-editable **"Letter From My Dead Self"** to **Box** (with safe-script ban guardrails).
> - **Semantic Trap Detection:** **TypeSafe AI Jev (`jev-1.14.0`)** catches silent regressions that still return `exit 0` (such as TLS 1.0 downgrades and unauthenticated `/admin-compat` routes).
> - **Zero-Secret Security:** Zero credentials in `os.environ` or on disk, with live Fly.io Gateway `HTTP 403` enforcement verified directly in the UI.
>
> Full 89s narrated walkthrough attached below. Would love feedback!
>
> [Attach `demo-out/dark/full-tour.mp4` + https://github.com/fahmi0812/savescum + https://savescum-b64ag.sprites.app]

### Reddit (`r/LocalLLaMA` / `r/Flyio` / `r/SideProject`)
> **SAVESCUM: An "Edge of Tomorrow" ops agent that checkpoints its whole Linux disk on Fly.io Sprites and remembers past deaths via Pinecone + Box**
>
> Built for @flydotio Hacksgiving 2026. Most agents treat containers as disposable; SAVESCUM turns one persistent Fly.io Sprite (`ext4` on Sprites Block Device) into a save-state emulator:
>
> 1. **Snapshot `SLOT 1` (`sprite-env checkpoints create`)** before executing candidate migration or proxy-hardening scripts.
> 2. **Real OS side effects + traps:** Bad scripts drop 1,200 SQLite rows to 0, mutate symlinks/`chmod 0444`/`.agent_cache/`, touch `~/.config/savescum_agent/last_run.conf`, or exit `0` while silently downgrading TLS 1.0 and exposing `/admin-compat` (caught by **TypeSafe AI Jev**).
> 3. **Rollback Boundary Asymmetry:** Before rewinding the Sprite disk back to `SLOT 1`, the agent writes a 2-sentence **"Letter From My Dead Self"** and failure vector outside the disk to **Pinecone** + **Box**.
> 4. **Verify & Never Die Twice:** After the in-place ext4 restore (`service_boot_id` rotates), Timeline #2 verifies 4 Rollback Proofs, blocks both the failed script and its semantic twin (`cosine >= 0.78`), and clears via safe scripts.
> 5. **Zero-Secret Gateway:** Zero keys on disk or env, plus a live `POST /api/security/probe-403` button proving Fly.io's gateway returns `403` on `DELETE`.
>
> Honest note: S1 uses a synthetic 1,200-row expense DB and defaults to `cost_greedy` planner mode so Timeline #1 reliably triggers the rewind demo (switchable to `live` in the Telemetry drawer).
>
> [Attach `demo-out/dark/full-tour.mp4` + https://github.com/fahmi0812/savescum + https://savescum-b64ag.sprites.app]

---

## 4. 5-Step Live Deploy Checklist (Fly.io Sprite)

1. **Initialize & Push Repo to GitHub**
   ```bash
   cd /home/fahmi/Downloads/Lomba/flyio
   git init && git add . && git commit -m "SAVESCUM Hacksgiving 2026"
   # Push to GitHub so Sprite recovery/re-bootstrap takes <60s
   ```
2. **Create Sprite & Verify SBD Storage**
   ```bash
   sprite create savescum-agent
   # Inside Sprite, confirm SPRITE_STORAGE_DRIVER=sbd and /.sprite/api.sock exists
   ```
3. **Attach Zero-Secret Gateway Connectors (`hacksgiving-savescum`)**
   - `typesafeai`: allow `POST /v1/systemone`, `GET /v1/models`
   - `pinecone` (index `savescum-trauma`, `dim=64`, `cosine` pre-created): allow `vectors/upsert`, `vectors/query`, `vectors/fetch`, `vectors/update`; block `POST /indexes`, `DELETE /indexes/*`
   - `box`: allow `GET /2.0/folders/*/items`, `GET /2.0/files/*/content`, `POST /upload/files/content`; block `DELETE /2.0/files/*`, `DELETE /2.0/folders/*`
   - *(Optional)* `ollama` / `openrouter`: allow chat completions
4. **Clone & Run `./bootstrap.sh` on Port `8080`**
   ```bash
   git clone https://github.com/fahmi0812/savescum /home/sprite/app
   cd /home/sprite/app
   ./bootstrap.sh
   ```
   Verify `GET /health` returns `"runtime_mode": "live"`, `"storage_driver": "sbd"`, and run 1 live click-through + `PROBE 403 GATEWAY`.
5. **Submit Google Form & Post Social Demo**
   - Open https://docs.google.com/forms/d/e/1FAIpQLSfZ_xearoDOSRXI3VjAbM4BJlObUdxSFO0SDwyZ8G6M2lapRQ/viewform and paste fields from Section 1 + live Sprite URL (`https://savescum-b64ag.sprites.app`) + https://github.com/fahmi0812/savescum + `demo-out/dark/full-tour.mp4` before **Sun Nov 29, 2026 23:59 PST (Mon Nov 30, 2026 14:59 WIB)**.
