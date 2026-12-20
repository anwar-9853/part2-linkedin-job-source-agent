"""Applicant Tracking System (ATS) knowledge base.

Most companies host their job list on a third-party ATS (Ashby, Greenhouse,
Lever, Workday, ...). Recognising these hosts is the single most reliable way
to land on the *job listing page* rather than a marketing "careers" page.

For every ATS we know:
  * how to recognise a URL (or an embed snippet) that belongs to it,
  * how to normalise any job / embed / API URL to the board's root listing page,
  * (for the big ones) a public JSON API to verify a board exists and count jobs.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Optional
from urllib.parse import parse_qs, urlparse


@dataclass(frozen=True)
class AtsMatch:
    ats: str          # e.g. "ashby"
    slug: str         # company identifier on the ATS
    board_url: str    # canonical job listing page


def _first_path(u) -> str:
    parts = [p for p in u.path.split("/") if p]
    return parts[0] if parts else ""


def _sub(host: str, suffix: str) -> Optional[str]:
    """Return the left-most label of host if it ends with suffix."""
    if host.endswith(suffix):
        label = host[: -len(suffix)].rstrip(".")
        if label and label not in ("www", "api", "app", "jobs", "careers", "boards"):
            return label.split(".")[-1]
    return None


# Each rule: (ats name, matcher(parsed_url) -> AtsMatch | None)
Rule = Callable[[object], Optional[AtsMatch]]


def _ashby(u):
    h = u.netloc
    if h == "jobs.ashbyhq.com":
        s = _first_path(u)
        if s and s not in ("api", "embed"):
            return AtsMatch("ashby", s, f"https://jobs.ashbyhq.com/{s}")
    if h == "api.ashbyhq.com" and "/job-board/" in u.path:
        s = u.path.split("/job-board/")[1].split("/")[0]
        return AtsMatch("ashby", s, f"https://jobs.ashbyhq.com/{s}")
    return None


def _greenhouse(u):
    h = u.netloc
    if h in ("boards.greenhouse.io", "job-boards.greenhouse.io", "job-boards.eu.greenhouse.io",
             "boards.eu.greenhouse.io"):
        q = parse_qs(u.query)
        if "for" in q:  # embed: /embed/job_board?for=slug
            s = q["for"][0]
        else:
            s = _first_path(u)
            if s in ("embed", "v1", ""):
                return None
        eu = ".eu." in h
        base = "https://job-boards.eu.greenhouse.io" if eu else "https://job-boards.greenhouse.io"
        return AtsMatch("greenhouse", s, f"{base}/{s}")
    if h == "boards-api.greenhouse.io" and "/boards/" in u.path:
        s = u.path.split("/boards/")[1].split("/")[0]
        return AtsMatch("greenhouse", s, f"https://job-boards.greenhouse.io/{s}")
    return None


def _lever(u):
    h = u.netloc
    if h in ("jobs.lever.co", "jobs.eu.lever.co"):
        s = _first_path(u)
        if s:
            return AtsMatch("lever", s, f"https://{h}/{s}")
    if h in ("api.lever.co", "api.eu.lever.co") and "/postings/" in u.path:
        s = u.path.split("/postings/")[1].split("/")[0]
        return AtsMatch("lever", s, f"https://jobs.lever.co/{s}")
    return None


def _workday(u):
    m = re.match(r"^([\w-]+)\.(wd\d+)\.myworkdayjobs\.com$", u.netloc)
    if not m:
        m2 = re.match(r"^([\w-]+)\.(wd\d+)\.myworkdaysite\.com$", u.netloc)
        if not m2:
            return None
        tenant, wd = m2.groups()
        parts = [p for p in u.path.split("/") if p]
        # /recruiting/{tenant}/{site}
        if len(parts) >= 3 and parts[0] == "recruiting":
            return AtsMatch("workday", tenant, f"https://{u.netloc}/recruiting/{parts[1]}/{parts[2]}")
        return None
    tenant, wd = m.groups()
    parts = [p for p in u.path.split("/") if p]
    if parts and re.fullmatch(r"[a-z]{2}(-[A-Za-z]{2})?", parts[0]):  # locale: en-US, es, fr-FR
        parts = parts[1:]
    if parts and parts[0] == "wday":  # /wday/cxs/{tenant}/{site}/jobs
        if len(parts) >= 4:
            parts = [parts[3]]
        else:
            return None
    if not parts:
        return None
    return AtsMatch("workday", tenant, f"https://{u.netloc}/{parts[0]}")


def _smartrecruiters(u):
    h = u.netloc
    if h in ("jobs.smartrecruiters.com", "careers.smartrecruiters.com"):
        s = _first_path(u)
        if s and s.lower() not in ("oneclick-ui", "ni", "sr-jobs"):
            return AtsMatch("smartrecruiters", s, f"https://jobs.smartrecruiters.com/{s}")
    if h == "api.smartrecruiters.com" and "/companies/" in u.path:
        s = u.path.split("/companies/")[1].split("/")[0]
        return AtsMatch("smartrecruiters", s, f"https://jobs.smartrecruiters.com/{s}")
    return None


def _workable(u):
    h = u.netloc
    if h == "apply.workable.com":
        s = _first_path(u)
        if s and s not in ("api", "j"):
            return AtsMatch("workable", s, f"https://apply.workable.com/{s}/")
    s = _sub(h, "workable.com")
    if s and h != "apply.workable.com" and h != "www.workable.com":
        return AtsMatch("workable", s, f"https://apply.workable.com/{s}/")
    return None


def _simple_sub(name: str, suffix: str, path: str = "") -> Rule:
    def rule(u):
        s = _sub(u.netloc, suffix)
        if s:
            return AtsMatch(name, s, f"https://{u.netloc}{path}")
        return None
    return rule


def _bamboohr(u):
    s = _sub(u.netloc, "bamboohr.com")
    if s:
        return AtsMatch("bamboohr", s, f"https://{s}.bamboohr.com/careers")
    return None


def _jobvite(u):
    if u.netloc in ("jobs.jobvite.com", "careers.jobvite.com"):
        s = _first_path(u)
        if s:
            return AtsMatch("jobvite", s, f"https://jobs.jobvite.com/{s}/jobs")
    return None


def _icims(u):
    m = re.match(r"^((?:careers|jobs|uscareers|external)-?[\w-]*)\.icims\.com$", u.netloc)
    if m:
        return AtsMatch("icims", m.group(1), f"https://{u.netloc}/jobs/search?ss=1")
    return None


def _rippling(u):
    if u.netloc == "ats.rippling.com":
        parts = [p for p in u.path.split("/") if p]
        if parts and parts[0] in ("embed",) and len(parts) > 1:
            parts = parts[1:]
        if parts:
            return AtsMatch("rippling", parts[0], f"https://ats.rippling.com/{parts[0]}/jobs")
    return None


def _path_slug(name: str, host: str, template: str, skip=()) -> Rule:
    def rule(u):
        if u.netloc == host:
            s = _first_path(u)
            if s and s not in skip:
                return AtsMatch(name, s, template.format(s=s))
        return None
    return rule


def _comeet(u):
    if u.netloc in ("www.comeet.com", "comeet.com") and u.path.startswith("/jobs/"):
        parts = [p for p in u.path.split("/") if p]
        if len(parts) >= 3:
            return AtsMatch("comeet", parts[1], f"https://www.comeet.com/jobs/{parts[1]}/{parts[2]}")
    return None


def _taleo(u):
    if u.netloc.endswith(".taleo.net") and "careersection" in u.path:
        parts = [p for p in u.path.split("/") if p]
        i = parts.index("careersection") if "careersection" in parts else -1
        if i >= 0 and len(parts) > i + 1:
            return AtsMatch("taleo", u.netloc.split(".")[0],
                            f"https://{u.netloc}/careersection/{parts[i+1]}/jobsearch.ftl")
    return None


def _oracle(u):
    # Oracle Recruiting Cloud: *.oraclecloud.com, or a custom domain serving the same app
    # (e.g. careersearch.stanford.edu/hcmUI/CandidateExperience/en/sites/stanford/)
    if "/hcmUI/CandidateExperience/" in u.path:
        m = re.search(r"(/hcmUI/CandidateExperience/[\w-]+/sites/[\w-]+)", u.path)
        if m:
            slug = u.netloc.split(".")[0] if u.netloc.endswith(".oraclecloud.com") else m.group(1).rsplit("/", 1)[1]
            return AtsMatch("oracle", slug, f"https://{u.netloc}{m.group(1)}/requisitions")
    return None


def _successfactors(u):
    if "successfactors" in u.netloc and ("career" in u.path.lower() or "company=" in u.query):
        q = parse_qs(u.query)
        c = q.get("company", [u.netloc.split(".")[0]])[0]
        return AtsMatch("successfactors", c, f"https://{u.netloc}{u.path}?{u.query}" if u.query else f"https://{u.netloc}{u.path}")
    return None


def _ukg(u):
    if u.netloc.endswith("ultipro.com") and "/JobBoard/" in u.path:
        m = re.search(r"(/[\w]+/JobBoard/[\w-]+)", u.path)
        if m:
            return AtsMatch("ukg", m.group(1).split("/")[1], f"https://{u.netloc}{m.group(1)}/")
    if u.netloc.endswith("ukg.net") and "/JobBoard/" in u.path:
        m = re.search(r"(/[\w]+/JobBoard/[\w-]+)", u.path)
        if m:
            return AtsMatch("ukg", m.group(1).split("/")[1], f"https://{u.netloc}{m.group(1)}/")
    return None


def _paylocity(u):
    if u.netloc == "recruiting.paylocity.com" and "/Jobs/" in u.path:
        m = re.search(r"/Recruiting/Jobs/All/([\w-]+)", u.path, re.I)
        if m:
            return AtsMatch("paylocity", m.group(1), f"https://recruiting.paylocity.com/Recruiting/Jobs/All/{m.group(1)}")
    return None


def _adp(u):
    if u.netloc == "workforcenow.adp.com" and "recruitment" in u.path:
        q = parse_qs(u.query)
        if "cid" in q:
            return AtsMatch("adp", q["cid"][0],
                            f"https://workforcenow.adp.com/mascsr/default/mdf/recruitment/recruitment.html?cid={q['cid'][0]}")
    if u.netloc == "myjobs.adp.com":
        s = _first_path(u)
        if s:
            return AtsMatch("adp", s, f"https://myjobs.adp.com/{s}/cx/job-listing")
    return None


def _eightfold(u):
    s = _sub(u.netloc, "eightfold.ai")
    if s and s != "app":
        return AtsMatch("eightfold", s, f"https://{u.netloc}/careers")
    return None


def _avature(u):
    if u.netloc.endswith(".avature.net"):
        return AtsMatch("avature", u.netloc.split(".")[0], f"https://{u.netloc}/careers")
    return None


def _healthcaresource(u):
    if u.netloc.endswith("healthcaresource.com") and u.path.startswith("/CS/"):
        parts = [p for p in u.path.split("/") if p]
        if len(parts) >= 2:
            return AtsMatch("healthcaresource", parts[1], f"https://{u.netloc}/CS/{parts[1]}/#/search")
    return None


def _paycom(u):
    if u.netloc.endswith("paycomonline.net") and "/ats/" in u.path:
        q = parse_qs(u.query)
        if "clientkey" in q:
            k = q["clientkey"][0]
            return AtsMatch("paycom", k, f"https://www.paycomonline.net/v4/ats/web.php/jobs?clientkey={k}")
    return None


def _dayforce(u):
    if u.netloc == "jobs.dayforcehcm.com":
        parts = [p for p in u.path.split("/") if p]
        if parts and re.fullmatch(r"[a-z]{2}-[A-Z]{2}", parts[0]):
            parts = parts[1:]
        if len(parts) >= 2:
            return AtsMatch("dayforce", parts[0], f"https://jobs.dayforcehcm.com/en-US/{parts[0]}/{parts[1]}")
    return None


def _csod(u):
    if u.netloc.endswith(".csod.com") and "careersite" in u.path.lower():
        m = re.search(r"(/ux/ats/careersite/\d+)", u.path, re.I)
        if m:
            return AtsMatch("cornerstone", u.netloc.split(".")[0], f"https://{u.netloc}{m.group(1)}/home?c={u.netloc.split('.')[0]}")
    return None


def _query_board(name: str, host_suffix: str, path_must: str) -> Rule:
    """Boards whose listing URL is identified by host + path (+ query), e.g. BrassRing."""
    def rule(u):
        if u.netloc.endswith(host_suffix) and path_must in u.path.lower():
            return AtsMatch(name, u.netloc.split(".")[0], f"https://{u.netloc}{u.path}" + (f"?{u.query}" if u.query else ""))
        return None
    return rule


RULES: list[Rule] = [
    _healthcaresource, _paycom, _dayforce, _csod,
    _query_board("brassring", "brassring.com", "/tgnewui/"),
    _simple_sub("applicantpro", "applicantpro.com", "/jobs/"),
    _simple_sub("isolvedhire", "isolvedhire.com", "/jobs/"),
    _simple_sub("hrmdirect", "hrmdirect.com", "/employment/job-openings.php"),
    _path_slug("hireology", "careers.hireology.com", "https://careers.hireology.com/{s}"),
    _ashby, _greenhouse, _lever, _workday, _smartrecruiters, _workable, _bamboohr,
    _jobvite, _icims, _rippling, _comeet, _taleo, _oracle, _successfactors, _ukg,
    _paylocity, _adp, _eightfold, _avature,
    _simple_sub("recruitee", "recruitee.com"),
    _simple_sub("teamtailor", "teamtailor.com", "/jobs"),
    _simple_sub("breezy", "breezy.hr"),
    _simple_sub("personio", "jobs.personio.de"),
    _simple_sub("personio", "jobs.personio.com"),
    _simple_sub("jazzhr", "applytojob.com", "/apply"),
    _simple_sub("pinpoint", "pinpointhq.com", "/jobs"),
    _simple_sub("homerun", "homerun.co"),
    _simple_sub("freshteam", "freshteam.com", "/jobs"),
    _simple_sub("zohorecruit", "zohorecruit.com", "/jobs/Careers"),
    _simple_sub("trinet", "hire.trakstar.com"),
    _path_slug("gem", "jobs.gem.com", "https://jobs.gem.com/{s}"),
    _path_slug("dover", "app.dover.com", "https://app.dover.com/jobs/{s}"),
    _path_slug("join", "join.com", "https://join.com/companies/{s}", skip=("candidates",)),
    _path_slug("wellfound", "wellfound.com", "https://wellfound.com/company/{s}/jobs"),
    _path_slug("polymer", "jobs.polymer.co", "https://jobs.polymer.co/{s}"),
    _path_slug("trakstar", "hire.withgoogle.com", "https://hire.withgoogle.com/public/jobs/{s}"),
]

ATS_HOST_HINTS = (
    "ashbyhq.com", "greenhouse.io", "lever.co", "myworkdayjobs.com", "myworkdaysite.com",
    "smartrecruiters.com", "workable.com", "bamboohr.com", "jobvite.com", "icims.com",
    "rippling.com", "comeet.com", "taleo.net", "oraclecloud.com", "successfactors",
    "ultipro.com", "ukg.net", "paylocity.com", "adp.com", "eightfold.ai", "avature.net",
    "recruitee.com", "teamtailor.com", "breezy.hr", "personio.de", "personio.com",
    "applytojob.com", "pinpointhq.com", "homerun.co", "freshteam.com", "zohorecruit.com",
    "jobs.gem.com", "app.dover.com", "join.com", "polymer.co", "healthcaresource.com",
    "paycomonline.net", "dayforcehcm.com", "csod.com", "brassring.com", "applicantpro.com",
    "isolvedhire.com", "hrmdirect.com", "hireology.com",
)


def match_ats(url: str) -> Optional[AtsMatch]:
    try:
        u = urlparse(url.strip())
    except ValueError:
        return None
    if not u.netloc:
        return None
    u = u._replace(netloc=u.netloc.lower().split(":")[0])
    for rule in RULES:
        try:
            m = rule(u)
        except Exception:  # defensive: a bad URL must never break discovery
            m = None
        if m and m.slug and len(m.slug) < 80:
            return m
    return None


# Embedded boards often appear only inside <script> tags or JSON blobs,
# not as <a href>. Grep raw HTML for any URL on a known ATS host.
_ATS_URL_RE = re.compile(
    r"https?:(?:\\?/){2}[\w.-]*(?:" + "|".join(re.escape(h) for h in ATS_HOST_HINTS) + r")[^\s\"'<>)\\]*",
    re.I,
)


def find_ats_urls_in_text(text: str) -> list[str]:
    out = []
    for m in _ATS_URL_RE.finditer(text or ""):
        out.append(m.group(0).replace("\\/", "/"))
    # Greenhouse embed config: Grnhse.Settings / "boardToken": "slug"
    for m in re.finditer(r"(?:boardToken|board_token|for)\s*[:=]\s*[\"']([\w-]+)[\"']", text or ""):
        if "greenhouse" in (text or "").lower():
            out.append(f"https://job-boards.greenhouse.io/{m.group(1)}")
    return out


# ---------------------------------------------------------------- verification
# Public, unauthenticated JSON endpoints that list a board's open jobs.
API_PROBES = {
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{s}",
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{s}/jobs",
    "lever": "https://api.lever.co/v0/postings/{s}?mode=json&limit=200",
    "smartrecruiters": "https://api.smartrecruiters.com/v1/companies/{s}/postings?limit=100",
    "workable": "https://apply.workable.com/api/v1/widget/accounts/{s}",
    "recruitee": "https://{s}.recruitee.com/api/offers/",
}


def count_jobs(ats: str, payload) -> Optional[int]:
    try:
        if ats == "ashby":
            return len(payload.get("jobs", []))
        if ats == "greenhouse":
            return len(payload.get("jobs", []))
        if ats == "lever":
            return len(payload) if isinstance(payload, list) else None
        if ats == "smartrecruiters":
            return int(payload.get("totalFound", len(payload.get("content", []))))
        if ats == "workable":
            return len(payload.get("jobs", []))
        if ats == "recruitee":
            return len(payload.get("offers", []))
    except Exception:
        return None
    return None
