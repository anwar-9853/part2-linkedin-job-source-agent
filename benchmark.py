"""Benchmark: N randomly selected LinkedIn job postings -> success rate.

    python benchmark.py                    # harvest a fresh pool, sample 20, run
    python benchmark.py --urls file.txt    # run on a fixed list (one URL per line)
    python benchmark.py --n 20 --seed 7

Writes results/benchmark_<timestamp>.{json,csv,md}.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import random
import re
import time
from pathlib import Path

from jobsource.agent import JobSourceAgent
from jobsource.linkedin import _li_get

KEYWORDS = ["software engineer", "data scientist", "product manager", "marketing manager",
            "account executive", "product designer", "registered nurse", "financial analyst",
            "operations manager", "machine learning", "customer success", "recruiter",
            "devops", "sales development", "mechanical engineer", "accountant", "hr manager",
            "business analyst", "legal counsel", "supply chain"]
LOCATIONS = ["United States", "New York", "San Francisco Bay Area", "Austin, Texas", "Chicago",
             "Seattle", "Boston", "Remote"]


async def harvest_pool(target: int = 150) -> list[str]:
    ids: set[str] = set()
    combos = [(k, l) for k in KEYWORDS for l in LOCATIONS]
    random.shuffle(combos)
    for kw, loc in combos:
        if len(ids) >= target:
            break
        url = ("https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
               f"?keywords={kw.replace(' ', '%20')}&location={loc.replace(' ', '%20')}&start={random.choice([0, 10, 25])}")
        r = await _li_get(url, retries=2)
        if r is not None and r.status_code == 200:
            ids.update(re.findall(r"jobPosting:(\d+)", r.text))
    return [f"https://www.linkedin.com/jobs/view/{i}/" for i in sorted(ids)]


async def run(urls: list[str], concurrency: int) -> list[dict]:
    sem = asyncio.Semaphore(concurrency)
    results: list[dict] = [None] * len(urls)  # type: ignore
    async with JobSourceAgent() as agent:
        async def one(i, u):
            async with sem:
                r = await agent.run(u)
                d = r.to_dict()
                results[i] = d
                flag = "OK " if d["ok"] else "FAIL"
                print(f"[{i+1:02d}/{len(urls)}] {flag} {d['company_name']!s:30.30} -> {d['job_list_url']} "
                      f"({d['method']}, {d['confidence']}, {d['elapsed_s']}s)", flush=True)
        await asyncio.gather(*(one(i, u) for i, u in enumerate(urls)))
    return results


def write_reports(results: list[dict], out_dir: Path, meta: dict) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    base = out_dir / f"benchmark_{stamp}"
    base.with_suffix(".json").write_text(json.dumps({"meta": meta, "results": results}, indent=2), encoding="utf-8")
    cols = ["input", "company_name", "company_website", "job_list_url", "ats", "method",
            "confidence", "jobs_found", "ok", "error", "elapsed_s"]
    with base.with_suffix(".csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(results)
    n = len(results)
    ok = sum(r["ok"] for r in results)
    hi = sum(r["confidence"] == "high" for r in results)
    lines = [f"# Job Source Agent benchmark ({time.strftime('%Y-%m-%d %H:%M')})", "",
             f"**Success: {ok}/{n} = {ok / n:.0%}**  (high-confidence ATS boards: {hi}/{n})", "",
             f"Sample: {meta.get('sample')}  ", f"Avg time per URL: {sum(r['elapsed_s'] for r in results) / n:.1f}s", "",
             "| # | Company | Job list page | ATS | Method | Conf. | Jobs |", "|---|---|---|---|---|---|---|"]
    for i, r in enumerate(results, 1):
        url = r["job_list_url"] or f"FAIL: {r['error']}"
        lines.append(f"| {i} | [{r['company_name']}]({r['input']}) | {url} | {r['ats'] or ''} | "
                     f"{r['method'] or ''} | {r['confidence']} | {r['jobs_found'] if r['jobs_found'] is not None else ''} |")
    base.with_suffix(".md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return base


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--urls", help="file with one LinkedIn job URL per line")
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--concurrency", type=int, default=4)
    a = ap.parse_args()
    seed = a.seed if a.seed is not None else int(time.time()) % 100000
    random.seed(seed)
    if a.urls:
        urls = [l.strip() for l in Path(a.urls).read_text().splitlines() if l.strip()]
        sample = f"fixed list {a.urls}"
    else:
        pool = await harvest_pool()
        print(f"Harvested pool of {len(pool)} LinkedIn jobs; sampling {a.n} (seed={seed})")
        urls = random.sample(pool, min(a.n, len(pool)))
        sample = f"random {len(urls)} of {len(pool)} harvested from LinkedIn search (seed={seed})"
        Path("results").mkdir(exist_ok=True)
        Path(f"results/sample_seed{seed}.txt").write_text("\n".join(urls) + "\n")
    t0 = time.time()
    results = await run(urls, a.concurrency)
    base = write_reports(results, Path("results"), {"sample": sample, "seed": seed, "wall_s": round(time.time() - t0)})
    ok = sum(r["ok"] for r in results)
    print(f"\nSUCCESS RATE: {ok}/{len(results)} = {ok / len(results):.0%}   report: {base}.md")


if __name__ == "__main__":
    asyncio.run(main())
