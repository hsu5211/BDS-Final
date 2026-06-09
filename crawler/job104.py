"""Crawl 104.com.tw software-related job postings via the mobile search API.

Usage:
    python -m crawler.job104 --pages 5 --out data/raw/job104.jsonl
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Iterator

import requests
from tqdm import tqdm

API = "https://www.104.com.tw/jobs/search/api/jobs"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 14_0 like Mac OS X) AppleWebKit/605.1.15",
    "Accept": "application/json",
    "X-Requested-With": "XMLHttpRequest",
}
REQUEST_SLEEP = 1.0

KEYWORDS = [
    "python", "java", "golang", "react", "backend", "frontend",
    "fullstack", "devops", "sre", "data engineer",
]

FIELDS = (
    "jobNo", "jobName", "custName", "custNo",
    "salaryLow", "salaryHigh", "salaryDesc",
    "jobAddrNoDesc", "periodDesc", "period",
    "jobCat", "description", "appearDate",
    "applyCnt", "remoteWorkType", "coIndustryDesc",
    "tags", "link",
)


def fetch_page(keyword: str, page: int, retries: int = 3) -> dict:
    params = {
        "ro": 0, "kwop": 7, "keyword": keyword,
        "order": 1, "asc": 0, "page": page, "mode": "s",
    }
    headers = dict(HEADERS)
    headers["Referer"] = f"https://www.104.com.tw/jobs/search/?keyword={keyword}"
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            r = requests.get(API, params=params, headers=headers, timeout=20)
            r.raise_for_status()
            return r.json()
        except (requests.ConnectionError, requests.Timeout, requests.HTTPError) as e:
            last_exc = e
            time.sleep(2.0 * (attempt + 1))
    raise last_exc if last_exc else RuntimeError(f"fetch failed: {keyword} p{page}")


def slim(item: dict, keyword: str) -> dict:
    out = {k: item.get(k) for k in FIELDS}
    out["_keyword"] = keyword
    link = item.get("link") or {}
    if isinstance(link, dict) and link.get("job"):
        job_link = link["job"]
        if not job_link.startswith("http"):
            job_link = "https:" + job_link if job_link.startswith("//") else job_link
        out["url"] = job_link
    job_cat = item.get("jobCat")
    if isinstance(job_cat, list) and job_cat and isinstance(job_cat[0], dict):
        out["jobCat"] = [c.get("description") or c.get("code") for c in job_cat]
    return out


def crawl(keywords: list[str], pages: int) -> Iterator[dict]:
    seen: set[str] = set()
    for kw in keywords:
        for p in tqdm(range(1, pages + 1), desc=f"104:{kw}"):
            try:
                payload = fetch_page(kw, p)
            except Exception as e:
                print(f"failed {kw} p{p}: {e}", file=sys.stderr)
                break
            data = payload.get("data", [])
            if not data:
                break
            for it in data:
                job_no = str(it.get("jobNo") or "")
                if not job_no or job_no in seen:
                    continue
                seen.add(job_no)
                yield slim(it, kw)
            pagination = payload.get("metadata", {}).get("pagination", {})
            if p >= pagination.get("lastPage", p):
                break
            time.sleep(REQUEST_SLEEP)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--pages", type=int, default=3,
                   help="pages per keyword (~30 jobs/page)")
    p.add_argument("--keywords", nargs="+", default=KEYWORDS)
    p.add_argument("--out", type=Path, default=Path("data/raw/job104.jsonl"))
    args = p.parse_args()

    args.out.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with args.out.open("w", encoding="utf-8") as f:
        for rec in crawl(args.keywords, args.pages):
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            n += 1
    print(f"wrote {n} jobs to {args.out}")


if __name__ == "__main__":
    main()
