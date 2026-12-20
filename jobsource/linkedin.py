"""Step 1 - LinkedIn job posting -> company name + company website.

Uses LinkedIn's public (logged-out) endpoints, the same HTML LinkedIn serves to
search engines:
  * /jobs-guest/jobs/api/jobPosting/{id}   -> title, company name, company page
  * /company/{slug}                         -> "Website" field (+ JSON-LD sameAs)
"""
from __future__ import annotations

import asyncio
import html
import random
import json
import re
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import parse_qs, unquote, urlparse

import httpx
from selectolax.lexbor import LexborHTMLParser as HTMLParser

from .net import make_client

# LinkedIn answers 999 when the guest cookies it set on a previous response are
# sent back, so every LinkedIn request uses a fresh cookie-less client. A small
# semaphore keeps us polite (and under the rate limit).
_LI_SEM = asyncio.Semaphore(2)


async def _li_get(url: str, retries: int = 4):
    r = None
    for attempt in range(retries + 1):
        async with _LI_SEM:
            try:
                async with make_client() as c:
                    r = await c.get(url)
            except httpx.HTTPError:
                r = None
        if r is not None and r.status_code not in (429, 999, 500, 502, 503):
            return r
        await asyncio.sleep(1.5 * (2 ** attempt) + random.random())
    return r


@dataclass
class LinkedInJob:
    job_id: str
    job_url: str
    title: Optional[str] = None
    company_name: Optional[str] = None
    company_linkedin_url: Optional[str] = None
    company_slug: Optional[str] = None
    company_website: Optional[str] = None
    location: Optional[str] = None
    apply_url: Optional[str] = None      # off-site apply URL when LinkedIn exposes it
    notes: list[str] = field(default_factory=list)


def extract_job_id(url_or_id: str) -> Optional[str]:
    s = url_or_id.strip()
    if s.isdigit():
        return s
    for pat in (r"/jobs/view/(?:[^/?#]*-)?(\d{6,})", r"currentJobId=(\d{6,})", r"jobPosting[:/](\d{6,})", r"(\d{8,})"):
        m = re.search(pat, s)
        if m:
            return m.group(1)
    return None


def _clean_redirect(href: str) -> str:
    """LinkedIn wraps outbound links in /redir/redirect?url=..."""
    href = html.unescape(href)
    if "linkedin.com/redir" in href or href.startswith("/redir"):
        q = parse_qs(urlparse(href).query)
        if "url" in q:
            return unquote(q["url"][0])
    if "externalApply" in href:
        q = parse_qs(urlparse(href).query)
        if "url" in q:
            return unquote(q["url"][0])
    return href


def parse_job_html(job: LinkedInJob, text: str) -> None:
    tree = HTMLParser(text)
    t = tree.css_first("h2.top-card-layout__title, h1.top-card-layout__title, .topcard__title")
    if t:
        job.title = t.text(strip=True)
    a = tree.css_first("a.topcard__org-name-link, a[data-tracking-control-name='public_jobs_topcard-org-name']")
    if a:
        job.company_name = a.text(strip=True)
        href = a.attributes.get("href") or ""
        job.company_linkedin_url = href.split("?")[0]
    else:
        n = tree.css_first(".topcard__flavor, .top-card-layout__second-subline span")
        if n:
            job.company_name = n.text(strip=True)
    loc = tree.css_first(".topcard__flavor--bullet")
    if loc:
        job.location = loc.text(strip=True)
    if job.company_linkedin_url:
        m = re.search(r"linkedin\.com/company/([^/?#]+)", job.company_linkedin_url)
        if m:
            job.company_slug = unquote(m.group(1))
    # Off-site apply URL (present on some postings, sometimes hidden in a <code> comment)
    m = re.search(r'id="applyUrl"[^>]*>\s*<!--\s*"([^"]+)"', text)
    if m:
        job.apply_url = _clean_redirect(m.group(1))


def parse_company_html(job: LinkedInJob, text: str) -> None:
    tree = HTMLParser(text)
    a = tree.css_first("a[data-tracking-control-name='about_website']")
    if a and a.attributes.get("href"):
        job.company_website = _clean_redirect(a.attributes["href"])
    if not job.company_website:
        for s in tree.css("script[type='application/ld+json']"):
            try:
                data = json.loads(s.text())
            except Exception:
                continue
            items = data.get("@graph", [data]) if isinstance(data, dict) else data
            for it in items if isinstance(items, list) else []:
                if isinstance(it, dict) and it.get("@type") == "Organization":
                    same = it.get("sameAs")
                    if isinstance(same, str) and "linkedin.com" not in same:
                        job.company_website = same
                    if not job.company_name and it.get("name"):
                        job.company_name = it["name"]
    if not job.company_website:
        m = re.search(r'"sameAs"\s*:\s*"(https?://[^"]+)"', text)
        if m and "linkedin.com" not in m.group(1):
            job.company_website = m.group(1)
    if not job.company_name:
        h = tree.css_first("h1")
        if h:
            job.company_name = h.text(strip=True)


async def fetch_linkedin_job(client: httpx.AsyncClient, url_or_id: str) -> LinkedInJob:
    job_id = extract_job_id(url_or_id)
    if not job_id:
        raise ValueError(f"Could not find a LinkedIn job id in: {url_or_id!r}")
    job = LinkedInJob(job_id=job_id, job_url=f"https://www.linkedin.com/jobs/view/{job_id}/")

    # Guest API is the most lenient endpoint; fall back to the public view page.
    for u in (
        f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}",
        f"https://www.linkedin.com/jobs/view/{job_id}/",
    ):
        r = await _li_get(u)
        if r is not None and r.status_code == 200 and "topcard" in r.text:
            parse_job_html(job, r.text)
            if job.company_name:
                break
        else:
            job.notes.append(f"LinkedIn job fetch {u} -> {getattr(r, 'status_code', 'error')}")

    if job.company_slug:
        for u in (
            f"https://www.linkedin.com/company/{job.company_slug}",
            f"https://www.linkedin.com/company/{job.company_slug}/about/",
        ):
            r = await _li_get(u)
            if r is not None and r.status_code == 200:
                parse_company_html(job, r.text)
                if job.company_website:
                    break
            else:
                job.notes.append(f"LinkedIn company fetch -> {getattr(r, 'status_code', 'error')}")
    return job
