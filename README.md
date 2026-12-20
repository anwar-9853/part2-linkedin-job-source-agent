# Part 2: LinkedIn Job Source Agent

**Input:** a LinkedIn job posting URL. **Output:** the URL of the page that lists *all* of that company's open jobs, on the company's own site or its applicant tracking system (ATS).

```
https://www.linkedin.com/jobs/view/4427787182/   ->   https://jobs.ashbyhq.com/harvey   (341 open jobs, verified)
```

## Results: 20 random LinkedIn job postings

Final run on a fresh random sample of 20 postings, drawn from 150 jobs harvested across 20 role keywords and 8 US locations. The code was frozen before this run; earlier tuning runs used different samples and are kept in `results/dev/`.

| Metric | Result |
|---|---|
| **Reached the company's job listing page (checked by hand)** | **15 / 20 = 75%** |
| Agent-reported success | 18 / 20 = 90% |
| ATS boards verified via the ATS's public API (open jobs counted) | 13 / 20 |
| Average time per URL | 45 s (4 run in parallel) |

The 5 misses: 2 careers pages that don't list jobs (Schneider Electric, Deel), 1 wrong page (a recruiting firm), and 2 timeouts (recruiting agencies). Full table: [`results/official_benchmark.md`](results/official_benchmark.md). It also appears in the app's **Benchmark report** tab.

This run was rule-based only. With `GPT6_ASTRA` + `LLM_BASE_URL` set, GPT-6 Astra takes over in the cases rules can't solve (bot-walled sites, ambiguous navigation). That mode was not part of the benchmark.

## How it works

```
LinkedIn URL
  │ 1. LinkedIn guest pages (no login): job -> company name + LinkedIn page -> "Website"
  │ 2. Off-site apply URL already on an ATS?  -> done
  ▼
Company website
  │ 3. Best-first crawl (static HTML first, max 10 pages):
  │    links scored on text and URL ("Careers", "Open positions", /jobs, careers.x.com, x.jobs ...)
  │ 4. Detect on every page:
  │    • ATS URLs in <a>, <iframe>, <script src>, <form>, inline JSON  (40+ ATS: Greenhouse, Lever,
  │      Ashby, Workday, SmartRecruiters, Workable, iCIMS, Taleo, UKG, Paylocity, Rippling, Jobvite,
  │      BambooHR, Oracle HCM, SuccessFactors, Dayforce, Paycom, HealthcareSource ...)
  │    • own-domain job lists: many links to individual job pages, role-like titles
  │ 5. Headless Chromium (Playwright) on JS-heavy careers pages, recording every network request:
  │    embedded boards (e.g. the Ashby widget on harvey.ai) are caught from their API calls
  │ 6. Optional GPT-6 Astra navigator: picks the next link when no rule applies, or suggests the
  │    careers URL for bot-walled sites (always re-verified by the crawler)
  │ 7. Fallbacks: ATS slug probing (Ashby/Greenhouse/Lever/SmartRecruiters/Workable APIs, with a
  │    company-name check), branded domains (x.jobs, careers.x.com), website guessing
  ▼
  8. Normalise to the board root (job URL -> list URL) and verify: ATS API job count, or page loads
```

Design choices that matter for generalisation:
- **No per-company rules.** Everything is driven by ATS knowledge plus generic page signals.
- **Network-level detection.** It works when the job list is a JavaScript widget, an iframe or a client-side app.
- **Each answer gets a confidence level:** `high` (verified ATS board), `medium` (own-site job list) or `low` (careers page only). Every result carries a full trace that explains how it was found.
- **Defensive LinkedIn access:** a fresh cookie-less request each time, because LinkedIn returns HTTP 999 when its guest cookies are replayed. Concurrency is capped and retried with backoff. Set `HTTP_PROXY_URL` to route through a proxy at scale.

## Run locally

```bash
python -m venv .venv && .venv/Scripts/activate        # Windows (use bin/activate on macOS/Linux)
pip install -r requirements.txt && playwright install chromium

python cli.py https://www.linkedin.com/jobs/view/4427787182/     # one URL, JSON + trace
uvicorn app:app --port 8000                                       # web UI at http://localhost:8000
python benchmark.py --n 20                                        # new random benchmark
python benchmark.py --urls my_urls.txt                            # benchmark a fixed list
```

Optional: `GPT6_ASTRA` (API key) and `LLM_BASE_URL` (your OpenAI-compatible gateway) turn on the GPT-6 Astra navigator (model `gpt-6-astra`; override with `LLM_MODEL`).

## Deploy (for the 10-URL test)

The app is one Docker container: `Dockerfile` is based on Playwright's official image and includes Chromium.

- **Render:** New → Blueprint → select this repo (`render.yaml`). Use the Standard plan, because Chromium needs 2 GB of RAM.
- **Fly.io:** `fly launch --copy-config && fly deploy` (`fly.toml`).
- **Any VM:** `docker build -t jobsource . && docker run -p 8000:8000 jobsource`

The UI accepts up to 10 URLs at once and streams each result as it finishes.

### API

```
POST /api/resolve   {"url": "https://www.linkedin.com/jobs/view/..."}      -> result JSON
POST /api/batch     {"urls": ["...", "..."]}  (max 10)                     -> server-sent events
GET  /api/benchmark/latest                                                  -> official benchmark
```

## Files

| File | Purpose |
|---|---|
| `jobsource/linkedin.py` | LinkedIn job → company, website |
| `jobsource/ats.py` | ATS knowledge base: URL patterns, board normalisation, public APIs |
| `jobsource/agent.py` | The agent: crawl, detect, render, fallbacks, verify |
| `jobsource/browser.py` | Playwright renderer with network capture |
| `jobsource/llm.py` | Optional GPT-6 Astra navigator (OpenAI-compatible, JSON-schema output) |
| `app.py`, `static/index.html` | Web app + API |
| `benchmark.py` | Random-sample benchmark → JSON/CSV/Markdown |

## Known limits

- **Bot walls:** sites behind Akamai or Cloudflare bot protection (e.g. NetSuite, Louis Vuitton) refuse both plain HTTP and headless Chromium. The LLM fallback or a search API handles these in production. The agent doesn't try to evade bot protection.
- **Recruiting agencies:** their "company" is the agency itself, whose sites are often slow or have no job list.
- **Rate limits:** LinkedIn rate-limits guest traffic. For volume, use a LinkedIn data provider or proxy (`HTTP_PROXY_URL`).
