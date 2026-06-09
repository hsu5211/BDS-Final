"""ETL: PTT + 104 raw JSONL -> SQLite (data/processed/salary.db).

Schema:
  raw_ptt(url, title, author, board, posted_at, content, ip)
  raw_104(job_no, job_name, cust_name, salary_low, salary_high, salary_desc,
          job_addr, period_desc, job_cat, description, appear_date, keyword, url)
  salary_records(id, source, role, company, location, yoe, skills,
                 annual_low, annual_high, annual_mid, raw_text, posted_at)
  agg_by_role_yoe(role, yoe_bucket, n, p25, p50, p75)

Usage:
    python -m processor.etl
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import statistics
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

PTT_PATH = Path("data/raw/ptt_softjob.jsonl")
J104_PATH = Path("data/raw/job104.jsonl")
DB_PATH = Path("data/processed/salary.db")


# ----- Role classification -----

ROLE_KEYWORDS = {
    "backend":   ["backend", "後端", "後台", "server engineer", "java", "golang", "rails", "node"],
    "frontend":  ["frontend", "前端", "react", "vue", "angular"],
    "fullstack": ["fullstack", "full stack", "全端", "全栈"],
    "mobile":    ["ios", "android", "mobile", "react native", "flutter"],
    "data":      ["data engineer", "data scientist", "資料工程", "資料科學", "ml engineer", "machine learning"],
    "devops":    ["devops", "sre", "platform", "site reliability", "kubernetes", "infra"],
    "qa":        ["qa", "sdet", "test engineer", "測試"],
    "embedded":  ["embedded", "韌體", "firmware", "driver"],
    "security":  ["security", "資安", "infosec", "pentest"],
}

SKILL_KEYWORDS = [
    "python", "java", "golang", "go", "kotlin", "swift", "rust",
    "javascript", "typescript", "react", "vue", "angular", "node",
    "django", "flask", "fastapi", "spring", "express", "nestjs",
    "aws", "gcp", "azure", "docker", "kubernetes", "k8s", "terraform",
    "mysql", "postgres", "mongodb", "redis", "kafka", "spark", "hadoop",
    "ml", "tensorflow", "pytorch", "llm", "nlp",
]


def classify_role(text: str) -> str:
    low = text.lower()
    for role, kws in ROLE_KEYWORDS.items():
        for kw in kws:
            if kw in low:
                return role
    return "other"


def extract_skills(text: str) -> list[str]:
    low = text.lower()
    found = []
    for kw in SKILL_KEYWORDS:
        if re.search(rf"\b{re.escape(kw)}\b", low):
            found.append(kw)
    return sorted(set(found))


# ----- YOE extraction (years of experience) -----

YOE_PATTERNS = [
    re.compile(r"(\d+)\s*[\-~–]\s*(\d+)\s*年(?:資|經驗|工作經驗)?"),
    re.compile(r"(\d+)\s*年(?:資|經驗|工作經驗)"),
    re.compile(r"(\d+)\+?\s*years?\s+(?:of\s+)?experience", re.I),
    re.compile(r"yoe[:：]?\s*(\d+)", re.I),
]


def extract_yoe(text: str) -> float | None:
    for pat in YOE_PATTERNS:
        m = pat.search(text)
        if m:
            if m.lastindex == 2:
                a, b = int(m.group(1)), int(m.group(2))
                return (a + b) / 2
            return float(m.group(1))
    return None


# ----- Salary normalization -----

@dataclass
class Salary:
    annual_low: int | None
    annual_high: int | None
    annual_mid: int | None


def normalize_104_salary(low: int | None, high: int | None) -> Salary:
    """104 returns raw NTD numbers; infer monthly/annual/hourly by magnitude.

    Heuristic:
      <= 2000        -> hourly  (NTD/hr * 2080 hrs/yr)
      2000 - 500000  -> monthly (NTD/mo * 14 months for TW common pattern)
      > 500000       -> annual
      9999999        -> open-ended sentinel; drop the upper bound
    """
    if not low or low <= 0:
        return Salary(None, None, None)
    if high == 9999999:
        high = None

    def to_annual(v: int) -> int:
        if v <= 2000:
            return v * 2080
        if v < 500000:
            return v * 14
        return v

    a_low = to_annual(low)
    a_high = to_annual(high) if high and high > 0 else None
    if a_high and a_high < a_low:
        a_high = a_low
    mid = (a_low + a_high) // 2 if a_high else a_low
    return Salary(a_low, a_high, mid)


# Regex for salary mentions in PTT free text.
PTT_SAL_PATTERNS = [
    # "年薪 80 萬" or "annual 80萬" -> 800000
    (re.compile(r"年薪[\s:：]*?(\d+(?:\.\d+)?)\s*萬"), "wan_annual"),
    (re.compile(r"月薪[\s:：]*?(\d+(?:\.\d+)?)\s*[KkＫ千]"), "k_monthly"),
    (re.compile(r"月薪[\s:：]*?(\d+(?:\.\d+)?)\s*萬"), "wan_monthly"),
    (re.compile(r"月薪[\s:：]*?(\d{4,6})"), "raw_monthly"),
    (re.compile(r"底薪[\s:：]*?(\d+(?:\.\d+)?)\s*[KkＫ千]"), "k_monthly"),
    (re.compile(r"底薪[\s:：]*?(\d+(?:\.\d+)?)\s*萬"), "wan_monthly"),
    (re.compile(r"package[\s:：]*?(\d+(?:\.\d+)?)\s*萬", re.I), "wan_annual"),
    (re.compile(r"\bTC[\s:：]*?(\d+(?:\.\d+)?)\s*萬", re.I), "wan_annual"),
    (re.compile(r"(\d+(?:\.\d+)?)\s*K\s*\*?\s*1[24]\b", re.I), "k_monthly"),
]


def parse_ptt_salary(text: str) -> Salary:
    """Best-effort salary extraction from PTT free text.

    Returns first matching pattern (noisy by nature; flag low confidence later)."""
    for pat, kind in PTT_SAL_PATTERNS:
        m = pat.search(text)
        if not m:
            continue
        v = float(m.group(1))
        if kind == "wan_annual":
            annual = int(v * 10000)
        elif kind == "wan_monthly":
            annual = int(v * 10000 * 14)
        elif kind == "k_monthly":
            annual = int(v * 1000 * 14)
        elif kind == "raw_monthly":
            annual = int(v * 14)
        else:
            continue
        # sanity: ignore wildly out-of-range values (< 100k or > 20M)
        if annual < 100_000 or annual > 20_000_000:
            continue
        return Salary(annual, annual, annual)
    return Salary(None, None, None)


# ----- SQLite schema -----

SCHEMA = """
CREATE TABLE IF NOT EXISTS raw_ptt (
  url TEXT PRIMARY KEY,
  title TEXT, author TEXT, board TEXT,
  posted_at TEXT, content TEXT, ip TEXT
);
CREATE TABLE IF NOT EXISTS raw_104 (
  job_no TEXT PRIMARY KEY,
  job_name TEXT, cust_name TEXT,
  salary_low INTEGER, salary_high INTEGER, salary_desc TEXT,
  job_addr TEXT, period_desc TEXT, job_cat TEXT,
  description TEXT, appear_date TEXT, keyword TEXT, url TEXT
);
CREATE TABLE IF NOT EXISTS salary_records (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source TEXT NOT NULL,
  role TEXT, company TEXT, location TEXT,
  yoe REAL, skills TEXT,
  annual_low INTEGER, annual_high INTEGER, annual_mid INTEGER,
  raw_text TEXT, posted_at TEXT, ref_url TEXT
);
CREATE INDEX IF NOT EXISTS idx_sr_role ON salary_records(role);
CREATE INDEX IF NOT EXISTS idx_sr_company ON salary_records(company);
CREATE INDEX IF NOT EXISTS idx_sr_posted ON salary_records(posted_at);
CREATE TABLE IF NOT EXISTS agg_by_role_yoe (
  role TEXT, yoe_bucket TEXT,
  n INTEGER, p25 INTEGER, p50 INTEGER, p75 INTEGER,
  PRIMARY KEY (role, yoe_bucket)
);
"""


def yoe_bucket(y: float | None) -> str:
    if y is None:
        return "unknown"
    if y < 2:   return "0-2"
    if y < 5:   return "2-5"
    if y < 8:   return "5-8"
    return "8+"


def load_ptt(conn: sqlite3.Connection) -> int:
    if not PTT_PATH.exists():
        print(f"[ptt] {PTT_PATH} not found, skipping")
        return 0
    n_raw, n_records = 0, 0
    with PTT_PATH.open() as f:
        for line in f:
            p = json.loads(line)
            conn.execute(
                "INSERT OR REPLACE INTO raw_ptt VALUES (?,?,?,?,?,?,?)",
                (p["url"], p["title"], p["author"], p["board"],
                 p["posted_at"], p["content"], p.get("ip")),
            )
            n_raw += 1
            text = p["title"] + "\n" + p["content"]
            sal = parse_ptt_salary(text)
            if sal.annual_low is None:
                continue
            role = classify_role(p["title"] + " " + p["content"][:500])
            skills = extract_skills(text)
            yoe = extract_yoe(text)
            conn.execute(
                "INSERT INTO salary_records "
                "(source, role, company, location, yoe, skills, "
                " annual_low, annual_high, annual_mid, raw_text, posted_at, ref_url) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                ("ptt", role, None, None, yoe, ",".join(skills),
                 sal.annual_low, sal.annual_high, sal.annual_mid,
                 p["title"][:200], p["posted_at"], p["url"]),
            )
            n_records += 1
    return n_raw  # records also inserted; count returned for visibility


def load_104(conn: sqlite3.Connection) -> int:
    if not J104_PATH.exists():
        print(f"[104] {J104_PATH} not found, skipping")
        return 0
    n_raw = 0
    with J104_PATH.open() as f:
        for line in f:
            j = json.loads(line)
            job_cat = j.get("jobCat")
            if isinstance(job_cat, list):
                job_cat = ",".join(str(c) for c in job_cat)
            conn.execute(
                "INSERT OR REPLACE INTO raw_104 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (str(j.get("jobNo")), j.get("jobName"), j.get("custName"),
                 j.get("salaryLow"), j.get("salaryHigh"), j.get("salaryDesc"),
                 j.get("jobAddrNoDesc"), j.get("periodDesc"), job_cat,
                 j.get("description"), j.get("appearDate"),
                 j.get("_keyword"), j.get("url")),
            )
            n_raw += 1

            sal = normalize_104_salary(j.get("salaryLow") or 0, j.get("salaryHigh") or 0)
            if sal.annual_low is None:
                continue
            text = (j.get("jobName") or "") + " " + (j.get("description") or "")
            role = classify_role(text)
            skills = extract_skills(text)
            yoe = extract_yoe(text)
            conn.execute(
                "INSERT INTO salary_records "
                "(source, role, company, location, yoe, skills, "
                " annual_low, annual_high, annual_mid, raw_text, posted_at, ref_url) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                ("104", role, j.get("custName"), j.get("jobAddrNoDesc"),
                 yoe, ",".join(skills),
                 sal.annual_low, sal.annual_high, sal.annual_mid,
                 (j.get("jobName") or "")[:200], j.get("appearDate"),
                 j.get("url")),
            )
    return n_raw


def percentiles(values: list[int]) -> tuple[int, int, int]:
    if not values:
        return 0, 0, 0
    s = sorted(values)
    n = len(s)
    def pct(p):
        idx = max(0, min(n - 1, int(round(p * (n - 1)))))
        return s[idx]
    return pct(0.25), pct(0.5), pct(0.75)


def aggregate(conn: sqlite3.Connection) -> int:
    conn.execute("DELETE FROM agg_by_role_yoe")
    rows = conn.execute(
        "SELECT role, yoe, annual_mid FROM salary_records WHERE annual_mid IS NOT NULL"
    ).fetchall()
    groups: dict[tuple[str, str], list[int]] = {}
    for role, yoe, mid in rows:
        key = (role or "other", yoe_bucket(yoe))
        groups.setdefault(key, []).append(mid)
    written = 0
    for (role, bucket), vals in groups.items():
        p25, p50, p75 = percentiles(vals)
        conn.execute(
            "INSERT INTO agg_by_role_yoe VALUES (?,?,?,?,?,?)",
            (role, bucket, len(vals), p25, p50, p75),
        )
        written += 1
    return written


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", type=Path, default=DB_PATH)
    args = ap.parse_args()

    args.db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(args.db)
    conn.executescript(SCHEMA)
    # Clear salary_records before re-loading to avoid duplicates on re-runs
    conn.execute("DELETE FROM salary_records")

    n_ptt = load_ptt(conn)
    n_104 = load_104(conn)
    n_agg = aggregate(conn)
    conn.commit()

    total = conn.execute("SELECT COUNT(*) FROM salary_records").fetchone()[0]
    by_src = conn.execute(
        "SELECT source, COUNT(*) FROM salary_records GROUP BY source"
    ).fetchall()
    print(f"raw_ptt: {n_ptt}, raw_104: {n_104}, salary_records: {total} ({by_src}), "
          f"agg_groups: {n_agg}")
    print(f"db -> {args.db}")
    conn.close()


if __name__ == "__main__":
    main()
