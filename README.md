# SalaryScope TW

**Big Data Systems · Final Project · Spring 2026 · National Taiwan University**
**Student:** B12902011
**Report:** [`report/B12902011.pdf`](report/B12902011.pdf)

A data-monetization MVP that aggregates Taiwanese software-engineer
salary disclosures from PTT `Soft_Job` and live job-postings from
`104.com.tw`, normalizes them to annual TWD, and serves the result
through a JSON API and a Streamlit dashboard.

---

## Target customer

Taiwan-based software engineers (0–8 years YOE) preparing for job-hopping
or salary negotiations who currently rely on noisy PTT threads and
outdated word-of-mouth to benchmark their offers.

## Architecture

```
[PTT Soft_Job] ──┐
                 ├─► crawler/ ─► data/raw/*.jsonl ─► processor/etl.py ─► data/processed/salary.db
[104 jobs API] ──┘                                                          │
                                                                            ├─► api/        (FastAPI)
                                                                            └─► dashboard/  (Streamlit)
```

See `report/B12902011.pdf` §3.1 for the full TikZ architecture diagram.

## Project layout

```
.
├── crawler/             # ingestion scripts (PTT, 104)
├── processor/           # ETL: clean, normalize, aggregate
├── api/                 # FastAPI service
├── dashboard/           # Streamlit dashboard
├── data/
│   ├── raw/
│   │   └── sample/      # 50 PTT + 120 104 records for instant demo
│   └── processed/       # SQLite database (built by ETL)
├── report/              # final PDF + LaTeX source
├── requirements.txt
└── README.md
```

## Requirements

- **Python 3.10+** (uses `X | None` union syntax and `from __future__ import annotations`)
- Tested on macOS 14 (Apple Silicon) and Linux. Should work on Windows
  in a venv; the crawlers use plain `requests`, no platform-specific deps.
- Network reachable to `ptt.cc` and `104.com.tw` (only required when
  running the live crawlers — sample-data path needs no network)

## Quick start

### Option A — instant demo with bundled sample data (recommended for grading)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# Use the 170-record sample bundled in the repo
mkdir -p data/raw data/processed
cp data/raw/sample/*.jsonl data/raw/

# Build SQLite + percentile aggregates
python -m processor.etl

# Serve (in two terminals)
uvicorn api.main:app --port 8000     # API on :8000  – see GET / for endpoints
streamlit run dashboard/app.py        # Dashboard on :8501
```

The bundled sample produces enough rows to populate every API endpoint
and every dashboard page.

### Option B — full pipeline against live sources

Replace the `cp` step above with the live crawlers:

```bash
python -m crawler.ptt_softjob --pages 60   # ≈ 5 minutes, polite 1 req/sec
python -m crawler.job104       --pages 3   # ≈ 5 minutes across 10 keywords
python -m processor.etl                    # ETL re-runs
```

The crawlers append to `data/raw/*.jsonl` (overwriting on each run);
ETL rebuilds `data/processed/salary.db` from whatever is present.

## Endpoints (after `uvicorn`)

```
GET /                         # endpoint index
GET /meta/summary             # totals, source/role distribution
GET /salary/by-role?role=backend&yoe_min=3&yoe_max=5
GET /salary/by-company?company=台
GET /trends?role=backend
GET /skills/demand?top=20
```

## Data ethics

- PTT scraping uses publicly readable boards, with a 1 req/sec rate
  limit and `over18=1` cookie convention. We respect `robots.txt`.
- 104 ingestion uses the public mobile search endpoint
  (`/jobs/search/api/jobs`); no authentication is bypassed.
- No personal data (resumes, emails, phones) is collected or stored;
  only public job-title / company / salary / location fields plus
  PTT post pseudonyms (kept in `raw_ptt` only, never surfaced in
  aggregates).

## License

Code released under MIT for grading purposes; downstream commercial
use of collected text is subject to source platforms' Terms of
Service.
