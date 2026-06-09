"""Crawl PTT Soft_Job board and save raw posts as JSONL.

Usage:
    python -m crawler.ptt_softjob --pages 10 --out data/raw/ptt_softjob.jsonl
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterator

import requests
from bs4 import BeautifulSoup
from tqdm import tqdm

BASE = "https://www.ptt.cc"
BOARD_URL = f"{BASE}/bbs/Soft_Job/index.html"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (BDA-Final-Project; +https://github.com/) Academic-Crawler/0.1",
}
REQUEST_SLEEP = 1.0


@dataclass
class Post:
    url: str
    title: str
    author: str
    board: str
    posted_at: str
    content: str
    ip: str | None


def fetch(url: str, retries: int = 3, backoff: float = 2.0) -> str:
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            r = requests.get(url, headers=HEADERS, cookies={"over18": "1"}, timeout=15)
            r.raise_for_status()
            return r.text
        except (requests.ConnectionError, requests.Timeout) as e:
            last_exc = e
            time.sleep(backoff * (attempt + 1))
    raise last_exc if last_exc else RuntimeError(f"fetch failed: {url}")


def parse_index(html: str) -> tuple[list[str], str | None]:
    soup = BeautifulSoup(html, "lxml")
    links: list[str] = []
    for ent in soup.select("div.r-ent"):
        a = ent.select_one("div.title a")
        if a and a.get("href"):
            links.append(BASE + a["href"])
    prev_link = None
    for btn in soup.select("div.btn-group-paging a.btn"):
        if "上頁" in btn.get_text():
            prev_link = BASE + btn["href"] if btn.get("href") else None
            break
    return links, prev_link


def parse_article(html: str, url: str) -> Post | None:
    soup = BeautifulSoup(html, "lxml")
    main = soup.select_one("#main-content")
    if not main:
        return None
    meta = {m.select_one(".article-meta-tag").get_text(strip=True):
            m.select_one(".article-meta-value").get_text(strip=True)
            for m in main.select(".article-metaline")
            if m.select_one(".article-meta-tag") and m.select_one(".article-meta-value")}

    for tag in main.select(".article-metaline, .article-metaline-right, .push"):
        tag.decompose()
    text = main.get_text("\n", strip=True)

    ip_match = re.search(r"※ 發信站:.*?來自:\s*([\d.]+)", html)
    return Post(
        url=url,
        title=meta.get("標題", ""),
        author=meta.get("作者", ""),
        board=meta.get("看板", "Soft_Job"),
        posted_at=meta.get("時間", ""),
        content=text,
        ip=ip_match.group(1) if ip_match else None,
    )


def crawl(pages: int) -> Iterator[Post]:
    url: str | None = BOARD_URL
    visited_articles: set[str] = set()
    for _ in tqdm(range(pages), desc="pages"):
        if not url:
            break
        try:
            html = fetch(url)
        except requests.HTTPError as e:
            print(f"index failed {url}: {e}", file=sys.stderr)
            break
        article_urls, prev = parse_index(html)
        for a_url in article_urls:
            if a_url in visited_articles:
                continue
            visited_articles.add(a_url)
            try:
                a_html = fetch(a_url)
                post = parse_article(a_html, a_url)
                if post:
                    yield post
            except requests.HTTPError as e:
                print(f"article failed {a_url}: {e}", file=sys.stderr)
            time.sleep(REQUEST_SLEEP)
        url = prev
        time.sleep(REQUEST_SLEEP)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--pages", type=int, default=5,
                   help="number of index pages to walk backwards from latest")
    p.add_argument("--out", type=Path,
                   default=Path("data/raw/ptt_softjob.jsonl"))
    args = p.parse_args()

    args.out.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with args.out.open("w", encoding="utf-8") as f:
        for post in crawl(args.pages):
            f.write(json.dumps(asdict(post), ensure_ascii=False) + "\n")
            n += 1
    print(f"wrote {n} posts to {args.out}")


if __name__ == "__main__":
    main()
