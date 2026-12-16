# job-scout-bot

Serverless multilingual job scout and Discord bot built for Cybersecurity and Mechanical Engineering internships across Helsinki, Ho Chi Minh City, and Hanoi, with runtime controls to widen to junior or full-time roles later. Runs on Modal with a shared Turso database and zero LLM API spend at runtime.

## Key Architectural Decisions and Tradeoffs

- **Zero-LLM deterministic ranking vs. LLM runtime calls:** Running an LLM on every scraped posting adds recurring token cost, latency, and quota upkeep. Instead, the pipeline combines multilingual keyword dictionaries, rule-based language and duration filters, Okapi BM25, and Rocchio relevance feedback. A `JobScorer` protocol keeps the door open for local ONNX embeddings later without refactoring.
- **Hybrid sourcing (official ATS APIs + Gmail IMAP) vs. aggregator scraping:** Consumer job boards and university portals (LinkedIn, Indeed, Aalto JobTeaser, and Duunitori from cloud IPs) gate behind SSO or WAF blocks. Querying public ATS JSON/RSS endpoints directly (Workday CXS, SmartRecruiters, Greenhouse, Lever, Ashby, Teamtailor) covers target employers cleanly, while read-only Gmail IMAP ingestion (`BODY.PEEK[]`) pulls native email alerts from gated boards without fighting anti-bot checks or marking personal emails as read.
- **Serverless Discord HTTP Interactions vs. 24/7 WebSocket bot:** Keeping a persistent `discord.py` gateway container online wastes compute when idle. Serving an Ed25519-verified FastAPI `/interactions` endpoint on Modal scales to zero between commands. Because Discord enforces a 3-second reply timeout, the endpoint uses Modal CPU memory snapshots for fast cold boots, one-time schema initialization per container, and FastAPI `BackgroundTasks` for `/scout-now` (followed by an in-place webhook PATCH once the background scout finishes).
- **Turso libSQL HTTP pipeline vs. native DB drivers and per-row queries:** Calling Turso's `/v2/pipeline` HTTP API via `httpx` (with local SQLite fallback) avoids cross-platform native driver issues between Windows and Modal Linux. Batching seen-hash lookups and inserts into bulk pipeline requests reduced full scout runs from ~2m15s to ~12s while staying under 1% of Turso and Modal free tiers.
- **Decoupling logistics from preference feedback:** Discord job cards expose three separate feedback buttons: `Relevant` (`+1`), `Wrong Role` (`-1`), and `Timing / Length` (`0`). Recording logistical skips as neutral (`0`) lets users dismiss roles with incompatible duration (such as 6-month contracts during a 3-month summer break) without penalizing that company or domain in preference learning.

## Algorithms and Tools Combined

- **Okapi BM25 (`k1=1.5`, `b=0.75`):** Pure-Python implementation in `src/job_scout/matching/bm25.py` fitted per batch so rare technical skills (`solidworks`, `ansys`, `wireshark`, `pentest`) carry higher IDF weight than generic terms and verbose descriptions do not inflate scores.
- **Rocchio Relevance Feedback:** Pure-Python TF-IDF centroid shift (`src/job_scout/matching/bm25.py`) built from Discord button clicks, applying a bounded `-15` to `+15` score adjustment (`liked` centroid minus `disliked` centroid, ignoring `0` logistics skips). Starts adapting after ~5 to 10 labeled postings with zero external ML dependencies.
- **Fuzzy Cross-Source Deduplication:** `src/job_scout/matching/dedupe.py` combines exact canonical URL hashing with company-suffix normalization (`Oy`, `Oyj`, `Ltd`, `Vietnam`, `Suomi`, etc.) and title token Jaccard similarity (`>= 0.72`) against recent seen jobs to suppress duplicates across ATS feeds, public boards, and email alerts.
- **Multilingual Language, Seniority, and Duration Heuristics (EN / FI / VI):**
  - Offline stopword and diacritic language detection with strict Finnish-requirement precedence (filters bilingual "English and Finnish" requirements unless Finnish is explicitly marked optional).
  - Word-boundary seniority classification (`intern`, `thesis`, `student`, `junior`, `fulltime`, `senior`) toggleable via `/set-level`.
  - Multilingual duration extraction (`src/job_scout/matching/duration.py`) parsing English, Finnish (`kk`, `kuukautta`), and Vietnamese (`tháng`) durations against a configurable `max_intern_months` threshold.
- **Core Stack:** Python 3.11+, FastAPI, PyNaCl (Ed25519), httpx, BeautifulSoup4 (`schema.org/JobPosting` JSON-LD, RSS XML, and MIME email parsing), Pydantic v2, Typer, Turso (libSQL HTTP) / SQLite, Modal (2-hour cron + memory-snapshotted ASGI app).

## Discord Slash Commands

- `/add-search`: Create a saved search (`cybersecurity`, `mechanical`, or `any`) with custom keywords, locations, levels, and minimum score.
- `/list`: View saved searches, active filters, and collected feedback stats.
- `/remove` / `/pause`: Delete a search or pause/resume one search or all scouting.
- `/set-level`: Switch allowed seniority levels (default `intern,thesis,student`; widen to `intern,junior,fulltime` anytime).
- `/filters`: Toggle `helsinki_english_only`, `max_intern_months` (default `4`; `0` disables), `min_score`, and excluded keywords.
- `/scout-now`: Trigger an on-demand scout cycle with an in-place completion summary.

## Quickstart

1. **Install and test locally:**
   ```bash
   python -m venv .venv
   pip install -e ".[dev,modal]"
   pytest
   ```
2. **Configure environment:** Copy `.env.example` to `.env` and fill in Discord credentials, Turso URL/token (optional; defaults to local SQLite), and Gmail App Password for IMAP alert ingestion. Tune skills and company boards in `config/profile.yaml`, `config/keywords.yaml`, and `config/ats_targets.yaml`.
3. **Verify and register Discord commands:**
   ```bash
   job-scout doctor
   job-scout register-commands
   job-scout run --dry-run --no-email
   ```
4. **Deploy serverless on Modal:**
   ```bash
   modal setup
   python scripts/sync_modal_secrets.py
   modal deploy deploy/modal_app.py
   ```
   Paste `<modal-endpoint-url>/interactions` into Discord Developer Portal -> General Information -> Interactions Endpoint URL. Run `job-scout local` anytime if you prefer local polling as a fallback.
