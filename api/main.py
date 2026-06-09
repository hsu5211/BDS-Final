"""FastAPI service exposing aggregated salary data.

Run:
    uvicorn api.main:app --reload --port 8000
"""
from __future__ import annotations

import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

DB_PATH = Path("data/processed/salary.db")

app = FastAPI(
    title="SalaryScope TW API",
    description="Taiwan software engineer salary intelligence",
    version="0.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def db() -> sqlite3.Connection:
    if not DB_PATH.exists():
        raise HTTPException(
            status_code=503,
            detail=f"database not built; run `python -m processor.etl` first",
        )
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _percentiles(values: list[int]) -> dict[str, int | None]:
    if not values:
        return {"p25": None, "p50": None, "p75": None}
    s = sorted(values)
    n = len(s)
    def pct(p: float) -> int:
        return s[max(0, min(n - 1, int(round(p * (n - 1)))))]
    return {"p25": pct(0.25), "p50": pct(0.5), "p75": pct(0.75)}


@app.get("/")
def root() -> dict[str, Any]:
    return {
        "service": "SalaryScope TW",
        "endpoints": [
            "/salary/by-role?role=backend&yoe_min=3&yoe_max=5",
            "/salary/by-company?company=台積電",
            "/trends?role=backend",
            "/skills/demand?top=20",
            "/meta/summary",
        ],
    }


@app.get("/meta/summary")
def summary() -> dict[str, Any]:
    conn = db()
    total = conn.execute("SELECT COUNT(*) FROM salary_records").fetchone()[0]
    by_src = {r["source"]: r["c"] for r in conn.execute(
        "SELECT source, COUNT(*) AS c FROM salary_records GROUP BY source"
    )}
    by_role = {r["role"]: r["c"] for r in conn.execute(
        "SELECT role, COUNT(*) AS c FROM salary_records GROUP BY role ORDER BY c DESC"
    )}
    conn.close()
    return {"total_records": total, "by_source": by_src, "by_role": by_role}


@app.get("/salary/by-role")
def by_role(
    role: str = Query(..., description="backend / frontend / data / devops / ..."),
    yoe_min: float | None = None,
    yoe_max: float | None = None,
    source: str | None = Query(None, description="filter by source: ptt | 104"),
) -> dict[str, Any]:
    conn = db()
    sql = "SELECT annual_mid, annual_low, annual_high, yoe, company FROM salary_records WHERE role = ? AND annual_mid IS NOT NULL"
    params: list[Any] = [role]
    if yoe_min is not None:
        sql += " AND yoe >= ?"; params.append(yoe_min)
    if yoe_max is not None:
        sql += " AND yoe <= ?"; params.append(yoe_max)
    if source:
        sql += " AND source = ?"; params.append(source)
    rows = conn.execute(sql, params).fetchall()
    conn.close()

    mids = [r["annual_mid"] for r in rows]
    pct = _percentiles(mids)
    return {
        "role": role,
        "filters": {"yoe_min": yoe_min, "yoe_max": yoe_max, "source": source},
        "n": len(mids),
        "annual_twd": pct,
        "samples": [
            {"annual_mid": r["annual_mid"], "annual_low": r["annual_low"],
             "annual_high": r["annual_high"], "yoe": r["yoe"], "company": r["company"]}
            for r in rows[:50]
        ],
    }


@app.get("/salary/by-company")
def by_company(company: str = Query(..., description="company name or fragment")) -> dict[str, Any]:
    conn = db()
    rows = conn.execute(
        "SELECT role, annual_mid, annual_low, annual_high, yoe, ref_url, raw_text "
        "FROM salary_records WHERE company LIKE ? AND annual_mid IS NOT NULL",
        (f"%{company}%",),
    ).fetchall()
    conn.close()
    mids = [r["annual_mid"] for r in rows]
    return {
        "company_filter": company,
        "n": len(rows),
        "annual_twd": _percentiles(mids),
        "by_role": dict(Counter(r["role"] for r in rows)),
        "samples": [
            {"role": r["role"], "annual_mid": r["annual_mid"], "yoe": r["yoe"],
             "title": r["raw_text"], "url": r["ref_url"]}
            for r in rows[:50]
        ],
    }


@app.get("/trends")
def trends(role: str | None = None) -> dict[str, Any]:
    """Monthly median annual salary by posted month."""
    conn = db()
    sql = """
        SELECT substr(posted_at, 1, 6) AS ym, annual_mid
        FROM salary_records
        WHERE annual_mid IS NOT NULL AND posted_at IS NOT NULL AND length(posted_at) >= 6
    """
    params: list[Any] = []
    if role:
        sql += " AND role = ?"; params.append(role)
    rows = conn.execute(sql, params).fetchall()
    conn.close()

    by_month: dict[str, list[int]] = {}
    for r in rows:
        by_month.setdefault(r["ym"], []).append(r["annual_mid"])
    series = []
    for ym in sorted(by_month):
        vals = by_month[ym]
        series.append({"month": ym, "n": len(vals), **_percentiles(vals)})
    return {"role": role, "series": series}


@app.get("/skills/demand")
def skills_demand(top: int = 20) -> dict[str, Any]:
    conn = db()
    rows = conn.execute(
        "SELECT skills, annual_mid FROM salary_records WHERE skills IS NOT NULL AND skills <> ''"
    ).fetchall()
    conn.close()

    counter: Counter[str] = Counter()
    salary_by_skill: dict[str, list[int]] = {}
    for r in rows:
        for s in r["skills"].split(","):
            s = s.strip()
            if not s:
                continue
            counter[s] += 1
            if r["annual_mid"]:
                salary_by_skill.setdefault(s, []).append(r["annual_mid"])

    items = []
    for skill, count in counter.most_common(top):
        vals = salary_by_skill.get(skill, [])
        med = sorted(vals)[len(vals) // 2] if vals else None
        items.append({"skill": skill, "mentions": count, "median_annual_twd": med})
    return {"total_skills": len(counter), "items": items}
