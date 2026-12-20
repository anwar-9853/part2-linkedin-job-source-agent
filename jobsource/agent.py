"""Job Source Agent: LinkedIn job URL -> company job listing page.

Pipeline (each step is recorded in `trace` so results are explainable):

  1. LinkedIn       job posting -> company name, LinkedIn slug, website
  2. Direct ATS     off-site apply URL already on an ATS? -> done
  3. Crawl          homepage -> score links ("careers", "jobs", "join us"...) ->
                    best-first crawl of careers pages (static HTML first)
  4. Detect         any ATS link / iframe / script / API call -> canonical board
                    or an own-domain page that clearly lists many jobs
  5. Render         same detection on the Playwright-rendered page, incl. the
                    network requests the page makes (JS-embedded boards)
  6. LLM navigator  (optional) GPT-6 Astra chooses the next link when rules are stuck
  7. ATS probing    public ATS APIs with slugs derived from name/domain
  8. Verify         count open jobs via ATS API / check the page loads
"""
from __future__ import annotations

import asyncio
import re
import time
from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Optional
from urllib.parse import urljoin, urlparse

import httpx
import tldextract
from rapidfuzz import fuzz
from selectolax.lexbor import LexborHTMLParser as HTMLParser

from . import ats as A
from .browser import Browser
from .linkedin import LinkedInJob, fetch_linkedin_job
from .llm import Navigator
from .net import get, make_client

_tld = tldextract.TLDExtract(suffix_list_urls=())  # offline, bundled suffix list

POS_KEYWORDS = [
    ("open positions", 12), ("open roles", 12), ("job openings", 12), ("current openings", 12),
    ("see all jobs", 12), ("view all jobs", 12), ("view jobs", 11), ("search jobs", 11),
    ("all jobs", 11), ("open jobs", 11), ("job search", 10), ("find jobs", 10),
    ("view openings", 11), ("see open", 10), ("explore jobs", 10), ("browse jobs", 10),
    ("careers", 10), ("career", 9), ("jobs", 9), ("join us", 8), ("join our team", 9),
    ("join the team", 9), ("work with us", 8), ("work at", 7), ("we're hiring", 9),
    ("we are hiring", 9), ("vacancies", 9), ("hiring", 5), ("opportunities", 4),
    ("life at", 3), ("talent", 3), ("employment", 6), ("karriere", 8), ("empleo", 6), ("emplois", 6),
]
PATH_HINTS = [("/careers", 10), ("/career", 9), ("/jobs", 10), ("/job", 6), ("/join", 7),
              ("/openings", 10), ("/positions", 10), ("/vacancies", 10), ("/work-with-us", 8),
              ("/hiring", 6), ("/opportunities", 4), ("/talent", 3), ("/karriere", 8)]
NEG = ("blog", "news", "press", "article", "/post/", "podcast", "webinar", "event", "privacy",
       "cookie", "terms", "login", "signin", "sign-in", "linkedin.com", "facebook.com",
       "twitter.com", "x.com/", "instagram.com", "youtube.com", "glassdoor", "indeed.com",
       "ziprecruiter", "mailto:", "tel:", "javascript:", ".pdf", "apps.apple", "play.google")
AGGREGATORS = ("linkedin.com", "indeed.com", "glassdoor.", "ziprecruiter.com", "monster.com",
               "simplyhired.com", "dice.com", "builtin.com", "wellfound.com", "lensa.com")
COMMON_PATHS = ["/careers", "/jobs", "/careers/", "/company/careers", "/about/careers",
                "/en/careers", "/join-us", "/work-with-us", "/about-us/careers", "/careers/jobs",
                "/careers/open-positions", "/en-us/careers"]
ROLE_WORDS = re.compile(
    r"\b(engineer|developer|manager|analyst|specialist|director|associate|designer|scientist|"
    r"consultant|representative|coordinator|technician|nurse|assistant|lead|intern|"
    r"administrator|architect|officer|accountant|executive|advisor|operator|supervisor|"
    r"recruiter|counsel|clerk|driver|cashier|therapist|pharmacist|physician|teacher)\b", re.I)
CAREER_URL = re.compile(r"(^https?://(careers?|jobs?)\.|\.jobs/|/(careers?|jobs|join-?us|openings|"
                        r"open-positions|positions|vacancies|work-with-us|karriere|empleos?)([/?#.\-_]|$))", re.I)
CAREER_LABEL = re.compile(r"\b(careers?|jobs|join us|join our team|open (positions|roles)|openings|"
                          r"work with us|vacancies)\b", re.I)
FILTERED_PATH = re.compile(r"/(job-?categor(y|ies)|categor(y|ies)|departments?|locations?|teams?|"
                           r"business_categories|country|city|function)/", re.I)
LISTING_URL = re.compile(r"(search|results|openings|positions|all-jobs|job-list|/jobs/?$|/jobs\?)", re.I)
JOB_HREF = re.compile(r"(/jobs?/|/positions?/|/openings?/|/vacanc|/requisition|/careers?/[^/]+/.+|"
                      r"jobid=|job_id=|gh_jid=|/opportunit|/role/|/apply/)", re.I)


@dataclass
class Result:
    input: str
    ok: bool = False
    job_list_url: Optional[str] = None
    career_page_url: Optional[str] = None
    ats: Optional[str] = None
    method: Optional[str] = None
    confidence: str = "none"          # high | medium | low | none
    jobs_found: Optional[int] = None
    company_name: Optional[str] = None
    company_website: Optional[str] = None
    company_linkedin: Optional[str] = None
    job_title: Optional[str] = None
    error: Optional[str] = None
    elapsed_s: float = 0.0
    fallback_url: Optional[str] = None   # best job list seen so far (used if we run out of time)
    trace: list[str] = field(default_factory=list)

    def to_dict(self):
        return asdict(self)


def _reg_domain(url: str) -> str:
    e = _tld(url)
    return f"{e.domain}.{e.suffix}" if e.suffix else e.domain


def _norm_name(s: str) -> str:
    s = (s or "").lower()
    s = re.sub(r"\b(inc|llc|ltd|limited|corp|corporation|co|company|group|gmbh|plc|sa|ag|the|"
               r"technologies|technology|labs|ai|hq|holdings|international)\b\.?", " ", s)
    return re.sub(r"[^a-z0-9]+", "", s)


def _company_tokens(job: LinkedInJob) -> list[str]:
    out = []
    for raw in (job.company_name, (job.company_slug or "").replace("-", " ")):
        n = _norm_name(raw or "")
        if len(n) >= 3 and n not in out:
            out.append(n)
        first = re.sub(r"[^a-z0-9]", "", (raw or "").lower().split(" ")[0]) if raw else ""
        if len(first) >= 4 and first not in out:
            out.append(first)
    return out


def _variants(url: str) -> list[str]:
    """https/http and www/non-www variants (LinkedIn website fields are often stale)."""
    p = urlparse(url if "://" in url else "https://" + url)
    host = p.netloc.lower()
    alt = host[4:] if host.startswith("www.") else "www." + host
    path = p.path or "/"
    out = []
    for h in (host, alt):
        for sch in ("https", "http"):
            u = f"{sch}://{h}{path}"
            if u not in out:
                out.append(u)
    first = url if "://" in url else "https://" + url
    return [first] + [u for u in out if u != first]


def _candidate_slugs(job: LinkedInJob, website: Optional[str]) -> list[str]:
    seen, out = set(), []

    def add(s):
        s = (s or "").strip().lower()
        if s and s not in seen and 2 <= len(s) <= 40:
            seen.add(s)
            out.append(s)

    if website:
        add(_tld(website).domain)
    if job.company_slug:
        add(job.company_slug)
        add(job.company_slug.replace("-", ""))
        add(re.sub(r"-(inc|llc|ai|hq|co|corp|group|labs|technologies)$", "", job.company_slug))
    if job.company_name:
        n = job.company_name.lower()
        add(re.sub(r"[^a-z0-9]+", "", n))
        add(re.sub(r"[^a-z0-9]+", "-", n).strip("-"))
        add(_norm_name(job.company_name))
    return out[:6]


class JobSourceAgent:
    def __init__(self, use_browser: bool = True, max_pages: int = 10):
        self.use_browser = use_browser
        self.max_pages = max_pages
        self.browser = Browser() if use_browser else None
        self.nav = Navigator()
        self._client: Optional[httpx.AsyncClient] = None

    async def __aenter__(self):
        self._client = make_client()
        return self

    async def __aexit__(self, *exc):
        await self.close()

    async def close(self):
        if self._client:
            await self._client.aclose()
            self._client = None
        if self.browser:
            await self.browser.close()

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = make_client()
        return self._client

    # ------------------------------------------------------------------ public
    async def run(self, linkedin_url: str, *, website_override: Optional[str] = None,
                  company_override: Optional[str] = None) -> Result:
        t0 = time.time()
        res = Result(input=linkedin_url)
        try:
            await asyncio.wait_for(self._run(res, linkedin_url, website_override, company_override), timeout=150)
        except asyncio.TimeoutError:
            res.trace.append("Time budget (150s) reached")
            if not res.ok and res.fallback_url:
                res.ok, res.job_list_url, res.confidence = True, res.fallback_url, "medium"
                res.method, res.ats = "own-site-listing", "own-site"
                res.trace.append(f"Returning best job list seen: {res.fallback_url}")
            elif not res.ok:
                res.error = res.error or "timeout"
        except Exception as e:
            res.error = f"{type(e).__name__}: {e}"
            res.trace.append(f"Error: {res.error}")
        res.elapsed_s = round(time.time() - t0, 1)
        return res

    # ----------------------------------------------------------------- pipeline
    async def _run(self, res: Result, url: str, website_override, company_override):
        trace = res.trace
        if "linkedin.com" in url or url.strip().isdigit():
            job = await fetch_linkedin_job(self.client, url)
        else:  # allow running directly on a company website
            job = LinkedInJob(job_id="", job_url="", company_website=url)
        if company_override:
            job.company_name = company_override
        if website_override:
            job.company_website = website_override
        res.company_name, res.company_website = job.company_name, job.company_website
        res.company_linkedin, res.job_title = job.company_linkedin_url, job.title
        trace += job.notes
        trace.append(f"[1 LinkedIn] company={job.company_name!r} slug={job.company_slug!r} "
                     f"website={job.company_website!r} title={job.title!r}")
        if not job.company_name and not job.company_website:
            res.error = "Could not read company from LinkedIn (rate-limited or job removed)"
            return

        # 2. Off-site apply URL that already points to an ATS
        if job.apply_url:
            m = A.match_ats(job.apply_url)
            trace.append(f"[2 Apply URL] {job.apply_url} -> {m}")
            if m and await self._accept_ats(res, m, "linkedin-apply-url", job):
                return

        website = job.company_website
        if website and any(a in website for a in AGGREGATORS):
            trace.append(f"Website {website} is an aggregator; ignoring")
            website = None

        if not website:
            website = await self._guess_website(job, trace)
            res.company_website = res.company_website or website

        if website:
            if not website.startswith("http"):
                website = "https://" + website
            if await self._crawl(res, job, website):
                return

        # 7. ATS slug probing (works even with no website)
        if await self._probe(res, job, website):
            return

        # 7b. Company-branded careers domains (amazon.jobs, careers.x.com, jobs.x.com)
        for u in await self._branded_career_sites(job, trace):
            if await self._crawl(res, job, u):
                res.method = f"branded-domain+{res.method}"
                return

        # 6b. LLM knowledge fallback (site blocks bots / careers live on a parent company domain):
        #     ask the LLM for the careers URL, then crawl + verify it like any other page.
        if self.nav.enabled and not res.ok:
            guess = await self.nav.guess_careers_url(job.company_name or "", website or "")
            if guess:
                trace.append(f"[6 LLM] suggested careers URL {guess}")
                m = A.match_ats(guess)
                if m and await self._accept_ats(res, m, "llm-suggested", job):
                    return
                if await self._crawl(res, job, guess):
                    res.method = f"llm-suggested+{res.method}"
                    return

        if res.career_page_url and not res.ok:
            res.job_list_url = res.career_page_url
            res.ok = True
            res.confidence = "low"
            res.method = res.method or "careers-page"
            trace.append("No job list detected; returning best careers page (low confidence)")
        elif not res.ok:
            res.error = res.error or "No careers page found"

    async def _guess_website(self, job: LinkedInJob, trace: list[str]) -> Optional[str]:
        """No website on LinkedIn: try {name}.com style domains and keep one whose page
        title mentions the company."""
        tokens = _company_tokens(job)
        if not tokens:
            return None
        cands = []
        for t in tokens[:2]:
            for tld in (".com", ".co", ".ai"):
                cands.append(f"https://www.{t}{tld}/")
        for u in cands:
            got = await self._fetch_page(u)
            if not got:
                continue
            title = HTMLParser(got[1]).css_first("title")
            tt = _norm_name(title.text() if title else "")
            if any(t in tt for t in tokens) and any(t in _reg_domain(got[0]).replace("-", "") for t in tokens):
                trace.append(f"[1b Website guess] {u} (title matches company)")
                return got[0]
        trace.append(f"[1b Website guess] no match among {len(cands)} candidates")
        return None

    async def _unfiltered(self, url: str) -> Optional[str]:
        """/job-category/x/jobs/ -> /jobs/ ; /jobs/department/x -> /jobs ; check it lists jobs."""
        p = urlparse(url)
        segs = [x for x in p.path.split("/") if x]
        cands = []
        for i, sg in enumerate(segs):
            if FILTERED_PATH.search(f"/{sg}/"):
                cands.append("/" + "/".join(segs[:i] + segs[i + 2:]) + "/")
                cands.append("/" + "/".join(segs[:i]) + "/")
        for path in dict.fromkeys(cands):
            u = f"{p.scheme}://{p.netloc}{path.replace('//', '/')}"
            got = await self._fetch_page(u)
            if got:
                n = sum(1 for h, t in got[2] if t and JOB_HREF.search(h))
                if n >= 3:
                    return got[0]
        return None

    async def _branded_career_sites(self, job: LinkedInJob, trace: list[str]) -> list[str]:
        toks = [t for t in _company_tokens(job) if len(t) >= 3][:2]
        cands = [c for t in toks for c in (f"https://www.{t}.jobs/", f"https://careers.{t}.com/", f"https://jobs.{t}.com/")]
        found = []
        for u in cands:
            got = await self._fetch_page(u)
            if got:
                title = HTMLParser(got[1]).css_first("title")
                if any(t in _norm_name(title.text() if title else "") for t in toks) or len(got[2]) > 20:
                    found.append(got[0])
        trace.append(f"[7b Branded careers domains] tried {len(cands)}, live: {found or '-'}")
        return found[:1]

    # ------------------------------------------------------------------- crawl
    async def _crawl(self, res: Result, job: LinkedInJob, website: str) -> bool:
        trace = res.trace
        home_domain = _reg_domain(website)
        self._tokens = _company_tokens(job)
        static_blocked = False
        visited: set[str] = set()
        # frontier: (score, url, label)
        frontier: list[tuple[float, str, str]] = []
        ats_votes: Counter = Counter()
        ats_seen: dict[str, A.AtsMatch] = {}
        ats_on_career: set[str] = set()   # boards seen on a careers page (trusted context)
        best_listing: Optional[tuple[int, str]] = None
        page_count = 0
        rendered_count = 0

        def key(u: str) -> str:
            # Query strings are mostly tracking (trk=, utm_, hsLang=); only listing/search
            # pages keep theirs (they may hold the board id).
            p = urlparse(u.split("#")[0])
            q = p.query if LISTING_URL.search(p.path) or A.match_ats(u) else ""
            return f"{p.netloc.lower().removeprefix('www.')}{p.path.rstrip('/').lower()}?{q}"

        def push(url: str, score: float, label: str):
            u = url.split("#")[0]
            k = key(u)
            if u and k not in visited and all(k != key(f[1]) for f in frontier):
                frontier.append((score, u, label))

        async def analyse(page_url: str, html: str, links: list[tuple[str, str]], extra_urls: list[str],
                          depth: int, source: str, label: str = "") -> None:
            nonlocal best_listing
            # (a) ATS detection: anchors, iframes, scripts, raw text, network requests
            cands = [page_url] + [h for h, _ in links] + extra_urls + A.find_ats_urls_in_text(html)
            tree = HTMLParser(html) if html else None
            if tree:
                for n in tree.css("iframe[src], script[src], form[action]"):
                    cands.append(urljoin(page_url, n.attributes.get("src") or n.attributes.get("action") or ""))
            on_career = bool(CAREER_URL.search(page_url) or CAREER_LABEL.search(label))
            for c in cands:
                m = A.match_ats(c)
                if m:
                    key = f"{m.ats}:{m.slug.lower()}"
                    ats_votes[key] += 1
                    ats_seen.setdefault(key, m)
                    if on_career:
                        ats_on_career.add(key)
            # (b) own-domain job listing detection: count links to *individual job pages*
            #     (job-like URL, or a child of the current careers path) with a short title.
            page_path = urlparse(page_url).path.rstrip("/").lower()
            job_links: set[str] = set()
            for h, t in links:
                hp = urlparse(h).path.rstrip("/").lower()
                if not t or not (3 <= len(t) <= 110) or hp == page_path or _reg_domain(h) != _reg_domain(page_url):
                    continue
                if any(n in h.lower() for n in NEG):
                    continue
                child = bool(page_path) and hp.startswith(page_path + "/")
                if JOB_HREF.search(h) or child:
                    job_links.add(hp)
            role_texts = sum(1 for _, t in links if t and 4 < len(t) < 90 and ROLE_WORDS.search(t))
            # Links to individual jobs dominate; role words only corroborate (category pages
            # like "Engineering / Marketing" have role words but no job links).
            score = 2 * len(job_links) + min(role_texts, len(job_links))
            if LISTING_URL.search(page_url):
                score += 5
            careerish = bool(CAREER_URL.search(page_url))
            # A page reached through a link labelled "Careers" is a careers page whatever its URL
            careerish = careerish or bool(CAREER_LABEL.search(label))
            if careerish and not res.career_page_url:
                res.career_page_url = page_url
            if careerish and len(job_links) >= 3 and (role_texts >= 2 or len(job_links) >= 6):
                if FILTERED_PATH.search(urlparse(page_url).path):
                    score = score // 2      # a category/location slice of the list, not the list
                if not best_listing or score > best_listing[0]:
                    best_listing = (score, page_url)
                    res.fallback_url = page_url.split("#")[0]
            # (c) enqueue outgoing links
            if depth < 3:
                for h, t in links:
                    s = self._score_link(h, t, home_domain)
                    if s > 0:
                        push(h, s - depth * 2, (t or "")[:40])
            trace.append(f"  {source} {page_url} links={len(links)} ats={dict(ats_votes) or '-'} "
                         f"joblinks={len(job_links)} roles={role_texts}")

        rejected: set[str] = set()

        async def decide() -> bool:
            if ats_votes:
                key = self._choose_ats(ats_votes, ats_seen, job, website)
                # A board linked from a non-careers page (homepage, partner logos, news) whose
                # slug looks nothing like the company is probably someone else's: keep crawling.
                if key and key not in ats_on_career and \
                        self._slug_similarity(ats_seen[key].slug, job, website) < 60:
                    if key not in rejected:
                        rejected.add(key)
                        trace.append(f"  skip {key}: off-careers-page board, slug unlike company")
                    return False
                if key:
                    if await self._accept_ats(res, ats_seen[key], "crawl", job):
                        return True
            return False

        # Seed: homepage
        trace.append(f"[3 Crawl] start {website}")
        home = None
        for v in _variants(website)[:4]:
            home = await self._fetch_page(v)
            if home:
                website = v
                break
            trace.append(f"  GET {v} failed")
        depth_of: dict[str, int] = {}
        if home:
            final, html, links = home
            visited.update({key(website), key(final)})
            await analyse(final, html, links, [], 0, "GET")
            page_count += 1
            if (len(links) < 8 or not frontier) and self.browser:
                r = await self.browser.render(website)
                rendered_count += 1
                if not r.error:
                    await analyse(r.final_url, r.html, r.links, r.requests + r.frames, 0, "RENDER")
            base = final
        else:
            trace.append("  homepage fetch failed; trying render")
            static_blocked = True
            base = website
            if self.browser:
                for v in _variants(website)[:3]:
                    r = await self.browser.render(v)
                    rendered_count += 1
                    if not r.error and r.links:
                        base = r.final_url
                        await analyse(r.final_url, r.html, r.links, r.requests + r.frames, 0, "RENDER")
                        break
                    trace.append(f"  render {v}: {(r.error or 'no links (bot wall?)').splitlines()[0][:120]}")
        if await decide():
            return True

        # Common career paths + careers./jobs. subdomains as low-priority seeds
        p = urlparse(base)
        origin = f"{p.scheme or 'https'}://{p.netloc}"
        for cp in COMMON_PATHS:
            push(origin + cp, 3, "common-path")
        for sub in ("careers", "jobs"):
            push(f"https://{sub}.{home_domain}/", 4, "subdomain")

        # LLM help when nothing looks like careers on the homepage
        if self.nav.enabled and not any(s >= 8 for s, _, _ in frontier) and home:
            pick = await self.nav.pick_link(job.company_name or home_domain, home[0],
                                            "find the careers / jobs page", home[2])
            if pick:
                trace.append(f"  [6 LLM] picked {pick[0]} ({pick[1][:80]})")
                push(pick[0], 20, "llm")

        # Best-first crawl
        while frontier and page_count < self.max_pages:
            frontier.sort(key=lambda x: -x[0])
            score, url, label = frontier.pop(0)
            if key(url) in visited:
                continue
            visited.add(key(url))
            depth = 1 if label in ("common-path", "subdomain", "llm") else min(3, depth_of.get(url, 1))
            got = None if (static_blocked and _reg_domain(url) == home_domain) else await self._fetch_page(url)
            if got or label not in ("common-path", "subdomain"):
                page_count += 1
            if not got and self.browser and rendered_count < 5 and label != "common-path" and (
                    static_blocked or _reg_domain(url) != home_domain):
                # Bot wall on plain HTTP but a real browser gets through: render instead.
                r = await self.browser.render(url)
                rendered_count += 1
                if not r.error and r.links:
                    await analyse(r.final_url, r.html, r.links, r.requests + r.frames, 1, "RENDER", label)
                    if await decide():
                        return True
                    continue
            if not got:
                if label != "common-path":
                    trace.append(f"  GET {url} failed")
                continue
            final, html, links = got
            visited.add(key(final))
            if A.match_ats(final):  # redirected straight onto an ATS
                await analyse(final, html, [(final, "")] + links, [], depth, "GET")
            else:
                await analyse(final, html, links, [], depth, "GET", label)
            for h, _ in links:
                depth_of.setdefault(h.split("#")[0], depth + 1)
            if await decide():
                return True
            if best_listing and best_listing[0] >= 30 and not FILTERED_PATH.search(urlparse(best_listing[1]).path):
                trace.append("  strong job list found; stopping crawl")
                break
            # JS-heavy careers page: render it and watch network traffic for an ATS
            careerish = any(k in final.lower() for k in ("career", "job", "join", "opening", "position", "talent"))
            if careerish and self.browser and rendered_count < 4 and (not best_listing or LISTING_URL.search(final)):
                r = await self.browser.render(final)
                rendered_count += 1
                if not r.error:
                    shown = final if urlparse(r.final_url).path == urlparse(final).path else r.final_url
                    await analyse(shown, r.html, r.links, r.requests + r.frames, depth, "RENDER")
                    if await decide():
                        return True
                    if best_listing and best_listing[0] >= 30 and not FILTERED_PATH.search(urlparse(best_listing[1]).path):
                        trace.append("  strong job list found; stopping crawl")
                        break

        if best_listing:
            # job-search?type=X is a filtered view; prefer the unfiltered page when we saw it
            bl = best_listing[1]
            if FILTERED_PATH.search(urlparse(bl).path):
                parent = await self._unfiltered(bl)
                if parent:
                    trace.append(f"  {bl} is a filtered slice; using {parent}")
                    best_listing = (best_listing[0], parent)
                    bl = parent
            if "?" in bl and not re.search(r"[?&](page|size)=", bl):
                base_url = bl.split("?")[0]
                if key(base_url) in visited or await self._fetch_page(base_url):
                    best_listing = (best_listing[0], base_url)
            res.ok, res.job_list_url = True, best_listing[1].split("#")[0]
            res.career_page_url = res.career_page_url or best_listing[1]
            res.method, res.confidence, res.ats = "own-site-listing", "medium", "own-site"
            res.jobs_found = best_listing[0]
            trace.append(f"[4 Detect] own-domain listing page {best_listing[1]} (score {best_listing[0]})")
            return True

        # Last chance with LLM: navigate from the careers page we found
        if self.nav.enabled and res.career_page_url:
            got = await self._fetch_page(res.career_page_url)
            if got:
                pick = await self.nav.pick_link(job.company_name or home_domain, got[0],
                                                "find the page that lists all open jobs", got[2])
                if pick:
                    trace.append(f"  [6 LLM] picked {pick[0]}")
                    m = A.match_ats(pick[0])
                    if m and await self._accept_ats(res, m, "llm", job):
                        return True
        return False

    def _score_link(self, href: str, text: str, home_domain: str) -> float:
        h = href.lower()
        t = (text or "").lower().strip()
        if not h.startswith("http") or any(n in h for n in NEG):
            return 0
        if A.match_ats(href):
            return 30
        if _reg_domain(href) != home_domain:
            # Company-branded job sites on another domain (amazon.jobs, jobs.elastic.co,
            # careers.ey.com ...): host mentions both the company and jobs/careers.
            host = urlparse(h).netloc
            branded = any(tok in host.replace("-", "").replace(".", "") for tok in getattr(self, "_tokens", []))
            if branded and re.search(r"(^|\.)(jobs?|careers?)\.|\.jobs$|\.careers$", host):
                return 22
            if branded and any(k in t for k, w in POS_KEYWORDS if w >= 10):
                return 11
            # Parent-group careers portal with a per-brand path
            # (careers.publicisgroupe.com/epsilon/jobs, jobs.group.com/brand/...)
            first = urlparse(h).path.strip("/").split("/")[0].replace("-", "")
            if re.search(r"(^|\.)(jobs?|careers?)\.", host) and first and \
                    any(tok == first or (len(tok) >= 4 and first.startswith(tok)) for tok in getattr(self, "_tokens", [])):
                return 20
            return 0
        s = 0.0
        for k, w in POS_KEYWORDS:
            if k in t:
                s = max(s, w + 1)
        path = urlparse(h).path
        for k, w in PATH_HINTS:
            if k in path:
                s = max(s, w) + (2 if s else 0)
        sub = urlparse(h).netloc.split(".")[0]
        if sub in ("careers", "jobs", "career", "work", "join") or \
                re.fullmatch(r"(careers?|jobs?)(search|site|portal|board)", sub):
            s += 8
        if s and path.count("/") > 3:
            s -= 2
        return s

    def _slug_similarity(self, slug: str, job: LinkedInJob, website: Optional[str]) -> float:
        names = [_norm_name(job.company_name or ""), (_tld(website).domain if website else ""),
                 _norm_name(job.company_slug or "")] + list(self._tokens or [])
        sl = _norm_name(slug)
        return max((100.0 if (x in sl or sl in x) and min(len(x), len(sl)) >= 3 else fuzz.ratio(sl, x)
                    for x in names if x), default=0.0)

    def _choose_ats(self, votes: Counter, seen: dict, job: LinkedInJob, website: Optional[str]) -> Optional[str]:
        """Several ATS URLs may appear (e.g. partner logos); prefer the one matching the company."""
        names = [_norm_name(job.company_name or ""), (_tld(website).domain if website else ""),
                 _norm_name(job.company_slug or "")]
        best, best_s = None, -1.0
        for key, n in votes.items():
            slug = _norm_name(seen[key].slug)
            sim = max((fuzz.ratio(slug, x) for x in names if x), default=0)
            s = sim + 8 * n
            if s > best_s:
                best, best_s = key, s
        return best

    # ---------------------------------------------------------------- helpers
    async def _fetch_page(self, url: str):
        r = await get(self.client, url, retries=1, timeout=12)
        if r is None or r.status_code >= 400:
            return None
        ctype = r.headers.get("content-type", "")
        if "html" not in ctype and "text" not in ctype:
            return None
        final = str(r.url)
        text = r.text
        tree = HTMLParser(text)
        links = []
        for a in tree.css("a[href]"):
            href = a.attributes.get("href") or ""
            if href.startswith("#"):
                continue
            links.append((urljoin(final, href), a.text(strip=True)[:120] or (a.attributes.get("aria-label") or "")))
        return final, text, links

    async def _accept_ats(self, res: Result, m: A.AtsMatch, method: str, job: LinkedInJob) -> bool:
        n, ok = await self._verify(m)
        res.trace.append(f"[8 Verify] {m.ats}:{m.slug} -> {m.board_url} jobs={n} ok={ok}")
        if not ok:
            return False
        res.ok = True
        res.job_list_url = m.board_url
        res.ats = m.ats
        res.method = method
        res.jobs_found = n
        res.confidence = "high"
        return True

    async def _verify(self, m: A.AtsMatch) -> tuple[Optional[int], bool]:
        api = A.API_PROBES.get(m.ats)
        if api:
            r = await get(self.client, api.format(s=m.slug), retries=1, timeout=12)
            if r is not None and r.status_code == 200:
                try:
                    return A.count_jobs(m.ats, r.json()), True
                except Exception:
                    pass
            # Fall back to the HTML page (some boards disable the public API)
        r = await get(self.client, m.board_url, retries=1, timeout=15)
        if r is not None and r.status_code < 400:
            return None, True
        if r is not None and r.status_code in (403, 429):  # bot wall; URL itself is valid
            return None, True
        return None, False

    async def _lever_board_is_company(self, slug: str, job: LinkedInJob) -> bool:
        """Lever exposes no company name. Its board header logo links to the company's own site or
        to the canonical board: a link to a *different* board, or to a site sharing no company
        token, means the slug belongs to another organisation (e.g. stanford -> stanfordsierra)."""
        r = await get(self.client, f"https://jobs.lever.co/{slug}", retries=0, timeout=8)
        if r is None or r.status_code >= 400:
            return True
        mm = re.search(r'<a[^>]*href="([^"]+)"[^>]*class="main-header-logo"', r.text) or \
            re.search(r'<a[^>]*class="main-header-logo"[^>]*href="([^"]+)"', r.text)
        if not mm:
            return True
        href = mm.group(1)
        host = urlparse(href).netloc.lower()
        if host.endswith("lever.co"):
            other = urlparse(href).path.strip("/").split("/")[0].lower()
            return not other or other == slug.lower()
        label = _norm_name(_tld(href).domain or "")
        toks = [t for t in _company_tokens(job) if len(t) >= 3]
        return not toks or any(t in label or label in t for t in toks if label)

    async def _probe(self, res: Result, job: LinkedInJob, website: Optional[str]) -> bool:
        slugs = _candidate_slugs(job, website)
        res.trace.append(f"[7 Probe] ATS APIs with slugs {slugs}")
        want = _norm_name(job.company_name or "")

        async def one(ats: str, slug: str):
            r = await get(self.client, A.API_PROBES[ats].format(s=slug), retries=0, timeout=10)
            if r is None or r.status_code != 200:
                return None
            try:
                data = r.json()
            except Exception:
                return None
            n = A.count_jobs(ats, data)
            if not n:
                return None
            # Guard against slug collisions: check the board's own company name if exposed
            if ats == "greenhouse":
                rr = await get(self.client, f"https://boards-api.greenhouse.io/v1/boards/{slug}", retries=0, timeout=8)
                try:
                    bname = _norm_name(rr.json().get("name", "")) if rr is not None else ""
                    if want and bname and fuzz.ratio(want, bname) < 70:
                        return None
                except Exception:
                    pass
            if ats == "lever" and not await self._lever_board_is_company(slug, job):
                return None
            return ats, slug, n

        tasks = [one(a, s) for s in slugs for a in ("ashby", "greenhouse", "lever", "smartrecruiters", "workable")]
        hits = [h for h in await asyncio.gather(*tasks) if h]
        if not hits:
            res.trace.append("  no ATS board matched")
            return False
        ats, slug, n = sorted(hits, key=lambda h: -h[2])[0]
        m = A.match_ats(A.API_PROBES[ats].format(s=slug))
        if not m:
            return False
        res.ok, res.job_list_url, res.ats = True, m.board_url, ats
        res.method, res.jobs_found = "ats-probe", n
        res.confidence = "medium"
        res.trace.append(f"  probe hit {ats}:{slug} jobs={n}")
        return True


async def run_one(url: str, **kw) -> Result:
    async with JobSourceAgent() as agent:
        return await agent.run(url, **kw)
