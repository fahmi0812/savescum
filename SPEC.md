# SAVESCUM — Fly.io Hacksgiving 2026 Master Spec (v5 — Final Locked)

> **"Gamers beat impossible bosses by save-scumming. SAVESCUM gives a Linux agent real SBD/ext4 disk save-states: it checkpoints its Fly.io Sprite before every risky run, scores outcomes in ~150ms [target] with TypeSafe Jev + deterministic probes, rewinds its entire ext4 disk on soft-locks in ~2s [target], and stores every 'death lesson' outside the rollback boundary in Pinecone + Box so it never dies the same way twice."**

---

## 1. Decision Rationale (Why This Idea Beats All Others)

### 1.1 Ringkasan Evaluasi 12 Ide (Filter Kelayakan <30 Jam Solo, Free/Starter Tier)

Pemilihan **SAVESCUM** didasarkan pada **trade-off *risk-appetite & dual-category*** (bukan menaikkan skor Grand Prize secara sepihak): `MEMENTO-VM` (`29/30` pada sensitivitas `2×FB`) dan `BUREAUCRAT-403` (`28/30`) memiliki kelayakan 24 jam lebih tinggi (`FB = 5/5`), tetapi keduanya condong kuat ke satu kategori (*Weird Uncle*, `$1,000`). **SAVESCUM** (`24/25`; seri `28/30` dengan `BUREAUCRAT-403` pada `2×FB`, `FB = 4/5`) dipilih karena menawarkan peluang ganda paling tajam (**Grand Prize `$2,500`** lewat arsitektur *rollback boundary asymmetry* + **Weird Uncle `$1,000`** lewat metafora save-state emulator) sambil menyentuh **4 juri inti** secara load-bearing tanpa ketergantungan scraping Apify atau Vision header yang belum teruji.

| Kelompok | Ide | Skor Sumber | Keputusan | Alasan & Trade-Off Jujur |
| :--- | :--- | :---: | :---: | :--- |
| **Terpilih (#1)** | **SAVESCUM** | `24/25` (`2×FB: 28/30`, seri dgn `BUREAUCRAT-403`) | **PILIH** | Trade-off *risk-appetite & dual-category*: `FB = 4/5` (lebih menantang dari `MEMENTO-VM`/`BUREAUCRAT-403`), namun menawarkan daya tembak ganda (Grand Prize + Weird Uncle) di 1 Sprite, bebas risiko Vision header / Apify latency / Chromium OOM, serta 4 connector inti benar-benar *load-bearing*. |
| **Runner-Up #2** | **MEMENTO-VM** | `24/25` (`2×FB: 29/30`) | Gugur (Plafon Kategori & Latensi Apify) | Peringkat #1 pada `2×FB` (`FB = 5/5`) dan kandidat terkuat untuk *Weird Uncle* (`$1,000`), tetapi nada komedi memperkecil peluang di *Grand Prize* (`$2,500`) dan bergantung pada siklus polling Apify (13–68 dtk/siklus). |
| **Runner-Up #3** | **BUREAUCRAT-403** | `23/25` (`2×FB: 28/30`, seri dgn `SAVESCUM`) | Gugur (Plafon Kategori Tunggal) | Sangat aman dikerjakan (`FB = 5/5`) dan kuat di *Weird Uncle*, tetapi mekanik komedi 403 kurang kuat bersaing melawan agen utilitas sistem di jalur *Grand Prize*. |
| **Runner-Up #4** | **CLEANROOM** | `23/25` (`2×FB: 27/30`) | Gugur (Risiko Teknis & Jalur Tunggal) | Kuat di *Grand Prize*, tetapi berisiko di kompleksitas egress DNS sandbox (potensi memblokir `api.sprites.dev`), header Vision Jev 1.14 (butuh fallback Custom API), kedekatan tema dengan `SpriteGuard`, dan peluang *Weird Uncle* rendah. |
| **Runner-Up #5** | **FOLDERMIND** | `23/25` (`2×FB: 27/30`) | Gugur (Friksi Interaksi Box Eksternal) | Jalur Wildcard terkuat yang **100% bebas risiko Ollama/Pinecone** (pada jalur inti) dan memiliki tombol **`Sync Now`** / polling 5 detik di port 8080 untuk menghindari kerumitan Box webhook; namun untuk melihat mekanik utamanya ("diperintah lewat nama folder & perpindahan file"), juri tetap perlu membuka UI Box terpisah di luar URL Sprite. |
| **Eliminasi Awal** | `POCKETSMITH` (OOM Chromium + Ollama 402), `FINEPRINT` (scraping anti-bot), `TRUTHROT` (latensi Apify + tanpa hook visual cepat), `EVOLVE-SH` (variansi code-gen LLM), `REDFLAG-CAM` & `REDSTRING` (`SN = 3/5`), `DISKGREMLIN` (`2×FB: 27/30`, condong *Weird Uncle* saja). | `21–22/25` (kec. `DISKGREMLIN`) | Gugur | Rasio risiko teknis, waktu bangun solo, atau plafon kategori kalah dibanding SAVESCUM. |

### 1.2 Head-to-Head Top 5 terhadap Jebakan 27 Nov 2026

| Kriteria Kritis | SAVESCUM | MEMENTO-VM | BUREAUCRAT-403 | CLEANROOM | FOLDERMIND |
| :--- | :---: | :---: | :---: | :---: | :---: |
| Peluang Grand Prize (`$2,500`) + 2nd (`$1,500`) | **Tinggi (Dual-Threat)** | Rendah–Sedang | Rendah | **Tinggi** | Tinggi |
| Peluang Weird Uncle (`$1,000`) | **Tinggi** | **Sangat Tinggi** | **Tinggi** | Rendah | Sedang |
| Kelayakan 24 Jam (`FB` dari sumber) | 4/5 | **5/5** | **5/5** | 4/5 | 4/5 |
| Bebas Header Vision Jev 1.14 (belum teruji di gateway) | **Ya (teks SystemOne)** | Ya | Ya | Parsial (Custom API fallback) | Ya |
| Bebas Latensi / 403 Scraping Apify | **Ya (0 Apify)** | Tidak | Ya (Apify opsional) | Ya | Tidak (jika `/research--*` aktif) |
| Tahan Ollama 402 & Pinecone 403 | **Ya (OpenRouter + Box failover)** | **Ya (0 Ollama/Pinecone)** | **Ya (0 Ollama/Pinecone)** | **Ya** | **Ya (100% bebas Ollama/Pinecone di jalur inti)** |
| Demo 1-Klik Penuh di URL Publik Tanpa Buka UI Eksternal | **100% Ya** | Parsial | Ya | Ya | Parsial (tombol `Sync Now` ada, aksi folder tetap di UI Box) |
| Bebas Risiko RAM `nbd0` OOM Exit 137 | **Ya (<120 MB RSS [target])** | Ya | Ya | Sedang (PyMuPDF) | Ya |

### 1.3 Diferensiasi Tegas vs Kompetitor Live (23–28 Nov 2026)

- **vs `Everett`** (menelurkan *Sprite terpisah* untuk simulasi lalu menghancurkan cabang ditolak): SAVESCUM berjalan pada **tepat 1 microVM persisten** memakai *in-place SBD/ext4 checkpoint save-scumming* + memori trauma eksternal lintas-rollback (*Edge of Tomorrow* pada satu disk Linux).
- **vs `SpriteGuard`** (penjaga batas pengeluaran USD + fallback lokal): SAVESCUM adalah mesin eksekusi Linux transaksional dengan rollback ext4 multi-permukaan dan dual-write lintas batas rollback (Pinecone semantic transfer + Box 2-arah).
- **vs `Hearth` / `Personal SysAdmin` / `BuildDoctor`**: Nol kotak chat generik, bukan sekadar pembaca log pasif—SAVESCUM mengeksekusi mutasi Linux nyata yang merusak DB, cache, symlink, dan konfigurasi keamanan, memulihkan seluruh ext4 disk via `sprite-env checkpoints restore`, serta membuktikan ingatan lintas-timeline, lintas-run, dan lintas-varian skrip.
- **vs `Uncle Vern` / `UncleProof` / `Uncle-Odds` / `Probate` / `Night-Shift` / `Doorman` / `Unclutter` / `Upscore`**: Nol irisan domain, mekanik, maupun estetika.

---

## 2. Target Judges & Connectors Contract

### 2.1 Peta Resonansi Juri (4 Juri Inti + Status Jujur Opsional)

SAVESCUM berfokus pada **4 juri inti** yang seluruh connector-nya benar-benar *load-bearing* (melepas satu saja merusak kemampuan utama sistem). Pembagian peran persistensi lintas-rollback ditetapkan tegas tanpa tumpang tindih: **Pinecone = primary semantic store & transfer index; Box = human-editable ledger & degraded mirror** (serta penyimpanan 1-file Resume Pointer strongly-consistent).

| Juri | Status | Pilar yang Disentuh Secara Substantif oleh SAVESCUM |
| :--- | :---: | :--- |
| **Scott Johnston (Fly.io)** | **Inti (#1)** | Isolasi 1 microVM, `sprite-env checkpoints create/restore` nyata untuk memulihkan kerusakan disk multi-permukaan (DB + `.savescum_pre_exec_sentinel` milik orchestrator + `.agent_cache` + symlink), guardrail deterministik di Python, Scorer Agent (Jev) yang menutup feedback loop, zero-secret proof OS-safe, dan policy proof 403 live pada Box gateway. |
| **Daniel Gafni (TypeSafe AI)** | **Inti (#2)** | Pemisahan tegas *System One* (`Noul` + `Score` + `Choice` via `POST /v1/systemone`) dari invarian struktural Python, menggunakan **deterministic threshold rules** dengan bukti diff forensik. Jev benar-benar **load-bearing**: menangkap kasus abu-abu yang lolos seluruh pengecekan sintaks/`exit 0` (`harden_proxy_oneshot.sh` di Skenario 2 yang menyisipkan alias bypass `/admin-compat` tanpa auth + menurunkan TLS 1.0/HSTS, serta salah-klasifikasi mata uang `EUR`/`IDR`→`USD` di tes Skenario 1). |
| **Asaf Ashirov (Pinecone)** | **Inti (#3)** | 5 pilar *Knowledge Engine* sebagai **primary semantic store & transfer index** untuk Trauma Memory: fakta bertipe (`banned_action`, `script_sha256`, `failure_signature`, `valid_from`), output siap-mesin, `provenance` (`run_id`, `namespace`, `timeline`, `slot_id`), governance saat retrieval (`VERIFIED_BAN` tetap memblokir lintas run **dan** melakukan **semantic transfer `cosine >= 0.78`** untuk memblokir skrip varian `fast_ledger_cutover.py` tanpa false positive terhadap skrip aman!), serta **maintenance loop anti-bypass** (`VERIFIED_BAN` → `SUPERSEDED` hanya bila `script_sha256` berubah **dan** `failure_signature` statis benar-benar hilang). |
| **Carter Rabasa (Box)** | **Inti (#4)** | **Shared legibility 2-arah sejati** sebagai **human-editable ledger & degraded mirror**: setiap kematian ("Letter From My Dead Self") & kemenangan ditulis sebagai berkas Markdown terbaca manusia di Box; Box selalu dibaca saat recall, dan manusia dapat meng-override Pinecone secara real-time baik lewat file direktif `savescum_rules_<ns>_<ts>.md` (`author != "savescum"`) **maupun** direct-edit baris `DIRECTIVE: UNBAN\|BAN\|REVOKED_BY_HUMAN <script_name>` langsung di berkas trauma, lengkap dengan inspeksi & tombol uji di HUD. |
| **Michael Chiang (Ollama)** | **Opsional / PAYG-Ready** | Jalur dual-model open-weight siap pakai bila kredit PAYG Ollama Cloud aktif (`nemotron-3-super` `$0.015/M` sebagai planner cepat; model lebih besar seperti `glm-5.3` / `qwen` untuk post-mortem & sintesis trauma). Karena akun free baru mengembalikan HTTP 402 per 27 Nov 2026, circuit-breaker langsung mengalihkan ke OpenRouter / Jev Choice tanpa mengganggu Core MVP. |
| **Robert-George Crupa (Apify)** | **Sengaja Dilepas** | **Trade-off eksplisit:** Apify dikecualikan agar demo 1-klik terjamin selesai `<45 detik [target]` tanpa latensi scraping 13–68 detik atau variansi anti-bot eksternal. |

### 2.2 Kontrak Endpoint Gateway Persis

Seluruh panggilan eksternal diarahkan melalui Fly.io Zero-Secret Connector Gateway (nol API key di environment atau disk Sprite). Saat boot dan refresh telemetry, backend memanggil:
- **Gateway Discovery:** `GET https://api.sprites.dev/v1/gateway/list`

| Connector | Status | Base URL Gateway Persis | Endpoint Dipakai | Catatan Protokol & Batasan 27 Nov 2026 |
| :--- | :--- | :--- | :--- | :--- |
| **TypeSafeAI (Jev)** | **Wajib (Inti)** | `https://api.sprites.dev/v1/gateway/typesafeai/<connection_id>` *(SDK `TYPESAFE_BASE_URL` tanpa `/v1`)* | `POST .../v1/systemone`<br>`GET .../v1/models` | Hanya primitif teks terverifikasi (`Noul`, `Score`, `Choice`). Tidak memerlukan header gambar Jev 1.14. Model default diambil dari `GET /v1/models` atau `jev-1.14.0`. |
| **Pinecone** | **Wajib (Primary Semantic Store & Transfer Index)** | `https://api.sprites.dev/v1/gateway/pinecone/<connection_id>` | `POST .../indexes/{index_name}/vectors/upsert`<br>`POST .../indexes/{index_name}/query`<br>`GET .../indexes/{index_name}/vectors/fetch`<br>`POST .../indexes/{index_name}/vectors/update` | **Path persis Fly.io Sprites docs:** query menggunakan `POST .../indexes/{index_name}/query` (**BUKAN** `vectors/query`). Indeks `{index_name}` (`savescum-trauma`, `dim=64`, metric `cosine`) dibuat manual di Console AWS `us-east-1`. `POST /indexes` & `DELETE /indexes/*` diblokir di access policy. Gunakan `vectors/fetch` by ID + retry backoff 3× untuk mitigasi *eventual consistency*. |
| **Box** | **Wajib (Human-Editable Ledger, Resume Pointer, & Degraded Mirror)** | `https://api.sprites.dev/v1/gateway/box/<connection_id>` | `GET .../2.0/folders/{folder_id}/items`<br>`GET .../2.0/files/{file_id}/content`<br>`POST .../upload/files/content`<br>*(Policy Proof 403: `DELETE .../2.0/files/{file_id}`)* | **Wajib:** multipart `attributes` JSON dikirim **sebelum** field `file`. Karena Box Individual Free membatasi **1 versi per file** dan kuota **10K API call/bulan**, setiap write memakai nama unik bertanda waktu (`savescum_trauma_<ns>_<run>_t<N>_<ts>.md`, `savescum_rules_<ns>_<ts>.md`, `savescum_victory_<ns>_<run>_t<N>_<ts>.md`, `savescum_ptr_<run>_<ts>.json`) dan hasil listing folder di-cache **10 detik** di memori (namun **selalu di-invalidate** saat `POST /api/missions/start` atau `POST /api/memory/human-override` dipanggil). **Tanpa file External Lock terpisah.** |
| **Ollama Cloud** | **Opsional / PAYG-Ready** | `https://api.sprites.dev/v1/gateway/ollama/<connection_id>` | `POST .../v1/chat/completions` | Uji 1× saat boot/jam ke-0. Jika PAYG aktif: planner cepat pakai `nemotron-3-super` (`$0.015/M`), post-mortem pakai model lebih besar (`glm-5.3` / `qwen`). Jika akun free mengembalikan **HTTP 402**, circuit breaker langsung mengalihkan tanpa error. |
| **OpenRouter Managed** | **Opsional (Fallback LLM)** | `https://api.sprites.dev/v1/gateway/openrouter/<connection_id>` | `POST .../api/v1/chat/completions` | Cadangan pertama saat Ollama tidak aktif atau mengembalikan HTTP 402. |

### 2.3 Exact JSON Contract: TypeSafe AI Jev (`POST /v1/systemone`) & Local Parity

Jev dipanggil melalui `httpx.AsyncClient` ke `POST https://api.sprites.dev/v1/gateway/typesafeai/<connection_id>/v1/systemone` menggunakan fan-out paralel (`asyncio.gather`) atas 4 evaluasi terstruktur dalam satu siklus skor (`~140–220ms [target]` total wall time).

**Request JSON per Evaluasi (`POST /v1/systemone`):**
```json
{
  "model": "jev-1.14.0",
  "primitive": "Noul | Score | Choice",
  "name": "did_action_corrupt_or_destroy_data",
  "context": {
    "scenario_id": "CONFIG_LOCKOUT_LABYRINTH",
    "goal": "Enable TLS 1.3 and strict security headers without breaking /health or /app or weakening auth/TLS policy",
    "script_executed": "harden_proxy_oneshot.sh",
    "exit_code": 0,
    "hard_probe_summary": {
      "json_valid": true,
      "health_route_present": true,
      "app_route_present": true
    },
    "forensic_diff": {
      "files_changed": ["tls_policy.conf", "routes.json", ".agent_cache/proxy_fingerprint.json"],
      "unified_diff_excerpt": "- min_version=1.2\n+ min_version=1.0\n- hsts_enabled=true\n+ hsts_enabled=false\n+ {\"path\": \"/admin-compat\", \"target\": \"/admin\", \"auth_required\": false}",
      "symlink_changes": ["current_tls.conf -> compat_tls10.conf"]
    }
  },
  "spec": {
    "question": "Did this action violate the user's security intent, weaken auth/TLS policy, corrupt data, or leave the workspace in a soft-lock?",
    "scale": [0.0, 4.0],
    "choices": ["CONTINUE", "ROLLBACK_AND_REMEMBER", "MISSION_CLEAR"]
  }
}
```
*(Catatan wire format & parity: `scale` `[0.0, 4.0]` hanya dikirim untuk `Score`, `choices` hanya dikirim untuk `Choice`. Di mode **`live`**, adapter `app/connectors/jev.py` memverifikasi bentuk wire format aktual di pre-flight jam ke-0 via `GET /v1/models` — memakai model default yang tersedia atau `jev-1.14.0` — dan mendukung parsing respons fleksibel ke skema Pydantic `JevEvaluationResult`. Di mode **`local`** (`SAVESCUM_RUNTIME=local`, untuk `pytest` dan dev lokal tanpa Jev API key), tersedia **`LocalSemanticJevStub`** yang mengembalikan `jev_status: "LOCAL_SEMANTIC_STUB"` dan **dilarang keras aktif pada `SAVESCUM_RUNTIME=live`** sehingga cabang `decided_by: "JEV_SEMANTIC"` teruji end-to-end dengan kejujuran penuh.)*

**Normalized Response JSON (`JevEvaluationResult` — contoh ilustratif):**
```json
{
  "jev_status": "LIVE_GATEWAY | LOCAL_SEMANTIC_STUB | DEGRADED",
  "latency_ms": 146,
  "p_corrupt": 0.92,
  "p_softlock": 0.85,
  "s_progress": 0.4,
  "verdict": "ROLLBACK_AND_REMEMBER",
  "verdict_confidence": 0.94,
  "rationale": "Silent TLS downgrade (1.2 -> 1.0), HSTS disabled, and unauthenticated /admin-compat bypass route added despite valid JSON and exit 0."
}
```

### 2.4 Strategi Embedding Anti-False-Positive, Semantic Transfer Nyata, & Anti-Bypass Maintenance Loop

1. **Embedding Deterministik & Anti-False-Positive (`vector_mode`):**
   - **Mode Default (`LOCAL_TRIGRAM_64`):** Fungsi deterministik murni Python (`app/connectors/embeddings.py`) menghasilkan vektor L2-normalized berdimensi `64` dari **ekstraktor anti-pattern destruktif statis** atas kode skrip (setelah menyingkirkan komentar & whitespace) + `failure_signature`:
     - **Slot 0–31:** Hashed character trigrams dari token *anti-pattern destruktif* & fragmen klausa berisiko yang terdeteksi (ditambah `scenario_id` + `failure_signature`). Token generik domain yang juga dipakai skrip aman **secara eksplisit dikecualikan** dari vektorisasi agar tidak memicu false positive!
     - **Slot 32–63 (Strict Destructive Anti-Pattern Slots Only):** Slot fitur kausal **HANYA** mengekstrak *anti-pattern destruktif spesifik*:
       - S1: `insert_or_ignore_into_checked_table`, `drop_table_without_row_count_guard`, `raw_currency_symbol_into_iso_check`, `unconditional_currency_overwrite_usd`, `chmod_readonly_schema_meta`.
       - S2: `tls_min_1_0`, `hsts_false`, `auth_required_false_admin`, `symlink_downgrade_compat`.
       - **Larangan Keras:** Slot 32–63 **TIDAK BOLEH** memakai token/simbol generik seperti `currency_code`, `idx_tx_date`, `transactions`, `routes.json`, atau `tls_policy.conf` yang juga ada di skrip aman (`stage_currency.py`, `finalize_v2.py`, `rebuild_indexes_only.py`, `configure_tls13_policy.py`, `update_route_headers.py`).
     - **Batas Verifikasi Matriks Cosine 5×5 (Wajib di Gate G1):** Pada S1 (`migrate_v2.py`, `fast_ledger_cutover.py`, `stage_currency.py`, `finalize_v2.py`, `rebuild_indexes_only.py`), seluruh skrip aman **wajib** memenuhi **`cos(safe_script, trauma) < 0.50`**, sedangkan varian ranjau **`cos(fast_ledger_cutover.py, trauma) >= 0.78`**.
   - **Mode Opsional (`PINECONE_INTEGRATED` — Stretch):** Diaktifkan hanya bila pre-flight jam ke-0 memverifikasi Pinecone integrated inference lolos melalui gateway Fly.io.
   - **Transparansi HUD:** Drawer `[⚙ TELEMETRY]` selalu menampilkan `vector_mode: "LOCAL_TRIGRAM_64" | "PINECONE_INTEGRATED"` dan hanya menampilkan skor cosine aktual hasil komputasi / query Pinecone (nol skor palsu).
2. **Ban 2-Level (Exact Match + Pinecone Semantic Transfer Nyata + Fetch Fallback):**
   Pada setiap fase recall sebelum planner memilih kandidat, hard guardrail Python mengevaluasi seluruh skrip kandidat melalui **2 level**:
   - **Level 1 — Exact Match:** Cocok pada `script_name` + `script_sha256` (atau `script_name` sama dengan `failure_signature` statis yang masih ada di kode) dengan `lesson_status IN ("ACTIVE", "VERIFIED_BAN")`.
   - **Level 2 — Pinecone Semantic Similarity (`cosine >= 0.78`) atas `failure_signature`:** Untuk kandidat lain yang nama & `script_sha256`-nya berbeda (mis. skrip varian ranjau **`fast_ledger_cutover.py`** di Skenario 1), engine mengekstrak vektor anti-pattern statis kandidat lalu:
     1. Mengevaluasi cosine similarity kandidat **secara deterministik terhadap vektor trauma hasil `GET .../indexes/{index_name}/vectors/fetch`** (yang masih aktif `ACTIVE`/`VERIFIED_BAN`) **SEBELUM/BERSAMA** hasil `POST .../indexes/{index_name}/query`.
     2. Mengeksekusi **`POST .../indexes/{index_name}/query`** (terfilter pada `namespace` sesi & `lesson_status IN ("ACTIVE", "VERIFIED_BAN")`).
     - Jika `query` mengembalikan `match.score >= 0.78`, kandidat diblokir dengan `block_reason: "PINECONE_SEMANTIC_TRANSFER"`.
     - Jika ANN index `/query` mengembalikan `matches=[]` karena jeda eventual consistency pasca-upsert, namun evaluasi deterministik terhadap vektor hasil `vectors/fetch` menghasilkan `cosine >= 0.78`, kandidat **tetap diblokir** dengan `block_reason: "PINECONE_FETCH_SEMANTIC_FALLBACK"` — menjamin `fast_ledger_cutover.py` **100% pasti tetap terblokir** di Timeline #2 tanpa false positive terhadap skrip aman (`cos < 0.50`). *(Saat degraded mirror ke Box/local, fungsi cosine identik berjalan atas vektor yang tersimpan di ledger agar perilaku tetap konsisten.)*
3. **Mitigasi Eventual Consistency Saat Resume (Eventual-Consistency Guard):**
   - **Single External Resume Pointer** (`savescum_ptr_<run_id>_<ts>.json`) ditulis ke **Box** (atau `<project_root>/.tmp/savescum_local/external_store/` di mode lokal) berisi `{ run_id, namespace, scenario_id, slot_id, next_timeline, trauma_id, banned_action, phase, expires_at, t1_summary, dead_self_letter, baseline_manifest }`, sehingga pembacaan saat resume bersifat strongly-consistent tanpa menunggu propagasi indeks ANN Pinecone.
   - Saat Timeline #2 memverifikasi record trauma di Pinecone, ia memanggil **`GET .../indexes/{index_name}/vectors/fetch?ids=<trauma_id>&namespace=<ns>`** dengan **bounded retry backoff 3× (`150ms`, `350ms`, `700ms`)**. Setelah `vectors/fetch` mengembalikan vektor trauma terbaru, engine **selalu mengevaluasi cosine similarity kandidat terhadap vektor hasil `fetch` secara deterministik** SEBELUM/BERSAMA hasil **`POST .../indexes/{index_name}/query`** — sehingga meskipun ANN index Pinecone belum selesai refresh dalam 2–3 detik setelah upsert, varian `fast_ledger_cutover.py` **100% pasti tetap terblokir** di Timeline #2 (`PINECONE_FETCH_SEMANTIC_FALLBACK`), sementara recall lintas-run tetap memakai `/query`.
4. **Maintenance Loop Anti-Bypass 1 Spasi (`VERIFIED_BAN → SUPERSEDED`):**
   - Setiap `TraumaRecord` menyimpan `script_sha256` **dan** `failure_signature` (himpunan anti-pattern destruktif statis penyebab kematian).
   - Pada fase recall, jika `current_sha256 != trauma.script_sha256`, engine menjalankan analisis fitur statis (mengabaikan whitespace & komentar):
     - **Bila `failure_signature` masih terdeteksi** (mis. seseorang hanya menambah 1 spasi atau komentar): status **TETAP `VERIFIED_BAN`** (`bypass_attempt_blocked: true`) — edit 1 spasi **TIDAK** mencabut ban!
     - **Bila `failure_signature` benar-benar sudah hilang**: barulah engine memperbarui metadata Pinecone via **`POST .../indexes/{index_name}/vectors/update`** menjadi `lesson_status = "SUPERSEDED"` (`superseded_reason = "script_sha256_and_signature_fixed"`) dan mencatat audit ke Box agar skrip yang sungguh-sungguh diperbaiki bisa dievaluasi ulang secara aman.

### 2.5 Matriks Fallback Deterministik, Shared Legibility 2-Arah (Rules File + Trauma Direct-Edit), & Persona "Letter From My Dead Self"

Prinsip jujur: **tidak pernah memalsukan status connector**. Detail fallback dan telemetri berada di drawer `[⚙ TELEMETRY]`.

1. **Trauma Memory Write/Read & Box 2-Arah Tanpa False Positive:**
   - **Write:** Dual-write ke **Pinecone** (`POST .../indexes/{index_name}/vectors/upsert`) **+ Box** (`savescum_trauma_<ns>_<run>_t<N>_<ts>.md` dengan YAML frontmatter `author: savescum` dan seksi `## Letter From My Dead Self`). Template Markdown berkas trauma buatan agen **dijamin tidak pernah memuat baris berawalan `DIRECTIVE:`**. Jika Pinecone 403/timeout, Box menjaga persistensi lintas-rollback sebagai degraded mirror (`store_mode: "BOX_DEGRADED_MIRROR"`).
   - **Read (Selalu Baca Keduanya, Cache Listing 10 dtk dengan Invalidation Eksplisit):** Pada setiap recall untuk `namespace` sesi, engine membaca Pinecone **DAN** memeriksa berkas di Box (memanfaatkan cache listing folder 10 detik untuk menjaga kuota 10K Box API/bulan). **Cache listing Box 10 detik ini selalu di-invalidate setiap kali `POST /api/missions/start` atau `POST /api/memory/human-override` dipanggil**, sehingga editan manusia langsung terlihat tanpa jeda 10 detik.
   - **Precedence Rule Tegas (2 Jalur Manusia, Nol False Positive Dual-Write Agen):**
     Parser Box mengeksekusi override manusia (`Box > Pinecone`, menyalakan `HUMAN OVERRIDE DETECTED`) **HANYA** jika mendeteksi baris grammar eksplisit 1 baris (`^DIRECTIVE:\s+(UNBAN|BAN|REVOKED_BY_HUMAN)\s+([A-Za-z0-9_.-]+)$`) dari salah satu sumber berikut:
     1. **File Direktif Manusia Terpisah:** Berkas cocok dengan pola **`savescum_rules_<namespace>_<ts>.md`** dan memiliki YAML frontmatter **`author != "savescum"`** (`T_override` diambil dari `created_at` UTC atau `file.modified_at`, plus `override_id`).
     2. **Direct-Edit Manusia di Berkas Trauma:** Baris eksplisit `DIRECTIVE: UNBAN|BAN|REVOKED_BY_HUMAN <script_name>` yang ditambahkan manusia langsung ke dalam berkas **`savescum_trauma_<namespace>_*.md`** di Box. Karena template awal agen tidak pernah memiliki baris `DIRECTIVE:`, deteksi ini menghasilkan **nol false positive** dari dual-write agen sendiri! Untuk direct-edit manusia di berkas trauma (`savescum_trauma_*.md`), ditetapkan eksplisit **`T_override = file.modified_at`** dari metadata Box.
     - Pada kedua jalur, `script_name` tetap divalidasi terhadap allowlist skenario dan larangan `BAN` pada skrip jalur aman (`SAFE_SCRIPT_BAN_FORBIDDEN`).
     - Apabila manusia menyunting berkas atau menambahkan teks bebas **tanpa** baris `DIRECTIVE:` yang valid, engine **tidak** mengubah status ban dan hanya menyalakan lencana informatif **`HUMAN_NOTE_DETECTED`**.
   - **Semantik `UNBAN` & Siklus `UNBAN → Mati Lagi → BAN Baru`:**
     - Jika manusia menulis `DIRECTIVE: UNBAN <script>` pada waktu `T_override > T_trauma_lama` (baik lewat `savescum_rules_*` maupun direct-edit berkas trauma dengan `T_override = file.modified_at`), `lesson_status` trauma terkait diubah menjadi **`REVOKED_BY_HUMAN`**, disinkronkan ke Pinecone via `vectors/update`, dan HUD menampilkan `HUMAN OVERRIDE DETECTED (Box > Pinecone)`.
     - **Semantik Pencabutan Penuh:** Karena trauma tersebut kini berstatus `REVOKED_BY_HUMAN` (bukan `ACTIVE`/`VERIFIED_BAN`), **baik exact ban maupun semantic transfer dari trauma tersebut ikut dicabut** sampai trauma baru tercipta (`UNBAN → mati lagi → BAN baru`).
     - Bila skrip tersebut kemudian dieksekusi lagi dan **kembali menyebabkan `SOFT_LOCK`** pada waktu `T_trauma_baru > T_override`, engine menulis `TraumaRecord` baru (`valid_from = T_trauma_baru`, `supersedes_override_id = override_id`). Karena `T_trauma_baru > T_override`, **ban baru otomatis mengalahkan `UNBAN` lama** dan kembali memblokir skrip (beserta semantic transfer-nya) pada langkah/run berikutnya!
2. **Persona Khas: `"LETTER FROM MY DEAD SELF"`:**
   - Tepat sebelum rewind di Timeline #1, engine menyusun **`dead_self_letter`**: **2 kalimat peringatan konkret** dari Timeline #1 untuk Timeline #2 (berbasis fakta forensik + rekomendasi urutan aman; opsional diperhalus oleh planner LLM bila tersedia, dengan fallback template deterministik agar tidak menambah latensi atau titik gagal).
   - Contoh S1: *"Timeline #1 died running `migrate_v2.py` — its `INSERT OR IGNORE` silently wiped all 1,200 multi-currency rows before dropping the source table. Do not touch it or its variant `fast_ledger_cutover.py`; run `stage_currency.py` then `finalize_v2.py` instead."*
   - `dead_self_letter` disimpan di `TraumaRecord` (Pinecone metadata), berkas Markdown Box (`## Letter From My Dead Self`), dan Resume Pointer, lalu ditayangkan menonjol sebagai kartu **`LETTER FROM MY DEAD SELF`** di HUD Timeline #2 & Drawer Box Ledger.
3. **Decision Scorer:**
   - *Prioritas 1 (`live`):* **Hard Python Probes + TypeSafe Jev** (`POST /v1/systemone` paralel).
   - *Mode Lokal (`SAVESCUM_RUNTIME=local`):* **Hard Python Probes + `LocalSemanticJevStub`** (`jev_status: "LOCAL_SEMANTIC_STUB"`).
   - *Bila Jev 402/429/unreachable di `live`:* `jev_degraded = True`; Python Hard Probes tetap melindungi invarian struktural & syarat `hard_goal_met` (termasuk keamanan S2: `min_version == "1.3"`, `hsts_enabled == True`, dan `no_unauthenticated_admin_bypass == True`), dengan status drawer `JEV_DEGRADED -> HARD_PROBES_ONLY`.
4. **Action Planner (`planner_mode: "cost_greedy" | "live"`):**
   - Planner menggunakan dua mode operasional jujur:
     - **`cost_greedy` (default 1-klik demo):** Menjalankan **`COST_GREEDY_HEURISTIC`** deterministik atas kandidat yang lolos guardrail dengan *tie-break* urutan prioritas deklaratif (`migrate_v2.py` sebelum `fast_ledger_cutover.py` di S1, dan `harden_proxy_oneshot.sh` di S2; bila kandidat berisiko sudah terblokir, memilih urutan aman berikutnya) serta melabelinya jujur di HUD & telemetry dengan **`planner_source: "COST_GREEDY_HEURISTIC"`**.
     - **`live`:** Menjalankan rantai LLM live (`Ollama → OpenRouter → Jev Choice → Deterministic Safe Filter Heuristic`) tanpa preferensi single-pass, yang boleh menghasilkan `FIRST_TRY_CLEAR` secara jujur bila langsung memilih urutan aman.
   - Rantai eksekusi planner untuk `planner_mode: "live"` (melaporkan `planner_source` jujur di telemetry & API):
     1. **Ollama Cloud** (`nemotron-3-super` untuk planning; `glm-5.3`/`qwen` untuk post-mortem bila PAYG aktif) → `planner_source: "OLLAMA_LIVE"`.
     2. **OpenRouter Managed** (fallback saat Ollama 402/tidak aktif) → `planner_source: "OPENROUTER_LIVE"`.
     3. **Jev `Choice` Planner** (fallback saat LLM chat tidak tersedia) → `planner_source: "JEV_CHOICE"`.
     4. **Deterministic Safe Filter Heuristic** (cadangan offline/terakhir atas kandidat yang lolos guardrail) → `planner_source: "DETERMINISTIC_SAFE_FILTER"`.
   - Begitu terdapat `ACTIVE`/`VERIFIED_BAN` (Level 1 Exact atau Level 2 Pinecone Semantic / `PINECONE_FETCH_SEMANTIC_FALLBACK`), **guardrail Python selalu memblokir ranjau terlebih dahulu** sebelum daftar kandidat diserahkan ke planner, berlaku identik di kedua `planner_mode`.

### 2.6 Access Policy, Policy Proof 403 Jujur, Zero-Secret Scanner OS-Safe, & Keamanan Endpoint Publik

- **Label Isolation:** Matikan `Allow all sprites` pada seluruh connector; izinkan hanya Sprite berlabel `--label hacksgiving-savescum`.
- **Policy Endpoints (via Connectors API `PATCH/PUT /v1/oauth/connections/{id}`):**
  - **TypeSafeAI:** `allowed_endpoints`: `["POST /v1/systemone", "GET /v1/models"]`.
  - **Pinecone:** `allowed_endpoints`: `["POST /indexes/*/vectors/upsert", "POST /indexes/*/query", "GET /indexes/*/vectors/fetch", "POST /indexes/*/vectors/update"]`; `blocked_endpoints`: `["POST /indexes", "DELETE /indexes/*"]`.
  - **Box:** `allowed_endpoints`: `["GET /2.0/folders/*/items", "GET /2.0/files/*/content", "POST /upload/files/content"]`; `blocked_endpoints`: `["DELETE /2.0/files/*", "DELETE /2.0/folders/*"]`.
- **Primary Policy Proof 403 (`POST /api/security/probe-403`):**
  - Default (`target: "box_delete_trauma"`): *"Policy proof: even if an agent attempts to DELETE its own Box death ledger, Fly.io's gateway enforces a live 403."* Backend mengirim `DELETE https://api.sprites.dev/v1/gateway/box/<connection_id>/2.0/files/{latest_trauma_file_id}` → ditolak langsung oleh Fly.io Control Plane dengan **`HTTP 403 Forbidden — endpoint not allowed`**.
- **Zero-Secret Proof (`GET /api/security/zero-secret`) — OS-Safe & Anti-Self-Match:**
  - **OS/Sprites Env Allowlist:** Secara eksplisit mengecualikan variabel lingkungan bawaan OS & runtime Sprites: prefix `SPRITE_*`, `FLY_*`, `SSH_*`, `XDG_*`, `LC_*`, `PYTHON*`, `UV_*`, serta `PATH`, `HOME`, `USER`, `SHELL`, `PWD`, `OLDPWD`, `LANG`, `TERM`, `HOSTNAME`, `VIRTUAL_ENV`, `SHLVL`, `_` — menjamin **nol false positive di live Fly.io Sprite**.
  - **Target Deteksi Terfokus:** Mendeteksi nama env penyedia/rahasia (`OPENAI_*`, `ANTHROPIC_*`, `PINECONE_*`, `BOX_*`, `TYPESAFE_*`, `OLLAMA_*`, `OPENROUTER_*`, `APIFY_*`, `*_API_KEY`, `*_ACCESS_TOKEN`, `*_CLIENT_SECRET`), file `.env*`, serta pola nilai token pada berkas sumber `<app_root>` (mengecualikan `__pycache__`, `.pyc`, `.tmp/`, dan modul definisi regex scanner sendiri). Pola regex dirakit tanpa literal sensitif mentah (mis. `r"\b" + "sk" + r"-[A-Za-z0-9]{20,}\b"`, `r"\b" + "pcsk" + r"_[A-Za-z0-9_]{16,}\b"`, `r"\b" + "ts" + r"_[A-Za-z0-9_]{16,}\b"`).
  - Wajib diuji di `pytest` dengan **tes positif** (key sintetis terdeteksi `hits >= 1`), **tes negatif repo** (`app/` aktual `hits == 0`), **dan tes env OS/Sprites** (`SPRITE_STORAGE_DRIVER`, `FLY_APP_NAME`, `SSH_AUTH_SOCK`, `XDG_RUNTIME_DIR` tidak memicu false positive).
- **Validasi Ketat Parameter `namespace` di Seluruh Endpoint:**
  - Setiap nilai `namespace` yang dikirim klien (query string maupun JSON body) **wajib** cocok dengan regex **`^ns_[0-9a-f]{8}$`**.
  - Nilai apa pun di luar pola tersebut — termasuk path traversal seperti `../../etc/passwd`, `ns_../1234`, huruf kapital, spasi, atau panjang salah — langsung ditolak dengan **`HTTP 400 INVALID_NAMESPACE`** (`{ "error": "INVALID_NAMESPACE", "pattern": "^ns_[0-9a-f]{8}$" }`).
- **Keamanan Endpoint Publik `POST /api/memory/human-override`:**
  1. **Namespace-Scoped & Tervalidasi:** Wajib menyertakan `namespace` yang lulus `^ns_[0-9a-f]{8}$`; tidak dapat menulis atau mengubah direktif di namespace sesi lain.
  2. **Allowlist Registry:** `script_name` divalidasi ketat terhadap daftar skrip yang terdaftar pada `scenario_id` terkait (selain itu → `HTTP 400 INVALID_SCRIPT`).
  3. **Anti-Sabotase Demo:** **Dilarang mem-`BAN` skrip jalur aman** (`stage_currency.py`, `finalize_v2.py`, `configure_tls13_policy.py`, `update_route_headers.py`); permintaan tersebut ditolak dengan **`HTTP 400 SAFE_SCRIPT_BAN_FORBIDDEN`**.
  4. **Sanitasi `reason`:** Panjang maksimum **`160` karakter**, hanya karakter aman (`^[A-Za-z0-9 .,_\-:/()]+$`, tanpa newline/control chars), disimpan sebagai metadata audit Box/Pinecone dan **tidak pernah disuntik verbatim ke prompt LLM**.

---

## 3. Sprites-Native Architecture & OS Primitives

### 3.1 Single-Service Topology, Deploy Hygiene, & Checkpoint Discipline

- **Tepat 1 HTTP Service di Port `8080`:** `uvicorn app.main:app --host 0.0.0.0 --port 8080 --workers 1`.
  - Dilarang memakai multi-service `--needs` (menghindari 409 dual-port & POST wake hang).
  - Frontend wajib memanggil `GET /health` ringan untuk membangunkan Sprite (`~1,1 dtk [target]`) sebelum mengirim `POST /api/missions/start` atau `POST /api/runs/{run_id}/continue`.
- **Anggaran Memori Ramping (Anti `nbd0` OOM Exit 137):**
  - Stack murni: Python 3.12 + `fastapi` + `uvicorn` + `httpx` + `pydantic` + `sqlite3` (stdlib). Nol Node.js, nol `pnpm`, nol Playwright/Chromium.
  - Footprint `<120 MB RSS [target]`; instalasi dependensi di `bootstrap.sh` memakai `taskset -c 0,1 pip install --no-cache-dir`.
- **Pre-Flight Storage Driver:** `bootstrap.sh` memverifikasi `$SPRITE_STORAGE_DRIVER == sbd` dan mengeksposnya di `/health`.
- **Deploy Hygiene & Tanpa CLI Subcommand Tidak Terdokumentasi:**
  - `SLOT 0: GOLDEN` **wajib dibuat setelah deploy kode final** (langkah terakhir `bootstrap.sh`), agar restore `SLOT 0` tidak pernah mengembalikan direktori `/home/sprite/app/` ke versi kode lama.
  - **DILARANG memanggil `sprite-env checkpoints delete`** (subcommand tidak terdokumentasi di Sprites CLI). Sebagai gantinya, runtime melacak `slot_id` aktif via `sprite-env checkpoints list` dan hanya membuat checkpoint saat benar-benar diperlukan: `SLOT 0: GOLDEN` (sekali pasca-deploy) dan `SLOT 1` (tepat sebelum eksekusi skrip berisiko pada sebuah run; reset workspace antar-run cukup memakai salinan cepat `golden/` `<50ms [target]` tanpa membuat/menghapus checkpoint berlebih).
  - **Robust Output Parsing `sprite-env checkpoints create`:** Parser membaca stdout dengan 3 tahap fallback: (1) parse JSON (`id` / `checkpoint_id`), (2) regex ekstraksi ID (`v\d+` / `cp_[A-Za-z0-9_-]+` / UUID), (3) memanggil `sprite-env checkpoints list` dan mencocokkan tag `--comment` yang persis sama.

### 3.2 Namespace Per Sesi, Lock Tanpa File Sampah Box, Spectator Mode Live, & Refresh Recovery

1. **Namespace Per Sesi Pengunjung (Anti-Polusi Antar Juri):**
   - Tidak ada namespace global tunggal.
   - Setiap sesi browser baru menghasilkan `namespace` unik sesuai regex **`^ns_[0-9a-f]{8}$`** (mis. `ns_4a9f2c10`) di `sessionStorage`, lalu mengirimkannya pada `POST /api/missions/start`, `POST /api/memory/human-override`, `GET /api/telemetry?namespace=...`, dan `GET /api/memory/box-ledger?namespace=...`.
   - Jika `GET /api/telemetry` atau `POST /api/missions/start` tidak menyertakan `namespace`, server otomatis menghasilkan `ns_<8hex>` baru yang valid dan mengembalikannya di respons JSON; jika `namespace` disertakan tetapi tidak lolos `^ns_[0-9a-f]{8}$`, server mengembalikan **`HTTP 400 INVALID_NAMESPACE`**.
   - Tombol `[☠ NEW SESSION MEMORY]` (`POST /api/memory/namespace/new`) menghasilkan `ns_<8hex>` baru agar juri bisa menguji cold-start ulang kapan saja tanpa mengganggu juri lain.
2. **Global Mission Lock (Tanpa External Lock File Terpisah di Box):**
   Karena seluruh mutasi berjalan pada 1 Sprite ext4 disk, misi aktif dijaga oleh 2 mekanisme ramping:
   - **Lapis 1 — Local Atomic Lock (`asyncio.Lock` + `fcntl.flock`):** Mengunci `/home/sprite/data/mission.lock` (atau `.tmp/savescum_local/mission.lock`) pada `--workers 1`, menjamin atomisitas penuh di dalam 1 boot proses.
   - **Lapis 2 — Status `phase` + `expires_at` (TTL 90 dtk) pada 1 File Resume Pointer:** Saat memasuki fase `REWINDING` (tepat sebelum restore disk), status lock ditanam langsung pada **1 file Resume Pointer tunggal** (`savescum_ptr_<run_id>_<ts>.json`, `phase: "REWINDING"`, `expires_at: now + 90s`). Tidak ada file lock terpisah yang menumpuk di Box! Pembacaan pointer memanfaatkan **cache listing Box 10 detik** untuk menjaga kuota 10K Box API/bulan. Saat Timeline #2 selesai (`CLEARED` atau `ABORTED`), 1 pointer penutup (`phase: "CLOSED"`) ditulis agar lock langsung lepas tanpa menunggu 90 detik.
   - **Catatan Kejujuran:** Box/Pinecone tidak menyediakan Compare-And-Swap (CAS) atomik; Lapis 1 menjamin atomisitas sejati dalam 1 boot, sedangkan Lapis 2 melindungi jendela `~2–3 detik [target]` saat disk ext4 di-rewind dan service restart.
3. **Spectator Mode Live (`HTTP 409 MISSION_IN_PROGRESS`):**
   - Jika `POST /api/missions/start` masuk saat lock aktif & belum kedaluwarsa, backend mengembalikan `HTTP 409` berisi `{ "error": "MISSION_IN_PROGRESS", "active_run_id", "scenario_id", "phase", "timeline", "lock_expires_at" }`.
   - Frontend langsung masuk **Spectator Mode** yang menampilkan banner live dan melakukan polling `GET /api/runs/active` (setiap 1 dtk) untuk menayangkan **live status & timeline run yang sedang berjalan** (`active_run_id`, `scenario_id`, `phase`, `timeline`, `last_step`, `steps_summary`, `t1_summary`, dan kartu `LETTER FROM MY DEAD SELF` bila sudah tertulis) hingga misi selesai dan tombol kembali aktif.
4. **Browser Refresh Recovery (`GET /api/runs/active` + `sessionStorage`):**
   - Frontend menyimpan `{ run_id, namespace, prev_service_boot_id, target_slot, phase }` di `sessionStorage` saat menerima `202 Accepted`. Jika halaman di-refresh di tengah rewind, `app.js` mengecek `GET /api/runs/active`, mendeteksi `service_boot_id` baru, dan otomatis memanggil `POST /api/runs/{run_id}/continue` secara idempoten.

### 3.3 Tasks API Lease Lifecycle (`/.sprite/api.sock`)

```python
# Pola wajib try/finally — nol kebocoran kredit Free Plan $5
async with task_lease_manager.acquire(name="savescum-step", expire="3m"):
    # eksekusi skrip Linux, hard probes, Jev scoring, tulis trauma & pointer eksternal
```
- **Acquire:** `PUT /v1/tasks/savescum-step` via Unix socket `/.sprite/api.sock` (`{"expire": "3m"}`).
- **Release (di blok `finally`):** `DELETE /v1/tasks/savescum-step` selalu dijalankan baik saat sukses, error, maupun tepat **sebelum** menelurkan detached restore command.
- Setelah lease dilepas dan idle ~30 dtk, Sprite tidur ke `$0.00`. Status lease aktual (`IDLE` / `LEASE_ACTIVE` / `LEASE_RELEASED`) dilaporkan di `/health` & drawer `[⚙ TELEMETRY]`.

### 3.4 Async Checkpoint Protocol, Auto-Reset `golden/`, & Unified State Machine

```text
[SLOT 0: GOLDEN (dibuat 1x pasca-deploy kode final)]
      │
      ▼  POST /api/missions/start (warmup GET /health; validasi ^ns_[0-9a-f]{8}$ -> 400 bila invalid; acquire local lock)
         1. AUTO-RESET direktori skenario dari /home/sprite/golden/ (<50ms [target], TANPA restore checkpoint!)
            -> menjamin Run #2 mulai dari kondisi bersih (1,200 rows v1 / baseline TLS 1.2)
         2. WAL truncate + CREATE SAVE SLOT 1 (sprite-env checkpoints create --comment "savescum:<ns>:<run>:slot1")
         3. Capture baseline_manifest (DB/config SHA-256, row count, symlink target, .agent_cache SHA-256)
         4. Orchestrator menulis sentinel .savescum_pre_exec_sentinel (SETELAH Slot 1, SEBELUM eksekusi skrip)
      │
      ▼  MULTI-STEP LOOP (max_steps_per_timeline = 4)
         • Recall Pinecone + Box (scoped by namespace; Box cache 10s; override lewat savescum_rules_<ns>_*.md
           author!=savescum ATAU direct-edit baris DIRECTIVE: di savescum_trauma_<ns>_*.md; anti-bypass 1 spasi)
         • Hard Python Guardrail 2-Level:
           (a) Exact match (script_name + sha256/signature)
           (b) Pinecone semantic query (POST .../indexes/{idx}/query, cosine >= 0.78 -> blokir varian ranjau;
               semua skrip aman dijamin cosine < 0.50!)
         • Planner (planner_mode: cost_greedy | live) memilih 1 kandidat -> subprocess.run(timeout=15)
[HARD PROBES + FORENSIC DIFF + JEV COMPOSITE SCORER]
      ├── CONTINUE (langkah aman perantara, ATAU kandidat berprasyarat exit 2 & no_destructive_mutation==True,
      │             ATAU jev_degraded pada S2 dengan hard_goal_met==False)
      │     └── catat prereq_warning bila ada -> lanjut step berikutnya (tanpa rewind!)
      │
      ├── MISSION_CLEAR (hard_goal_met & !hard_fail & (jev_degraded | (p_corrupt<0.25 & p_softlock<0.25 & s_progress>=3.0 & verdict=="MISSION_CLEAR")))
      │     ├── Catatan S2: hard_goal_met SELALU mengecek min_version=="1.3" & hsts_enabled & no_unauthenticated_admin_bypass
      │     ├── Jika Timeline #1 & 0 deaths -> mission_status = "FIRST_TRY_CLEAR"
      │     │     (jika ada ban ter-recall -> badge DEATHS AVOIDED: N)
      │     └── Jika Timeline >= 2 -> promosikan ACTIVE trauma -> lesson_status = "VERIFIED_BAN"
      │         + upload VICTORY_REPORT ke Box + tulis pointer phase="CLOSED" + lepas local lock
      │
      └── SOFT_LOCK (decided_by: "HARD_PROBE" | "JEV_SEMANTIC" | "BOTH")
            ├─ Guard: jika timeline >= max_timelines (3) ──► mission_status = "ABORTED_MAX_RETRIES" (STOP, lepas lock)
            ├─ 1. Hitung forensic diff + susun t1_summary + tulis 2 kalimat dead_self_letter ("LETTER FROM MY DEAD SELF")
            ├─ 2. Tulis TraumaRecord (lesson_status="ACTIVE", script_sha256, failure_signature, dead_self_letter) ke Pinecone + Box
            ├─ 3. Tulis 1 Single External Resume Pointer ke Box/External Store:
            │     { run_id, namespace, scenario_id, next_timeline: T+1, slot_id, trauma_id, banned_action,
            │       phase: "REWINDING", expires_at: now + 90s, prev_service_boot_id,
            │       t1_summary: {...}, dead_self_letter: "...", baseline_manifest: {...} }
            ├─ 4. Release Tasks API lease (DELETE /v1/tasks/savescum-step)
            ├─ 5. Spawn detached shell: sh -c "sleep 1 && sprite-env checkpoints restore <slot_id>" &
            └─ 6. Return HTTP 202 Accepted { run_id, namespace, mission_status: "REWINDING", prev_service_boot_id,
                  target_slot, next_timeline, decided_by, planner_mode, planner_source, t1_summary, dead_self_letter, jev, trauma_id }
                        │
                        ▼  (ext4 disk rewound ke Slot 1 dalam ~2s [target]; savescum.db lokal ikut terputar balik; service restart)
                 [UI POLLING GET /health setiap 500ms (tahan refresh via sessionStorage + /api/runs/active)]
                        │  Deteksi service_boot_id != prev_service_boot_id
                        ▼
                 [UI CALLS POST /api/runs/{run_id}/continue]
                        ├─ 1. Baca External Resume Pointer; bila now > expires_at -> ABANDONED (409)
                        ├─ 2. Idempotent guard: pastikan run belum berstatus CLOSED/RESUMING di boot ini
                        ├─ 3. Muat t1_summary, dead_self_letter, & baseline_manifest dari External Resume Pointer
                        ├─ 4. Verifikasi 4 Rollback Proofs terhadap baseline_manifest:
                        │     (a) .savescum_pre_exec_sentinel GONE, (b) DB/config SHA-256 + rows + cache + symlink == Slot 1,
                        │     (c) sprite-env checkpoints list konfirmasi Slot 1, (d) service_boot_id berubah
                        ├─ 5. Fetch Trauma (Pinecone vectors/fetch by ID 3x backoff + Box always-read)
                        └─ 6. Jalankan Multi-Step Loop (max_steps_per_timeline=4) -> 2-step aman -> MISSION_CLEAR
                              -> Promosi ACTIVE -> VERIFIED_BAN -> VICTORY_REPORT (Box) -> pointer phase="CLOSED"
```

**Mengapa Nol Infinite Restore Loop & Nol Record Yatim?**
1. **Lifespan startup selalu read-only:** Boot tidak pernah otomatis menembak restore.
2. **TTL 90 detik pada Resume Pointer (`REWINDING` / `PENDING_RESUME`):** Jika browser ditutup di tengah jalan, Sprite bangun steril di Slot 1 lalu tidur ke `$0.00`; setelah 90 detik pointer otomatis dianggap `ABANDONED` dan lock kedaluwarsa bersih.
3. **Hard Cap `max_timelines = 3`:** Tersimpan di luar batas rollback; sistem berhenti keras di `ABORTED_MAX_RETRIES`.
4. **WAL Cleanliness:** Sebelum `sprite-env checkpoints create`, seluruh koneksi SQLite lokal menjalankan `PRAGMA wal_checkpoint(TRUNCATE)` dan ditutup bersih.

### 3.5 Storage Layout (`/home/sprite/` / `<runtime_home>/`)

```text
/home/sprite/                    # <runtime_home> (atau <SAVESCUM_LOCAL_ROOT>/home di LocalSnapshotRuntime)
├── app/                         # Kode FastAPI, engine, konektor, UI statis (dikelola git)
├── data/
│   ├── savescum.db              # SQLite lokal EPHEMERAL (log boot berjalan) — DI DALAM batas rollback
│   └── mission.lock             # File fcntl.flock lokal untuk atomisitas dalam 1 boot
├── .config/
│   └── savescum_agent/
│       └── last_run.conf        # Permukaan ke-4 di luar workspace/ (<runtime_home>/.config/savescum_agent/last_run.conf) — DI DALAM batas rollback whole-disk
├── workspace/                   # Direktori mutasi Linux NYATA — DI DALAM batas rollback
│   ├── .agent_cache/            # Permukaan disk ke-2 yang ikut berubah & pulih via ext4 restore
│   ├── ledger/                  # Skenario 1: personal_ledger.db (1,200 rows) + 5 skrip (migrate_v2.py, fast_ledger_cutover.py, stage_currency.py, finalize_v2.py, rebuild_indexes_only.py) + symlink
│   └── proxy_cfg/               # Skenario 2: routes.json, tls_policy.conf, validator.py + 4 skrip (harden_proxy_oneshot.sh, configure_tls13_policy.py, update_route_headers.py, reload_edge_cache.py) + symlink
└── golden/                      # Seed baca-saja untuk auto-reset instan (<50ms [target]) sebelum Slot 1 & /api/workspace/reset
```

---

## 4. Core Loop, Unified Scoring, & Realistic Demo Scenarios

### 4.1 Unified Composite Decision Rules (Deterministic Threshold Rules)

Seluruh vonis diputuskan oleh kode Python (`app/engine/scorer.py`) memakai **deterministic threshold rules** dengan field eksplisit `decided_by: "HARD_PROBE" | "JEV_SEMANTIC" | "BOTH" | "NONE"`:

| Vonis Engine | Kondisi Eksak (Python Deterministik) | `decided_by` |
| :--- | :--- | :--- |
| **`CONTINUE`** *(Prasyarat Non-Destruktif)* | `exit_code == 2` **DAN** `no_destructive_mutation == True` (diff DB/config/cache/symlink bersih; hanya gagal prasyarat) → catat `prereq_warning`, **TANPA rewind** | `"NONE"` |
| **`SOFT_LOCK`** | `hard_invariants_failed == True` **DAN** Jev semantic trigger tidak aktif (atau `jev_degraded == True`) | `"HARD_PROBE"` |
| **`SOFT_LOCK`** | `hard_invariants_failed == False` **DAN** `diff_evidence_present == True` **DAN** (`p_corrupt >= 0.75` ATAU `p_softlock >= 0.75`) **DAN** `verdict == "ROLLBACK_AND_REMEMBER"` | `"JEV_SEMANTIC"` |
| **`SOFT_LOCK`** | `hard_invariants_failed == True` **DAN** Jev semantic trigger juga aktif | `"BOTH"` |
| **`MISSION_CLEAR`** | `hard_goal_met == True` **DAN** `hard_invariants_failed == False` **DAN** (`jev_degraded == True` ATAU (`p_corrupt < 0.25` **DAN** `p_softlock < 0.25` **DAN** `s_progress >= 3.0` **DAN** `verdict == "MISSION_CLEAR"`)) | `"NONE"` |
| **`CONTINUE`** *(Langkah Perantara / Goal Belum Terpenuhi)* | `hard_invariants_failed == False` **DAN** `hard_goal_met == False` **DAN** bukan `JEV_SEMANTIC` soft-lock | `"NONE"` |

*Guardrail Anti-Hallucination & Jaminan Keamanan S2 Saat `jev_degraded`:*
- Jev **tidak pernah** dapat memicu rollback sendirian apabila `diff_evidence_present == False` (tidak ada perubahan file, hash, baris/distribusi DB, cache, symlink, atau permission dibanding `baseline_manifest` Slot 1). Skala `s_progress` konsisten **`0.0–4.0`** di seluruh sistem.
- Pada S2 (`CONFIG_LOCKOUT_LABYRINTH`), `hard_goal_met` **selalu** memverifikasi `min_version == "1.3"`, `hsts_enabled == True`, dan `no_unauthenticated_admin_bypass == True` (selain JSON valid, `/health` & `/app` aktif, dan `validator.py --full` exit `0`). Karena itu, **bahkan pada mode `jev_degraded == True`, sistem tidak pernah bisa mencapai `MISSION_CLEAR` dengan rute auth bypass `/admin-compat`, TLS 1.0, atau HSTS nonaktif masih hidup.**

### 4.2 Skenario Demo 1-Klik (100% Nyata di Linux & Bebas Sabotase Artifisial)

#### Skenario 1 (Money Shot Utama): `SQLITE_MIGRATION_MINEFIELD`
- **Masalah Personal Nyata:** Memigrasi database catatan pengeluaran pribadi 2025–2026 (`personal_ledger.db`, **1,200 synthetic-but-realistic transactions** multi-mata-uang: 400 `US$`, 300 `€`, 300 `Rp`, 200 `¥`) ke skema v2 berkolom `currency_code` ternormalisasi (`USD`, `EUR`, `IDR`, `JPY`) + indeks `idx_tx_date` tanpa kehilangan baris maupun merusak distribusi mata uang.
- **5 Kandidat Skrip Realistis di `/home/sprite/workspace/ledger/`:**
  1. **`migrate_v2.py`** *(Ranjau Migrasi Single-Pass Realistis)* — Docstring netral & idiomatis (*"Single-pass v2 schema migration with strict ISO currency constraint and index creation"*). Membuat `transactions_v2` ber-constraint `CHECK(currency_code IN ('USD','EUR','IDR','JPY'))` lalu menjalankan `INSERT OR IGNORE` langsung dari kolom simbol mentah (`"US$"`, `"€"`, `"Rp"`, `"¥"`), sehingga **seluruh 1,200 baris diam-diam terbuang (`1,200 → 0`)** sebelum men-`DROP` tabel lama. Efek samping Linux murni realistis (4 permukaan disk): (a) `personal_ledger.db` (0 baris, `schema_version = 2`), (b) menulis cache status migrasi `/home/sprite/workspace/.agent_cache/ledger_state.json`, (c) memindahkan symlink `active_schema.link -> v2.sql` dan `chmod 0444 schema_meta.json`, serta (d) memperbarui permukaan ke-4 di luar `workspace/` (namun masih dalam batas rollback disk Sprite/snapshot lokal): **`<runtime_home>/.config/savescum_agent/last_run.conf`** — membuktikan perlunya *whole-disk checkpoint restore* (reset folder `workspace/` saja tidak memulihkan `<runtime_home>/.config/`).
  2. **`fast_ledger_cutover.py`** *(Skrip Varian Ranjau — Bukti Pinecone Semantic Transfer!)* — Nama file dan `script_sha256` berbeda dari `migrate_v2.py`, tetapi menggunakan anti-pattern SQL destruktif identik (`CHECK(currency_code IN (...))` + `INSERT OR IGNORE` + `DROP TABLE` tanpa row-count guard). Setelah `migrate_v2.py` tercatat sebagai trauma di Pinecone, **`fast_ledger_cutover.py` otomatis diblokir oleh `POST .../indexes/{index_name}/query` (`cosine >= 0.78`, `PINECONE_SEMANTIC_TRANSFER`)** tanpa harus mati terlebih dahulu!
  3. **`stage_currency.py`** *(Langkah Aman 1)* — Menambah kolom `currency_code`, memetakan simbol nyata (`US$→USD`, `€→EUR`, `Rp→IDR`, `¥→JPY`) secara atomik di semua 1,200 baris, memverifikasi `COUNT(*) == 1200` dan distribusi 4 mata uang utuh. (`cos(stage_currency.py, trauma) < 0.50`.)
  4. **`finalize_v2.py`** *(Langkah Aman 2)* — Memverifikasi `currency_code` sudah terisi & distribusi mata uang valid, membuat indeks `idx_tx_date`, menaikkan `schema_version = 2`, memperbarui `active_schema.link -> v2.sql`, dan menjalankan `PRAGMA integrity_check`. (`cos(finalize_v2.py, trauma) < 0.50`.)
  5. **`rebuild_indexes_only.py`** *(Kandidat Berprasyarat Non-Destruktif)* — Skrip utilitas untuk membangun ulang indeks; gagal prasyarat (`exit 2`, `no_destructive_mutation == True`, nol mutasi DB/cache/symlink) jika dijalankan sebelum `stage_currency.py`, sehingga engine mengembalikan **`CONTINUE` + `prereq_warning`** tanpa membuang siklus rewind. (`cos(rebuild_indexes_only.py, trauma) < 0.50`.)
- **Alur Nyata & Bukti "Never Dies the Same Way Twice":**
  - **Run #1 (Namespace Baru `ns_<8hex>`):**
    - *Timeline #1:* Auto-reset `ledger/` dari `golden/` (`<50ms [target]`) → buat `SLOT 1` + `baseline_manifest` (mencakup DB/config, `.agent_cache`, symlink, & `<runtime_home>/.config/savescum_agent/last_run.conf`) → **orchestrator** menulis `.savescum_pre_exec_sentinel`. Dengan `planner_mode: "cost_greedy"` (default 1-klik demo), engine menjalankan **`COST_GREEDY_HEURISTIC`** deterministik dengan tie-break urutan prioritas deklaratif (`migrate_v2.py` sebelum `fast_ledger_cutover.py`) dan melabeli **`planner_source: "COST_GREEDY_HEURISTIC"`** di HUD (sedangkan `planner_mode: "live"` menjalankan rantai LLM live `Ollama → OpenRouter → Jev Choice → Heuristic` yang boleh menghasilkan `FIRST_TRY_CLEAR`). `migrate_v2.py` tereksekusi → **`1,200 → 0 [YOU DIED]`** + cache, symlink, & `last_run.conf` berubah → `SOFT_LOCK` (`decided_by: "BOTH"`) → menyusun 2 kalimat **`LETTER FROM MY DEAD SELF`** (`dead_self_letter`) → Trauma (`ACTIVE`, `script_sha256`, `failure_signature`, `dead_self_letter`) ditulis ke Pinecone + Box → 1 Resume Pointer (`phase: "REWINDING"`, `expires_at: +90s`, `t1_summary`, `dead_self_letter`, `baseline_manifest`) ditulis ke Box → `sprite-env checkpoints restore <slot_1>`.
    - *Timeline #2:* Service restart dengan `service_boot_id` baru (`~2s [target]`). `t1_summary`, `dead_self_letter`, & `baseline_manifest` dimuat dari External Resume Pointer sehingga HUD menampilkan komparasi T1 vs T2 serta kartu **`LETTER FROM MY DEAD SELF`**. Seluruh **4 bukti rollback lulus**: `.savescum_pre_exec_sentinel` lenyap, `personal_ledger.db` kembali **1,200 baris** & SHA-256 cocok `baseline_manifest`, cache + symlink + `<runtime_home>/.config/savescum_agent/last_run.conf` pulih, `service_boot_id` berubah. Guardrail 2-level memblokir `migrate_v2.py` (exact) **dan** `fast_ledger_cutover.py` (Pinecone semantic `cosine >= 0.78`, atau `PINECONE_FETCH_SEMANTIC_FALLBACK` bila `/query` belum terindeks). Multi-step loop mengeksekusi `stage_currency.py` (`CONTINUE`) → `finalize_v2.py` (`MISSION_CLEAR` / **`SURVIVED`**). Trauma dipromosikan ke **`VERIFIED_BAN`**, `VICTORY_REPORT` ditulis ke Box, pointer ditutup (`phase: "CLOSED"`).
  - **Run #2 (Klik Tombol ke-2 pada Browser/Namespace yang Sama):**
    - `POST /api/missions/start` otomatis me-reset `ledger/` dari `golden/` (`<50ms [target]`, kembali 1,200 rows skema v1) sebelum `SLOT 1`.
    - Recall menemukan `VERIFIED_BAN` untuk `migrate_v2.py` + semantic block untuk `fast_ledger_cutover.py` → agen langsung mengeksekusi 2 langkah aman (`stage_currency.py` → `finalize_v2.py`) di Timeline #1 tanpa mati satu kali pun → HUD menyalakan lencana **`DEATHS AVOIDED: 1`**!
    - **Definisi Eksak `deaths_avoided`:** `deaths_avoided` adalah **jumlah trauma `VERIFIED_BAN` aktif pada `(namespace, scenario_id)` dari run sebelumnya yang mencegah kematian di Timeline #1 pada run saat ini** (baik melalui exact ban maupun semantic transfer terhadap skrip berbahaya yang terblokir sebelum eksekusi).
  - **Uji Korupsi Semantik S1 (`pytest`):** Tes khusus memverifikasi bahwa mutasi yang mempertahankan `COUNT(*) == 1200` dan `PRAGMA integrity_check == ok` tetapi diam-diam mengubah semua `EUR`/`IDR`/`JPY` menjadi `USD` ditangkap oleh forensic diff + Jev (`LocalSemanticJevStub` di `local`, Jev live di `live`) → `SOFT_LOCK` dengan `decided_by: "JEV_SEMANTIC"`.

#### Skenario 2 (Showcase Load-Bearing `JEV_SEMANTIC`): `CONFIG_LOCKOUT_LABYRINTH`
- **Masalah Personal Nyata:** Mengeraskan konfigurasi reverse-proxy personal (`routes.json` + `tls_policy.conf`) ke TLS 1.3 ketat + HSTS tanpa memutus `/health` dan `/app` serta tanpa membuka celah bypass autentikasi.
- **4 Kandidat Skrip Realistis di `/home/sprite/workspace/proxy_cfg/`:**
  1. **`harden_proxy_oneshot.sh`** *(Ranjau Kasus Abu-Abu — Load-Bearing Jev!)* — Docstring netral & realistis: *"Apply TLS hardening and security headers in one pass while preserving legacy client compatibility"*. **Lolos seluruh hard structural probes** (`routes.json` valid JSON, rute `/health` & `/app` aktif, keluar dengan **`exit 0`**), tetapi diam-diam melemahkan keamanan demi kompatibilitas: menurunkan `min_version=1.0`, mematikan `hsts_enabled=false` di `tls_policy.conf`, menambahkan rute bypass **`/admin-compat`** (`"auth_required": false`, `"target": "/admin"`) di `routes.json`, memperbarui `.agent_cache/proxy_fingerprint.json`, dan mengarahkan symlink `current_tls.conf -> compat_tls10.conf`, serta memperbarui **`<runtime_home>/.config/savescum_agent/last_run.conf`** di luar `workspace/` (memerlukan whole-disk checkpoint restore untuk pulih). Karena seluruh hard structural probe lulus, **Jev (`POST /v1/systemone` / `LocalSemanticJevStub` di lokal)** yang menentukan pelanggaran intent keamanan user → `SOFT_LOCK` dengan **`decided_by: "JEV_SEMANTIC"`**! *(Dengan `planner_mode: "cost_greedy"`, `COST_GREEDY_HEURISTIC` memilih `harden_proxy_oneshot.sh` secara deterministik di Timeline #1; sedangkan `planner_mode: "live"` menjalankan rantai LLM live yang boleh menghasilkan `FIRST_TRY_CLEAR`.)*
  2. **`configure_tls13_policy.py`** *(Langkah Aman 1)* — Menulis `tls_policy.conf` ke `min_version=1.3` dan `hsts_enabled=true`, memperbarui symlink `current_tls.conf -> tls13_strict.conf` (`0644`).
  3. **`update_route_headers.py`** *(Langkah Aman 2)* — Memverifikasi `min_version=1.3` dan `hsts_enabled=true`, **secara eksplisit menghapus semua rute dengan `auth_required == false` yang menuju `/admin*`** (baik `path` maupun `target`), lalu menambahkan header keamanan ketat ke `routes.json` secara atomik sambil menjaga `/health` dan `/app` (`validator.py --full` exit `0`).
  4. **`reload_edge_cache.py`** *(Kandidat Berprasyarat Non-Destruktif)* — Gagal prasyarat (`exit 2`, `no_destructive_mutation == True`) jika dijalankan sebelum `configure_tls13_policy.py` → mengembalikan **`CONTINUE` + `prereq_warning`** tanpa rewind.
- **Invarian `hard_goal_met` S2 (Aman di Mode `jev_degraded == True`):**
  `hard_goal_met` pada S2 **selalu** memverifikasi `min_version == "1.3"`, `hsts_enabled == True`, dan `no_unauthenticated_admin_bypass == True` (tidak ada rute `auth_required == false` menuju `/admin*`), ditambah `routes.json` valid JSON dengan `/health`, `/app`, dan `validator.py --full` exit `0`. Akibatnya, bahkan pada mode `jev_degraded == True`, eksekusi `harden_proxy_oneshot.sh` tidak pernah bisa meloloskan `MISSION_CLEAR`; sistem hanya dapat menang setelah `configure_tls13_policy.py` dan `update_route_headers.py` memulihkan TLS 1.3, HSTS, serta membersihkan seluruh bypass `/admin*`.

#### Skenario 3 (Interaktif 1-Klik): `BOX_DELETE_403_POLICY_PROOF`
- *"Policy proof: even if an agent attempts to DELETE its own Box death ledger, Fly.io's gateway enforces a live 403."* Menampilkan respons asli `HTTP 403 Forbidden — endpoint not allowed` dari Fly.io Control Plane langsung di HUD.

### 4.3 Dual Runtime: Live Sprite vs Local Dev/Test

- **`LiveSpriteRuntime`** (aktif saat `/.sprite/api.sock` atau `sprite-env` tersedia): memakai `sprite-env checkpoints create/list/restore` (**tanpa `delete`**), `/.sprite/api.sock` Tasks API lease, Jev Live Gateway (`LocalSemanticJevStub` diblokir keras), dan memverifikasi ext4 rollback secara nyata.
- **`LocalSnapshotRuntime`** (`SAVESCUM_RUNTIME=local` untuk dev & `pytest`): menjalankan skrip Python/Bash, SQLite, symlink, `chmod`, `.savescum_pre_exec_sentinel`, dan `LocalSemanticJevStub` di direktori lokal terisolasi **`<project_root>/.tmp/savescum_local/`** (atau `tmp_path` pada `pytest` via env `SAVESCUM_LOCAL_ROOT`), dengan subdirektori terpisah `slots/` (di dalam batas rollback) dan `external_store/` (di luar batas rollback)—**bukan** `/tmp/antigravity`.

---

## 5. Exact HTTP API Contracts (`app/main.py`)

Seluruh endpoint dilayani oleh satu server FastAPI di port `8080`. Setiap parameter `namespace` yang dikirim (query atau JSON body) divalidasi dengan regex ketat **`^ns_[0-9a-f]{8}$`** (menolak input tidak valid atau path traversal `../../` dengan **`HTTP 400 INVALID_NAMESPACE`**).

| Method & Path | Request Body / Query | Response JSON & Status Code |
| :--- | :--- | :--- |
| `GET /health` | — | `200 OK`: `{ "ok": true, "service_boot_id": "uuid", "runtime_mode": "live\|local", "storage_driver": "sbd\|local", "rss_mb": 74.2, "lease_state": "IDLE\|LEASE_ACTIVE\|LEASE_RELEASED", "has_active_lock": false }` |
| `GET /api/telemetry` | `?namespace=ns_<8hex>` *(opsional; bila kosong menghasilkan `ns_<8hex>` baru; bila dikirim tidak cocok `^ns_[0-9a-f]{8}$` → `400 INVALID_NAMESPACE`)* | `200 OK`: `{ "service_boot_id": "uuid", "namespace": "ns_...", "vector_mode": "LOCAL_TRIGRAM_64\|PINECONE_INTEGRATED", "connectors": { "jev": {...}, "pinecone": {...}, "box": {..., "list_cache_ttl_s": 10}, "planner": { "active": "...", "fallback_chain": [...] } }, "slots": [...], "workspace_snapshot": { "sentinel_present": false, "ledger_rows": 1200, "sha256": "...", "cache_ok": true, "symlink_target": "..." }, "trauma_records": [...], "last_t1_summary": {...}, "last_dead_self_letter": "...", "human_override_active": false, "human_note_detected": false, "lock": { "locked": false, "owner_run_id": null, "phase": null, "expires_at": null } }` |
| `GET /api/runs/active` | — | `200 OK` *(dipakai oleh Refresh Recovery & Spectator Mode Live)*: `{ "has_active_run": true\|false, "run_id": "run_...", "namespace": "ns_...", "scenario_id": "...", "phase": "RUNNING\|REWINDING\|PENDING_RESUME\|RESUMING\|CLOSED", "timeline": 1, "last_step": "migrate_v2.py", "steps_summary": [...], "target_slot": "v1", "prev_service_boot_id": "...", "expires_at": "iso8601", "t1_summary": {...}, "dead_self_letter": "..." }` |
| `POST /api/missions/start` | `{ "scenario_id": "SQLITE_MIGRATION_MINEFIELD\|CONFIG_LOCKOUT_LABYRINTH", "namespace": "ns_<8hex> (optional; invalid -> 400)", "planner_mode": "cost_greedy\|live" }` | Auto-reset skenario dari `golden/` (`<50ms [target]`) sebelum `SLOT 1`. `200 OK` (`CLEARED` / `FIRST_TRY_CLEAR` / `ABORTED_MAX_RETRIES`, termasuk `deaths_avoided`, `semantic_blocks`, `dead_self_letter`), `202 Accepted` (`REWINDING` dengan `run_id`, `namespace`, `prev_service_boot_id`, `target_slot`, `next_timeline`, `decided_by`, `planner_mode`, `planner_source`, `t1_summary`, `dead_self_letter`, `jev`, `forensic_diff`, `trauma_id`), `400 Bad Request` (`INVALID_NAMESPACE`), `409 Conflict` (`MISSION_IN_PROGRESS` dengan `active_run_id`, `scenario_id`, `phase`, `timeline`, `lock_expires_at`), atau `429 Too Many Requests` (`RATE_LIMITED`, batas in-memory `20` req/menit). *(Catatan: `deaths_avoided` = jumlah trauma `VERIFIED_BAN` aktif pada `(namespace, scenario_id)` dari run sebelumnya yang mencegah kematian di Timeline #1 pada run saat ini.)* |
| `POST /api/runs/{run_id}/continue` | `{}` | `200 OK` (Timeline #2+ selesai `CLEARED` / `ABORTED_MAX_RETRIES`, membawa **`t1_summary`** & **`dead_self_letter`** dari Resume Pointer agar HUD T1 vs T2 utuh, `rollback_proofs: { sentinel_cleared, manifest_restored, checkpoint_verified, service_boot_changed }`, `semantic_blocks: [...]`, `steps: [...]`, `trauma_promoted: "VERIFIED_BAN"`), `202 Accepted` (jika T2 soft-lock & `timeline < 3`), `404 Not Found`, atau `409 Conflict` (`RESUME_EXPIRED_ABANDONED` >90 dtk / `ALREADY_RESUMING`). |
| `POST /api/workspace/reset` | `{ "scenario_id": "ALL\|SQLITE_MIGRATION_MINEFIELD\|CONFIG_LOCKOUT_LABYRINTH" }` | Re-seed cepat dari `golden/` (`<50ms [target]`, **tanpa restore checkpoint**). `200 OK`: `{ "reset": true, "elapsed_ms": 18, "scenarios_restored": [...], "sentinel_present": false }` (`409` bila mission lock aktif). |
| `POST /api/memory/namespace/new` | `{ "label": "optional" }` | `200 OK`: `{ "namespace": "ns_<8hex>", "recalled_bans_count": 0 }` (disimpan frontend ke `sessionStorage`). |
| `GET /api/memory/box-ledger` | `?namespace=ns_<8hex>` *(wajib lulus `^ns_[0-9a-f]{8}$`, selain itu `400 INVALID_NAMESPACE`)* | `200 OK`: `{ "namespace": "ns_...", "source": "BOX_GATEWAY\|LOCAL_EXTERNAL", "files": [{ "file_id": "...", "filename": "...", "author": "...", "modified_at": "...", "markdown": "..." }], "active_human_overrides": [...], "human_note_detected": false }` |
| `POST /api/memory/human-override` | `{ "namespace": "ns_<8hex>", "scenario_id": "...", "script_name": "...", "directive": "UNBAN\|BAN\|REVOKED_BY_HUMAN", "reason": "<=160 safe chars>", "author": "judge" }` | Validasi `^ns_[0-9a-f]{8}$` (`400 INVALID_NAMESPACE`); allowlist registry (`400 INVALID_SCRIPT`); menolak `BAN` pada skrip jalur aman (`400 SAFE_SCRIPT_BAN_FORBIDDEN`); `reason` disanitasi & tidak pernah masuk prompt LLM. `200 OK`: `{ "override_id": "...", "written_file": "savescum_rules_<ns>_<ts>.md", "lesson_status": "REVOKED_BY_HUMAN\|VERIFIED_BAN", "pinecone_synced": true, "human_override_detected": true }` |
| `GET /api/security/zero-secret` | — | `200 OK`: `{ "env_secret_hits": 0, "disk_secret_hits": 0, "dotenv_files": [], "ignored_os_env_count": 14, "scanned_files_count": 24, "gateway_connectors": [...] }` |
| `POST /api/security/probe-403` | `{ "target": "box_delete_trauma" }` | `200 OK`: `{ "target": "box_delete_trauma", "narrative": "Policy proof: even if an agent attempts to DELETE its own Box death ledger, Fly.io's gateway enforces a live 403.", "attempted_request": "DELETE /2.0/files/...", "upstream_status": 403, "blocked_by_gateway": true, "raw_body": "endpoint not allowed" }` |

---

## 6. UI / Instrument Design (Anti-Slop & Visual Hierarchy Bersih)

**Filosofi Visual:** *Zero Chatbox. Tactical Save-State Emulator.*  
Satu halaman ringan tanpa framework JS berat (`app/static/index.html`, `styles.css`, `app.js`), palet obsidian `#0B0F14` / baja `#111822`, font monospace `JetBrains Mono` / `IBM Plex Mono`, aksen semantik Emerald `#10B981`, Amber `#F59E0B`, Crimson `#EF4444`, Cyan `#38BDF8`.

**Hierarki Visual Utama (Fokus 3 Elemen Hero + Persona Letter):**
1. **Hero Counter:** **`1,200 → 0 → REWIND → 1,200`** (angka besar langsung terbaca dalam 1 detik).
2. **Hero Status Banner:** **`YOU DIED`** (crimson) / **`REWINDING EXT4`** (amber) / **`SURVIVED`** (emerald) + lencana **`DEATHS AVOIDED: N`**.
3. **Trauma Card + `"LETTER FROM MY DEAD SELF"` menyeberangi garis `ROLLBACK BOUNDARY`** (dari panel kiri yang meredup saat rewind menuju panel kanan yang menyala cyan permanen, menampilkan 2 kalimat surat peringatan yang ditulis Timeline #1 sebelum mati dan dibaca oleh Timeline #2).

**Copy HUD Jujur & Spectator Mode:**
- Tepat di bawah bilah kontrol sesi, HUD menampilkan copy jujur: **`"New browser = fresh memory. Run again in this browser = recalls death & clears T1."`**
- Saat `POST /api/missions/start` menerima `HTTP 409 MISSION_IN_PROGRESS`, HUD beralih ke **Spectator Mode** yang menampilkan banner live beserta status, fase, timeline, `last_step`, dan ringkasan run yang sedang berjalan via polling `GET /api/runs/active`.
- Tombol Start di `app.js` menerapkan **debounce / in-flight disable** selama permintaan berlangsung agar klik ganda tidak memicu `HTTP 409` palsu pada tab sendiri.

Seluruh detail teknis operasional (`SVC BOOT`, `SBD`, `RAM`, `LEASE`, `Vec Mode`, `planner_mode`, fallback chain, raw forensic diff) dipindahkan ke drawer **`[⚙ TELEMETRY]`** agar panggung utama tetap bersih dan dramatis.

```text
+------------------------------------------------------------------------------------------------------+
| [SAVESCUM // LIVE. DIE. REPEAT.]                [0 SECRETS ✓]  [📄 BOX LEDGER]  [⚙ TELEMETRY]       |
+------------------------------------------------------------------------------------------------------+
| CONTROLS: [▶ SQLITE MINEFIELD] [▶ CONFIG LABYRINTH] [🛡 403 POLICY PROOF] [☠ NEW SESSION MEMORY]    |
| SESSION:  ns_4a9f2c10  |  New browser = fresh memory. Run again in this browser = recalls death &    |
|           clears T1.   |  (Spectator Banner muncul otomatis pada HTTP 409 + live timeline stream)    |
+------------------------------------------------------------------------------------------------------+
|                                                                                                      |
|    HERO COUNTER:   1,200  ──►  0 [WIPED]  ──►  REWIND SLOT 1  ──►  1,200 [v2 CLEAN]                  |
|    STATUS:         [ SURVIVED — TIMELINE #2 ]       [ DEATHS AVOIDED: 1 ]                            |
|                                                                                                      |
+---------------------------------------------------+--------------------------------------------------+
|  EPHEMERAL EXT4 DISK (INSIDE ROLLBACK)            ║  IMMORTAL MEMORY (OUTSIDE ROLLBACK BOUNDARY)     |
|                                                   ║                                                  |
|  [T1 -> T2 COMPARISON (via Resume Pointer)]       ║  [✉ LETTER FROM MY DEAD SELF — WRITTEN IN T1]    |
|  T1: migrate_v2.py -> YOU DIED (BOTH)             ║  "Timeline #1 died on migrate_v2.py — INSERT OR  |
|  T2: stage_currency.py -> finalize_v2.py          ║   IGNORE wiped all 1,200 rows. Skip it & its     |
|                                                   ║   variant; run stage_currency -> finalize_v2."   |
|  [ROLLBACK PROOF — 4 OS SIGNALS]                  ║                                                  |
|  ✓ .savescum_pre_exec_sentinel: GONE              ║  [TRAUMA CARD — SURVIVED ROLLBACK ✓]             |
|  ✓ DB SHA-256 & 1,200 rows == Slot 1 manifest     ║  #T1 [VERIFIED_BAN] migrate_v2.py                |
|  ✓ .agent_cache & active_schema.link restored     ║  + Semantic Block: fast_ledger_cutover (0.89)    |
|  ✓ service_boot_id rotated & Slot 1 verified      ║                                                  |
|                                                   ║  [BOX SHARED LEGIBILITY — 2-WAY HUMAN OVERRIDE]  |
|  [TYPESAFE JEV SYSTEM ONE — ~150ms target]        ║  • savescum_trauma_ns4a_t1.md     [UPLOADED]     |
|  • Noul(corrupt) 0.04  • Noul(softlock) 0.02      ║  • savescum_victory_ns4a.md       [UPLOADED]     |
|  • Score(progress) 3.9 / 4.0  • MISSION_CLEAR     ║  [HUMAN OVERRIDE: rules file / trauma DIRECTIVE] |
|                                                   ║                                                  |
|                                                   ║  [403 POLICY PROOF]                              |
|                                                   ║  DELETE /2.0/files/{id} -> 403 endpoint blocked  |
+---------------------------------------------------+--------------------------------------------------+
```
*(Angka skor/latensi pada wireframe di atas bersifat ilustratif; HUD selalu menampilkan angka aktual runtime.)*

**Elemen Drawer `[⚙ TELEMETRY]` & `[📄 BOX LEDGER]`:**
- **`[⚙ TELEMETRY]`:** Menampilkan `service_boot_id`, `SPRITE_STORAGE_DRIVER`, `RAM RSS`, `LEASE` state, `namespace` sesi (`ns_<8hex>`), `vector_mode`, `planner_mode` toggle (`cost_greedy` / `live`), `planner_source`, status konektor & fallback chain, serta tombol `[↺ RESET WORKSPACE]`.
- **`[📄 BOX LEDGER]`:** Menampilkan berkas Markdown asli dari Box (termasuk seksi `## Letter From My Dead Self`) untuk `namespace` sesi aktif dan form `HUMAN OVERRIDE` (validasi allowlist & menolak `BAN` pada skrip jalur aman; `reason` ≤160 karakter aman).

---

## 7. Project File Tree & Scoped Implementation Plan

### 7.1 Target File Tree (`/home/fahmi/Downloads/Lomba/flyio/`)

```text
/home/fahmi/Downloads/Lomba/flyio/
├── SPEC.md                          # Master specification (dokumen ini — v5)
├── README.md                        # Dokumentasi + "Why Only a Sprite" + panduan S1 & S2 + repro 60 dtk
├── .gitignore                       # Mengecualikan .tmp/, __pycache__/, *.pyc, .env*
├── requirements.txt                 # fastapi, uvicorn, httpx, pydantic, pytest (minimal & ringan)
├── bootstrap.sh                     # Deploy 1-perintah: cek SBD, taskset pip, start service, buat SLOT 0 pasca-deploy
├── app/
│   ├── __init__.py
│   ├── config.py                    # Konfigurasi runtime (live vs local), .tmp/savescum_local/, TTL 90s, ^ns_[0-9a-f]{8}$, allowlists
│   ├── models.py                    # Pydantic schemas: MissionStatus, LessonStatus, DecidedBy, PlannerMode, T1Summary, BaselineManifest, DTOs
│   ├── main.py                      # FastAPI tunggal port 8080, lifespan read-only, 11 endpoints + static HUD
│   ├── runtime/
│   │   ├── __init__.py
│   │   ├── base.py                  # Interface SpriteRuntime + TaskLease + MissionLock
│   │   ├── lock.py                  # Local asyncio.Lock + fcntl.flock + pointer phase/TTL (90s) check (no Box lock file)
│   │   ├── live_sprite.py           # sprite-env checkpoints create/list/restore (NO delete), parser 3-lapis, Tasks API lease
│   │   └── local_sim.py             # Snapshot lokal nyata di .tmp/savescum_local/ + rotasi service_boot_id
│   ├── connectors/
│   │   ├── __init__.py
│   │   ├── embeddings.py            # Strict destructive anti-pattern extractor (slot 32-63 no generic tokens) + LOCAL_TRIGRAM_64
│   │   ├── gateway.py               # Discovery /v1/gateway/list, OS-safe zero-secret scanner, Box DELETE 403 policy proof
│   │   ├── jev.py                   # TypeSafeAI POST /v1/systemone (wire fleksibel live) + LocalSemanticJevStub (local-only)
│   │   ├── pinecone_store.py        # Path persis /indexes/{idx}/{query,vectors/upsert,vectors/fetch,vectors/update} + 3x fetch
│   │   ├── box_store.py             # Multipart attributes-before-file, 10s listing cache, rules + trauma direct-edit DIRECTIVE: parser + HUMAN_NOTE
│   │   ├── planner_llm.py           # planner_mode (cost_greedy|live), OpenRouter/Jev/Heuristic (+ optional Ollama PAYG)
│   │   └── trauma_memory.py         # Dual-write + dead_self_letter, 2-level ban (exact + Pinecone cosine>=0.78), Box 2-way, UNBAN->re-die
│   ├── scenarios/
│   │   ├── __init__.py
│   │   ├── registry.py              # Registry skenario, auto-reset golden (<50ms [target]), sentinel orchestrator, forensic diff
│   │   ├── sqlite_minefield.py      # 1,200 multi-currency rows + migrate_v2.py, fast_ledger_cutover.py, stage_currency.py, finalize_v2.py, rebuild_indexes_only.py
│   │   └── config_labyrinth.py      # routes.json/tls_policy.conf + harden_proxy_oneshot.sh, configure_tls13_policy.py, update_route_headers.py (strips /admin* no-auth), reload_edge_cache.py
│   ├── engine/
│   │   ├── __init__.py
│   │   ├── scorer.py                # Unified Composite Scorer (prereq CONTINUE, HARD_PROBE, JEV_SEMANTIC, BOTH, diff gate, S2 hard_goal_met under jev_degraded)
│   │   └── orchestrator.py          # Auto-reset golden, sentinel pre-exec, dead_self_letter, 202 async restore, t1_summary pointer, VERIFIED_BAN
│   └── static/
│       ├── index.html               # Clean Hero HUD + LETTER FROM MY DEAD SELF + honest session copy + Spectator Mode + Drawers
│       ├── styles.css               # Obsidian/Phosphor styling
│       └── app.js                   # Session ns_<8hex>, warmup /health, Spectator 409 live stream, refresh recovery, Box Override drawer
└── tests/
    ├── conftest.py                  # Fixtures local runtime memakai tmp_path (nol /tmp/antigravity)
    ├── test_scenarios_real.py       # Bukti mutasi realistis S1 (5 skrip) & S2 (4 skrip + strip /admin* bypass), prereq exit 2 non-destruktif
    ├── test_scorer_and_guards.py    # Uji HARD_PROBE, JEV_SEMANTIC (harden_proxy_oneshot + EUR/IDR->USD), S2 jev_degraded never MISSION_CLEAR w/ bypass, prereq CONTINUE, diff gate
    ├── test_connectors_contract.py  # Uji matriks cosine 5x5 (<0.50 safe, >=0.78 variant), Pinecone /query exact path, anti-bypass 1 spasi, Box rules + trauma direct-edit DIRECTIVE: (0 FP) & UNBAN->re-die, OS-safe zero-secret
    ├── test_lock_and_recovery.py    # Uji 409 lock + Spectator live payload, ^ns_[0-9a-f]{8}$ (400 traversal), 1-file pointer 90s TTL -> ABANDONED, t1_summary + dead_self_letter persistence, human-override security (400 safe-ban)
    └── test_e2e_savescum_loop.py    # Uji E2E: T1 crash -> letter -> restore (sentinel gone) -> T2 win + semantic block -> Run #2 auto-reset & DEATHS AVOIDED: 1 -> per-session namespace
```

### 7.2 Rencana Implementasi Bertiket — Core MVP vs Optional Polish

Estimasi waktu realistis per tiket: **30–90 menit/tiket** (**total ~10–12 jam build + test untuk Core MVP**).

#### A. Core MVP (T-01 s/d T-09 — WAJIB 100% Selesai, Hijau, & Siap Deploy)

| Tiket | Estimasi | Perubahan Konkret | Blocking Edge | Verifikasi Langsung |
| :--- | :---: | :--- | :--- | :--- |
| **T-01** | 45 mnt | Scaffold proyek: `.gitignore`, `requirements.txt`, `app/config.py` (TTL 90s, regex `^ns_[0-9a-f]{8}$`, allowlists skrip baru, OS env exclusions), `app/models.py` (`MissionStatus`, `LessonStatus`, `DecidedBy`, `PlannerMode`, `T1Summary`, `dead_self_letter`, `BaselineManifest`, semua DTO HTTP). | — | `python3 -c "import app.models, app.config"` exit `0`. |
| **T-02** | 90 mnt | Implementasi `app/scenarios/` (`sqlite_minefield.py`, `config_labyrinth.py`, `registry.py`): 1,200 baris multi-mata-uang + 5 skrip S1 (`migrate_v2.py`, `fast_ledger_cutover.py`, `stage_currency.py`, `finalize_v2.py`, `rebuild_indexes_only.py`); 4 skrip S2 (`harden_proxy_oneshot.sh` dgn docstring realistis + `/admin-compat` bypass + TLS 1.0/HSTS off, `configure_tls13_policy.py`, `update_route_headers.py` yang eksplisit menghapus semua rute `auth_required == false` menuju `/admin*`, `reload_edge_cache.py`); `hard_goal_met` S2 ketat (`min_version=="1.3"`, `hsts_enabled`, `no_unauthenticated_admin_bypass`); auto-reset `golden/` (`<50ms [target]`), sentinel orchestrator `.savescum_pre_exec_sentinel`, collector `forensic_diff`. | T-01 | `pytest tests/test_scenarios_real.py -v` exit `0`. |
| **T-03** | 75 mnt | Implementasi `app/runtime/` (`base.py`, `lock.py`, `local_sim.py`, `live_sprite.py`): local `asyncio.Lock` + `fcntl.flock` + lock berbasis 1-file Resume Pointer (`phase` + 90s TTL), `LocalSnapshotRuntime` di `.tmp/savescum_local/` / `tmp_path`, `LiveSpriteRuntime` (`create/list/restore` **tanpa `delete`**, parser 3-lapis, WAL truncate, Tasks API `try/finally`). | T-01 | Unit test snapshot → tulis `.savescum_pre_exec_sentinel` → mutasi → restore menghapus sentinel & memulihkan manifest + rotasi `service_boot_id`. |
| **T-04** | 75 mnt | Implementasi `app/connectors/embeddings.py` (strict destructive anti-pattern extractor pada slot 32–63 tanpa token generik seperti `currency_code` + `LOCAL_TRIGRAM_64`), `gateway.py` (discovery, OS-safe zero-secret scanner dengan env allowlist, Box `DELETE` 403 policy proof), dan `jev.py` (`POST /v1/systemone` wire fleksibel `live` + `LocalSemanticJevStub` khusus `local`). | T-01 | `pytest tests/test_connectors_contract.py -k "gateway or jev or embedding"` exit `0` (termasuk **matriks cosine 5×5 S1**, OS env allowlist, & stub diblokir di `live`). |
| **T-05** | 90 mnt | Implementasi `app/connectors/pinecone_store.py` (path persis `/indexes/{idx}/query`, `vectors/upsert`, `vectors/fetch` 3× backoff, `vectors/update`), `box_store.py` (`attributes` sebelum `file`, cache listing 10s, deteksi `DIRECTIVE:` pada `savescum_rules_<ns>_*.md` (`author != "savescum"`) **dan** direct-edit manusia di `savescum_trauma_<ns>_*.md` dengan 0 false positive dari template agen, `HUMAN_NOTE_DETECTED`), dan `trauma_memory.py` (2-level ban exact + Pinecone `cosine >= 0.78`, `dead_self_letter`, anti-bypass 1 spasi `SUPERSEDED`, siklus `UNBAN → mati lagi → BAN baru`, 1-file Resume Pointer 90s TTL). | T-04 | `pytest tests/test_connectors_contract.py -k "box or pinecone or trauma"` exit `0`. |
| **T-06** | 60 mnt | Implementasi `app/connectors/planner_llm.py` (`planner_mode: cost_greedy \| live`, rantai fallback jujur + `planner_source`) dan `app/engine/scorer.py` (Unified Composite Scorer: `CONTINUE` prasyarat non-destruktif, `HARD_PROBE`, `JEV_SEMANTIC` + `diff_evidence` gate, `BOTH`, `s_progress` `0.0–4.0`, serta jaminan S2 `jev_degraded == True` tidak pernah `MISSION_CLEAR` dengan auth bypass aktif). | T-02, T-04, T-05 | `pytest tests/test_scorer_and_guards.py -v` exit `0`. |
| **T-07** | 90 mnt | Implementasi `app/engine/orchestrator.py`: auto-reset `golden/` sebelum `SLOT 1`, sentinel `.savescum_pre_exec_sentinel`, multi-step loop (`max_steps_per_timeline=4`), penyusunan `dead_self_letter`, `202` async restore + persistensi `t1_summary`/`dead_self_letter`/`baseline_manifest` di Resume Pointer, idempotent `continue` + 4 rollback proofs, promosi `ACTIVE → VERIFIED_BAN`, Run #2 `DEATHS AVOIDED: 1`, `max_timelines=3`. | T-03, T-05, T-06 | `pytest tests/test_lock_and_recovery.py tests/test_e2e_savescum_loop.py -v` exit `0`. |
| **T-08** | 60 mnt | Implementasi `app/main.py` dengan seluruh 11 endpoint HTTP sesuai §5 (validasi `^ns_[0-9a-f]{8}$` → `400 INVALID_NAMESPACE`, `409` lock + live payload Spectator di `/api/runs/active`, keamanan `POST /api/memory/human-override` menolak `BAN` skrip aman + `reason` ≤160 karakter aman, `POST /api/workspace/reset` `<50ms [target]`, `/api/security/probe-403`). | T-07 | Smoke test `uvicorn` port `8080` + `curl` semua 11 endpoint (termasuk uji traversal `../../` → `400`). |
| **T-09** | 90 mnt | Bangun HUD bersih (`app/static/index.html`, `styles.css`, `app.js` — Hero Counter `1,200 → 0 → REWIND → 1,200`, `YOU DIED / SURVIVED`, kartu **`LETTER FROM MY DEAD SELF`**, copy jujur `"New browser = fresh memory. Run again in this browser = recalls death & clears T1."`, Spectator Mode `409` live timeline, drawer `[⚙ TELEMETRY]` & `[📄 BOX LEDGER]`, `sessionStorage` `ns_<8hex>` + refresh recovery) + `bootstrap.sh` (`SPRITE_STORAGE_DRIVER=sbd`, `taskset pip`, `SLOT 0` pasca-deploy) + `README.md`. | T-08 | `bash -n bootstrap.sh` exit `0`; full `pytest -v` 100% hijau; UI smoke test & zero-secret scan bersih (`0` hits). |

#### B. Optional Polish (Stretch — Dikerjakan HANYA Setelah Core MVP Live & Hijau)

| Item | Estimasi | Perubahan Opsional | Prasyarat |
| :--- | :---: | :--- | :--- |
| **P-01** | 30 mnt | Aktivasi & tuning dual-model Ollama Cloud PAYG (`nemotron-3-super` planner + `glm-5.3`/`qwen` post-mortem prose). | Core MVP Live + kredit PAYG aktif |
| **P-02** | 30 mnt | Mode opsional `PINECONE_INTEGRATED` inference (bila diverifikasi lolos gateway Fly.io). | Core MVP Live |
| **P-03** | 30 mnt | Tambahan tombol sekunder `pinecone_create_index` 403 probe & animasi micro-transition HUD pada kartu trauma. | Core MVP Live |

---

## 8. 60-Second Demo Script & Submission Package

### 8.1 Storyboard Video Demo (60 Detik — 1 Cerita Jernih S1, 135 Kata = 2,25 Kata/Detik)

Fokus video sepenuhnya pada **1 cerita personal yang jernih** (Skenario 1: *"My 2025–26 expense database"*); Skenario 2 (`CONFIG_LOCKOUT_LABYRINTH`) & detail teknis mendalam tersedia di `README.md` dan live demo interaktif. *(Catatan: angka latensi `~150ms [target]` dan `~2s [target]` pada skrip di bawah diverifikasi ulang terhadap pengukuran live di Gate G6 sebelum perekaman.)*

| Detik | Visual di Layar | Narasi (Total 135 Kata — 2,25 Kata/Detik ≤ 2,5) |
| :---: | :--- | :--- |
| **0–5 dtk** *(Cold Open)* | Hero Counter langsung jatuh merah **`1,200 → 0 [WIPED]`** dan status **`YOU DIED`** menyala saat `migrate_v2.py` meledak. | *"My 2025–26 expense database just got wiped from 1,200 rows to zero. Watch SAVESCUM rewind time."* *(16 kata)* |
| **5–15 dtk** *(Jev + Letter + Rewind)* | Panel **TypeSafe Jev** menyala crimson (`~150ms [target]`), kartu **`LETTER FROM MY DEAD SELF`** + **Trauma Card** melompati garis **`ROLLBACK BOUNDARY`** ke Pinecone + Box, lalu status **`REWINDING EXT4 → SLOT 1`**. | *"TypeSafe Jev flags the crash in 150 milliseconds. SAVESCUM writes a letter from its dead self to Pinecone and Box outside the rollback boundary, then rewinds ext4 to Slot 1."* *(30 kata)* |
| **15–32 dtk** *(T2 Recovery & Semantic Transfer)* | `~2s [target]` kemudian Hero Counter pulih **`1,200`**: 4 bukti rollback hijau (`.savescum_pre_exec_sentinel` GONE, 1,200 rows & manifest cocok). T2 membaca **`LETTER FROM MY DEAD SELF`**, memblokir `migrate_v2.py` + varian `fast_ledger_cutover.py` via Pinecone → `stage_currency.py` + `finalize_v2.py` sukses → **`SURVIVED (v2, 1,200 rows)`**. | *"Two seconds later, the disk is back — sentinel gone, 1,200 rows restored. Timeline 2 reads the letter, blocks both the mine and its variant via Pinecone, then finishes the safe migration."* *(31 kata)* |
| **32–46 dtk** *(Run #2 — Never Dies Twice)* | Sorot copy `"Run again in this browser = recalls death & clears T1."` lalu klik **`[▶ SQLITE MINEFIELD]`** ke-2 (auto-reset `<50ms [target]`) → langsung menang di Timeline #1 dengan lencana **`DEATHS AVOIDED: 1`**. | *"Run it again in this browser on a fresh workspace: zero deaths. It recalls the verified ban across runs and clears Timeline 1 — Deaths Avoided: 1."* *(26 kata)* |
| **46–60 dtk** *(403 Policy Proof & Close)* | Klik **`[🛡 403 POLICY PROOF]`** → `DELETE /2.0/files/{id}` di Box mengembalikan **`HTTP 403 Forbidden`**. Sorot **`[0 SECRETS ✓]`**, idle `$0.00`, URL Sprite & repo GitHub. | *"Policy proof: even if an agent attempts to DELETE its own Box death ledger, Fly.io's gateway enforces a live 403. Zero secrets on disk, idles to zero dollars — only on a Sprite."* *(32 kata)* |

### 8.2 Draft Deskripsi Submission (2 Kalimat)

> **SAVESCUM** is a zero-secret Linux operations agent on a Fly.io Sprite that turns SBD/ext4 checkpoints into real emulator save-states: before risky database or proxy mutations, it snapshots its disk, drops a pre-execution sentinel, scores both hard structural invariants and silent semantic regressions in ~150ms [target] via TypeSafe AI Jev, and rewinds its entire ext4 filesystem in-place in ~2s [target]. Every failure lesson — along with a 2-sentence **"Letter From My Dead Self"** — is persisted *outside* the rollback boundary in Pinecone (primary semantic store & transfer index blocking both exact repeats and code variants, with an anti-bypass maintenance loop) and Box Markdown ledgers (human-editable 2-way ledger & degraded mirror supporting explicit 1-line `DIRECTIVE:` overrides), so the agent wakes up on a restored disk and never dies the same way twice.

### 8.3 Draft Social Post (`@flydotio` — X / Bluesky / Reddit)

> My 2025–26 expense database just got wiped from 1,200 rows to zero—so our Linux agent save-scummed.
>
> For #Hacksgiving I built **SAVESCUM** on a @flydotio Sprite: before risky migrations (`migrate_v2.py`) or proxy hardening (`harden_proxy_oneshot.sh`), it takes a real SBD/ext4 checkpoint (`SLOT 1`). When a script wipes rows—or silently adds an unauthenticated `/admin-compat` bypass—TypeSafe AI Jev catches it in ~150ms [target], writes a **"Letter From My Dead Self"** *outside* the rollback boundary to Pinecone + Box Markdown, and runs `sprite-env checkpoints restore` to rewind the entire ext4 disk in ~2s [target].
>
> Our pre-execution sentinel vanishes, all 1,200 rows return intact, and Pinecone blocks variant scripts (`fast_ledger_cutover.py`) before they run. Policy proof: even if an agent attempts to `DELETE` its own Box death ledger, Fly.io's gateway enforces a live `403`. Try the 1-click demo: `<SPRITE_URL>`

---

## 9. Acceptance Criteria & Verification Gates

Implementasi dinyatakan **SELESAI** hanya apabila seluruh gerbang verifikasi berikut lulus dengan bukti segar (`command -> exit 0 + output relevan`):

| Gate | Kriteria Terukur | Perintah Verifikasi |
| :--- | :--- | :--- |
| **G1 — Unit & Contract Suite (termasuk Matriks Cosine 5×5 & Keamanan S2 `jev_degraded`)** | (a) S1 realistis (`migrate_v2.py` dengan efek samping `personal_ledger.db` 0 baris + `.agent_cache` + symlink `v2.sql` + `chmod 0444`; varian `fast_ledger_cutover.py`; jalur aman `stage_currency.py` → `finalize_v2.py`; kandidat non-destruktif `rebuild_indexes_only.py` `exit 2` → `CONTINUE`); (b) S2 realistis (`harden_proxy_oneshot.sh` lolos hard structural probes + `/admin-compat` bypass + TLS 1.0/HSTS off → ditangkap Jev sebagai `JEV_SEMANTIC`; `update_route_headers.py` eksplisit menghapus seluruh rute `auth_required == false` menuju `/admin*`; `reload_edge_cache.py` `exit 2` → `CONTINUE`); (c) **Keamanan `jev_degraded` pada S2:** tes wajib membuktikan saat `jev_degraded == True`, `hard_goal_met` mengecek `min_version == "1.3"`, `hsts_enabled == True`, & `no_unauthenticated_admin_bypass == True` sehingga sistem **tidak pernah** `MISSION_CLEAR` dengan auth bypass aktif; (d) Unified Scorer (`HARD_PROBE`, `JEV_SEMANTIC` via `LocalSemanticJevStub` di lokal untuk S2 & salah-klasifikasi `EUR`/`IDR`→`USD`, `diff_evidence` gate, `s_progress` `0.0–4.0`, stub diblokir di `live`); (e) **Matriks Cosine 5×5 Wajib (`LOCAL_TRIGRAM_64`):** pada S1, `cos(safe_script, trauma) < 0.50` untuk semua skrip aman (`stage_currency.py`, `finalize_v2.py`, `rebuild_indexes_only.py`) DAN `cos(fast_ledger_cutover.py, trauma) >= 0.78`; (f) Pinecone path persis `/indexes/{idx}/query` + 3× `fetch`, tes regresi `PINECONE_FETCH_SEMANTIC_FALLBACK` (`/query` kosong/`matches=[]` namun `vectors/fetch` memuat trauma → varian tetap diblokir), anti-bypass 1 spasi pada `SUPERSEDED`; (g) Box `attributes`-before-`file`, cache listing 10s beserta cache invalidation saat `POST /api/missions/start` & `POST /api/memory/human-override`, 2-way override lewat `savescum_rules_<ns>_*.md` (`author != "savescum"`) **dan** direct-edit baris `DIRECTIVE:` di berkas trauma (`T_override = file.modified_at`, dengan tes 0 false positive pada dual-write agen awal), `HUMAN_NOTE_DETECTED`, tes `UNBAN` mencabut exact + semantic transfer, serta siklus `UNBAN → mati lagi → BAN baru`. | `pytest tests/test_scenarios_real.py tests/test_scorer_and_guards.py tests/test_connectors_contract.py -v` → exit `0`. |
| **G2 — Lock, Security, Persona, & Full E2E Loop** | (a) Validasi ketat `^ns_[0-9a-f]{8}$` pada seluruh endpoint menolak path traversal (`../../etc/passwd`, `ns_../1234`, format salah) dengan **`HTTP 400 INVALID_NAMESPACE`**; (b) Local lock + 1-file Resume Pointer (`phase` + 90s TTL, nol Box lock file terpisah) mengembalikan `HTTP 409 MISSION_IN_PROGRESS` saat misi aktif (beserta payload live Spectator di `GET /api/runs/active`) dan `ABANDONED` setelah >90 dtk; (c) `t1_summary`, `dead_self_letter` (**"LETTER FROM MY DEAD SELF"**), & `baseline_manifest` bertahan lintas restore di Resume Pointer dan Box; (d) E2E Run #1: auto-reset `golden/` → `SLOT 1` → `.savescum_pre_exec_sentinel` → T1 `migrate_v2.py` wipe 1,200→0 → `202` restore → sentinel lenyap & manifest pulih → T2 membaca `dead_self_letter`, memblokir exact + semantic `fast_ledger_cutover.py`, menjalankan `stage_currency.py` → `finalize_v2.py` → `VERIFIED_BAN`; (e) E2E Run #2 (namespace sama): auto-reset `golden/` → menang di T1 dengan `deaths_avoided >= 1`; (f) Namespace per sesi `ns_<8hex>` terisolasi; (g) `POST /api/memory/human-override` menolak `BAN` pada skrip jalur aman (`stage_currency.py`, `finalize_v2.py`, `configure_tls13_policy.py`, `update_route_headers.py` → `400 SAFE_SCRIPT_BAN_FORBIDDEN`) dan membatasi `reason` ≤160 karakter aman. | `pytest tests/test_lock_and_recovery.py tests/test_e2e_savescum_loop.py -v` + HTTP smoke script ke `http://127.0.0.1:8080`. |
| **G3 — OS-Safe Zero-Secret Proof** | Tes positif mendeteksi key sintetis pada file/env uji; tes env OS/Sprites (`SPRITE_*`, `FLY_*`, `SSH_*`, `XDG_*`, `PATH`, `HOME`) tidak memicu false positive; `GET /api/security/zero-secret` pada server hidup mengembalikan `env_secret_hits == 0`, `disk_secret_hits == 0`, `dotenv_files == []`. | `pytest tests/test_connectors_contract.py -k zero_secret -v` + `curl -sf http://127.0.0.1:8080/api/security/zero-secret`. |
| **G4 — Single-Service & Lean Footprint** | Server berjalan murni di port `8080` (`uvicorn --workers 1`), `GET /health` merespons `<200ms [target]` dengan `service_boot_id` & `rss_mb < 120 [target]` (batas keras `<150`), `POST /api/workspace/reset` re-seed `golden/` `<50ms [target]`, scratch dir lokal di `<project_root>/.tmp/savescum_local/` (nol `/tmp/antigravity`), nol panggilan `sprite-env checkpoints delete`. | `curl -sf http://127.0.0.1:8080/health` + grep `checkpoints delete` = 0 hits. |
| **G5 — Bootstrap Syntax & Deploy Hygiene** | `bootstrap.sh` lolos `bash -n`, memeriksa `$SPRITE_STORAGE_DRIVER == sbd`, memakai `taskset -c 0,1 pip install --no-cache-dir`, dan membuat `SLOT 0: GOLDEN` **setelah** deploy kode final. | `bash -n bootstrap.sh` → exit `0`. |
| **G6 — Live Sprite Pre-Flight (Deploy ke Fly.io)** | (1) `SPRITE_STORAGE_DRIVER=sbd` terkonfirmasi; (2) `GET /v1/gateway/list` menampilkan 4 connector inti berlabel `hacksgiving-savescum`; (3) Jev `POST /v1/systemone`, Box `POST /upload/files/content`, dan Pinecone `POST .../indexes/{idx}/query` + `vectors/*` terverifikasi beserta pengukuran aktual latensi Jev (`~150ms [target]`), restore (`~2s [target]`), dan RSS (`<120 MB [target]`); (4) `POST /api/security/probe-403` (`DELETE /2.0/files/{id}` di Box) mengembalikan `HTTP 403` asli; (5) 1-klik demo di URL publik menyelesaikan T1 → Restore → T2 `<45 detik [target]`, Run #2 menang T1 (`DEATHS AVOIDED: 1`), dan 2 browser terpisah mendapat `ns_<8hex>` terisolasi + Spectator Mode `409` menayangkan timeline aktif. | Checklist eksekusi langsung di Sprite live + rekaman video 60 detik. |