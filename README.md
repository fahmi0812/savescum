# SAVESCUM — Save-State Ops Agent

> **An AI ops agent that checkpoints its whole Linux disk before every risky run, dies on real traps, rewinds the filesystem in place, and remembers its past deaths from outside the rollback boundary.**

Built for **Fly.io Hacksgiving 2026**.

---

## Why This Can Only Exist on a Fly.io Sprite

Conventional agents run inside ephemeral containers or spawn disposable sandboxes for simulation. **SAVESCUM** turns **one persistent Fly.io Sprite microVM** into a hardware save-state emulator:

1. **Whole-Disk SBD / ext4 Rollback (`sprite-env checkpoints create/restore`):**
   Risky scripts mutate **4 distinct Linux surfaces** at once — SQLite/JSON state, `.agent_cache/`, symlinks (`active_schema.sql`, `active_policy.json`), file permissions (`chmod 0444`), and out-of-workspace config at `~/.config/savescum_agent/last_run.conf` (plus dropped proxy routes such as `/custom-webhook`). Resetting a workspace subfolder cannot undo these side effects; rewinding the Sprite's whole ext4 disk to `SLOT 1` restores everything in place and rotates `service_boot_id`.
2. **Rollback Boundary Asymmetry:**
   Everything on the Sprite disk (`ledger.db`, `proxy.json`, `savescum.db`, `.savescum_pre_exec_sentinel`) rewinds cleanly to `SLOT 1`. Meanwhile, trauma vectors, the 2-sentence **"Letter From My Dead Self"**, and the single-file Resume Pointer live **outside** the rollback boundary in Pinecone and Box Markdown ledgers.
3. **Zero-Secret Connectors Gateway & `$0.00` Idle:**
   Zero API keys exist on disk or in environment variables (`GET /api/security/zero-secret` proves `0` hits). All external calls route through `https://api.sprites.dev/v1/gateway/...` with per-endpoint policy enforcement (`POST /api/security/probe-403` demonstrates live HTTP `403` when attempting `DELETE` on Box trauma files). Tasks API leases (`/.sprite/api.sock`) are always acquired/released via `try/finally`, letting the Sprite idle to `$0.00`.

---

## Architecture & Zero-Secret Connectors

```text
[ Browser HUD (app/static/) ]  ──►  sessionStorage ns_<8hex> + /health warmup
         │
         ▼  Single FastAPI Service (:8080, --workers 1)
┌─────────────────────────────────────────────────────────────────────────┐
│ INSIDE ROLLBACK BOUNDARY (Sprite SBD/ext4 Disk)                         │
│  • workspace/ledger/     (S1: 1,200 rows, 5 candidate scripts)          │
│  • workspace/proxy_cfg/  (S2: proxy.json, /custom-webhook, 4 scripts)   │
│  • .config/savescum_agent/last_run.conf + .savescum_pre_exec_sentinel   │
│  • data/savescum.db + data/mission.lock (fcntl.flock + asyncio.Lock)    │
└─────────────────────────────────────────────────────────────────────────┘
         │                                       ▲
         │ 1. Checkpoint SLOT 1                  │ 3. Rewind ext4 to SLOT 1
         │ 2. Dual-write trauma + Resume Pointer │ 4. Recall outside memory
         ▼                                       │
┌─────────────────────────────────────────────────────────────────────────┐
│ OUTSIDE ROLLBACK BOUNDARY (Fly.io Zero-Secret Gateway)                  │
│  • TypeSafe AI Jev  — SystemOne Noul/Score/Choice semantic evaluator    │
│  • Pinecone         — Primary semantic store & transfer index (dim=64)  │
│  • Box              — Human-editable 2-way Markdown ledger & pointer    │
│  • Ollama/OpenRouter— Optional live LLM planner chain                   │
└─────────────────────────────────────────────────────────────────────────┘
```

| Connector | Role | Gateway Endpoints Used | Policy / Fallback Behavior |
| :--- | :--- | :--- | :--- |
| **TypeSafe AI (Jev)** | Semantic scorer (`Noul`, `Score`, `Choice`) catching silent regressions that pass `exit 0` | `POST /v1/systemone`<br>`GET /v1/models` | In `local` mode uses `LocalSemanticJevStub` (strictly blocked in `live`). If degraded in `live`, Python hard probes still enforce TLS 1.3, HSTS, and zero `/admin*` auth bypasses. |
| **Pinecone** | Primary semantic store & transfer index (`savescum-trauma`, `dim=64`, `cosine`) | `POST /indexes/{idx}/vectors/upsert`<br>`POST /indexes/{idx}/query`<br>`GET /indexes/{idx}/vectors/fetch`<br>`POST /indexes/{idx}/vectors/update` | Exact ban + semantic transfer (`cosine >= 0.78`) blocks variant script `fast_ledger_cutover.py` without false positives on safe scripts (`cos < 0.50`). Uses 3× `vectors/fetch` fallback against eventual consistency + anti-bypass 1-space check (`SUPERSEDED` only when AST/signature is truly fixed). |
| **Box** | Human-editable 2-way ledger, Resume Pointer, & degraded mirror | `GET /2.0/folders/{id}/items`<br>`GET /2.0/files/{id}/content`<br>`POST /upload/files/content` | `attributes` JSON always precedes `file` in multipart upload. Supports `DIRECTIVE: UNBAN\|BAN\|REVOKED_BY_HUMAN <script>` via `savescum_rules_*` or direct edits in trauma Markdown. `DELETE /2.0/files/*` is gateway-blocked (`403`). |
| **Ollama / OpenRouter** | Optional live LLM action planner (`live` mode) | `POST /v1/chat/completions`<br>`POST /api/v1/chat/completions` | Circuit-breaker falls back cleanly on HTTP 402/unconfigured (`OLLAMA_LIVE → OPENROUTER_LIVE → JEV_CHOICE → DETERMINISTIC_SAFE_FILTER`). |

---

## Honest Disclosures

- **Dataset:** Scenario 1's 1,200-transaction ledger (`USD`: 720, `EUR`: 300, `IDR`: 180) is a **synthetic-but-realistic** personal expense SQLite database seeded into `golden/` on startup.
- **Planner Default:** The primary `[▶ RUN MISSION]` flow defaults to `planner_mode: "cost_greedy"` (`COST_GREEDY_HEURISTIC`) so Timeline #1 deterministically hits the realistic single-pass trap during live demos. Judges can switch to `live` mode inside the **`[⚙ TELEMETRY]`** drawer at any time (which may honestly achieve `FIRST_TRY_CLEAR`).
- **Session Isolation:** Each browser tab mints an isolated `ns_<8hex>` namespace stored in `sessionStorage` (*"New tab = fresh memory. Run again in this tab = recalls death & clears T1."*). Concurrent requests from other tabs return `HTTP 409` and enter live **Spectator Mode**.

---

## Quick Start (Local Dev & Test)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --no-cache-dir -r requirements.txt

# Run the test suite (uses isolated LocalSnapshotRuntime under pytest tmp_path)
SAVESCUM_RUNTIME=local pytest -v

# Start single-worker FastAPI server on port 8080
SAVESCUM_RUNTIME=local uvicorn app.main:app --host 0.0.0.0 --port 8080 --workers 1
```

Open `http://127.0.0.1:8080` in your browser.

---

## Deploy on a Fly.io Sprite

1. **Create a Sprite and attach Zero-Secret Gateway Connectors** (labeled `hacksgiving-savescum`):
   - `typesafeai`: allow `POST /v1/systemone`, `GET /v1/models`
   - `pinecone`: allow `POST /indexes/*/vectors/upsert`, `POST /indexes/*/query`, `GET /indexes/*/vectors/fetch`, `POST /indexes/*/vectors/update`; block `POST /indexes`, `DELETE /indexes/*`
   - `box`: allow `GET /2.0/folders/*/items`, `GET /2.0/files/*/content`, `POST /upload/files/content`; block `DELETE /2.0/files/*`, `DELETE /2.0/folders/*`
   - Optional `ollama` / `openrouter` for live LLM planning

2. **Bootstrap & Register Single HTTP Service (`:8080`):**
   ```bash
   sprite create savescum-agent
   # Upload / clone repo into /home/sprite/app, then run:
   ./bootstrap.sh
   ```
   `bootstrap.sh` verifies `SPRITE_STORAGE_DRIVER == sbd`, installs minimal Python dependencies with `--no-cache-dir`, seeds `golden/`, creates `SLOT 0: GOLDEN` (`savescum:slot0:golden`) after final code deploy, and launches `uvicorn app.main:app --host 0.0.0.0 --port 8080 --workers 1`.

---

## 60-Second Demo Flow

1. **0–15s (S1 Minefield & Death):** Click **`[▶ RUN MISSION]`** on `S1: SQLITE_MIGRATION_MINEFIELD`. `migrate_v2.py` drops rows **`1,200 → 0`** and mutates cache, symlink, `chmod 0444`, and `~/.config/savescum_agent/last_run.conf`. The engine writes **`✉ LETTER FROM MY DEAD SELF`** to Pinecone + Box and returns `202 Accepted` while rewinding ext4 to `SLOT 1`.
2. **15–32s (Recovery & Semantic Transfer):** HUD polls `/health`, calls `POST /api/runs/{run_id}/continue`, verifies all **4 Rollback Proofs**, restores **`1,200`** rows, blocks both `migrate_v2.py` (exact) and variant `fast_ledger_cutover.py` (Pinecone `cosine >= 0.78`), and clears via `stage_currency.py` → `finalize_v2.py` (`VERIFIED_BAN`).
3. **32–46s (Never Dies Twice):** Click **`[▶ RUN MISSION]`** again in the same tab. Auto-reset seeds a fresh 1,200-row workspace, recalls the verified ban immediately, and clears **Timeline #1** with **`DEATHS AVOIDED: 1`**.
4. **46–60s (S2 Jev Trap + 403 Policy Proof):** Switch to `S2: CONFIG_LOCKOUT_LABYRINTH` to see `JEV_SEMANTIC` catch `harden_proxy_oneshot.sh` (which exits `0` while silently downgrading TLS 1.0/HSTS and adding an unauthenticated `/admin-compat` bypass), then open **`[🔐 ZERO-SECRET & 403]`** and click **`[⚡ PROBE 403 GATEWAY]`** to prove Fly.io's gateway blocks `DELETE` with live `HTTP 403`.

---

## HTTP API Endpoints (Port `8080`)

| Method & Path | Purpose |
| :--- | :--- |
| `GET /health` | Service liveness, `service_boot_id`, `runtime_mode`, `storage_driver`, `rss_mb`, `lease_state` |
| `GET /api/telemetry?namespace=ns_<8hex>` | Runtime snapshot, connector health, `vector_mode`, trauma records, lock status |
| `GET /api/runs/active` | Active run state for refresh recovery and live Spectator Mode |
| `POST /api/missions/start` | Auto-reset from `golden/`, snapshot `SLOT 1`, run Timeline #1 (`200` clear or `202` rewind; `409` locked) |
| `POST /api/runs/{run_id}/continue` | Resume post-rewind, verify 4 Rollback Proofs, run Timeline #2+ (`90s` pointer TTL) |
| `POST /api/workspace/reset` | Fast workspace re-seed from `golden/` without checkpoint restore |
| `POST /api/memory/namespace/new` | Mint a fresh isolated `ns_<8hex>` session namespace |
| `GET /api/memory/box-ledger?namespace=ns_<8hex>` | Inspect Box Markdown files and active human overrides |
| `POST /api/memory/human-override` | Write `UNBAN` / `BAN` / `REVOKED_BY_HUMAN` directive (blocks `BAN` on safe scripts with `400`) |
| `GET /api/security/zero-secret` | OS-safe environment and disk secret scan report |
| `POST /api/security/probe-403` | Live Box `DELETE` policy proof verifying gateway `HTTP 403` |
