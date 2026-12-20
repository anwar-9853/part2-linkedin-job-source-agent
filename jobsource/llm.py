"""Optional LLM navigator (GPT-6 Astra via an OpenAI-compatible endpoint).

The rule-based crawler handles the large majority of sites. When it gets stuck
(no link looks like "careers", or nothing on the careers page looks like a job
list) we let the model read the page's links and choose where to go next - the
way a person would. Enabled only when GPT6_ASTRA (or OPENAI_API_KEY) is set;
LLM_BASE_URL points at the gateway serving gpt-6-astra. Without a key the agent
runs purely rule-based.
"""
from __future__ import annotations

import json
import logging
import os
from typing import Optional

log = logging.getLogger("jobsource.llm")

MODEL = os.getenv("LLM_MODEL", "gpt-6-astra")


def _schema(name: str, props: dict, required: list[str]) -> dict:
    return {"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": {
        "type": "object", "properties": props, "required": required, "additionalProperties": False}}}


_PICK = _schema("pick_link", {
    "choice": {"type": ["integer", "null"], "description": "Index of the best link, or null if none fits."},
    "reason": {"type": "string"},
}, ["choice", "reason"])
_GUESS = _schema("careers_url", {"url": {"type": ["string", "null"]}}, ["url"])


class Navigator:
    def __init__(self):
        self.enabled = False
        self.client = None
        if os.getenv("JOBSOURCE_DISABLE_LLM"):
            return
        key = os.getenv("GPT6_ASTRA") or os.getenv("OPENAI_API_KEY")
        # A GPT6_ASTRA gateway key is useless without its gateway URL (api.openai.com rejects it).
        if not key or (os.getenv("GPT6_ASTRA") and not os.getenv("LLM_BASE_URL")):
            return
        try:
            import openai
            self.client = openai.AsyncOpenAI(api_key=key, base_url=os.getenv("LLM_BASE_URL") or None,
                                             timeout=30, max_retries=1)
            self.enabled = True
        except Exception as e:  # SDK missing or misconfigured -> rule-based only
            log.info("LLM navigator disabled: %s", e)

    async def _ask(self, prompt: str, fmt: dict) -> Optional[dict]:
        import openai
        try:
            resp = await self.client.chat.completions.create(
                model=MODEL, response_format=fmt,
                messages=[{"role": "user", "content": prompt}],
            )
            msg = resp.choices[0].message
            if getattr(msg, "refusal", None) or not msg.content:
                return None
            return json.loads(msg.content)
        except openai.APIStatusError as e:
            log.warning("LLM API error %s: %s", e.status_code, e.message)
        except openai.APIConnectionError as e:
            log.warning("LLM connection error: %s", e)
        except (json.JSONDecodeError, IndexError):
            log.warning("LLM returned unparsable output")
        return None

    async def pick_link(self, company: str, page_url: str, goal: str,
                        links: list[tuple[str, str]]) -> Optional[tuple[str, str]]:
        if not self.enabled or not links:
            return None
        links = links[:200]
        listing = "\n".join(f"[{i}] {t[:80]!r} -> {h[:160]}" for i, (h, t) in enumerate(links))
        data = await self._ask(
            f"You are a web navigation agent looking for the job listings of the company "
            f"{company!r}.\nCurrent page: {page_url}\nGoal: {goal}\n\n"
            "Pick the single link most likely to lead to the company's own page listing its open "
            "jobs (a careers page, 'open positions', or an ATS board such as Greenhouse, Lever, "
            "Ashby, Workday). Ignore job aggregators (Indeed, Glassdoor, LinkedIn), news, and blog "
            "posts. Return null if no link fits.\n\nLinks:\n" + listing, _PICK)
        i = (data or {}).get("choice")
        if isinstance(i, int) and 0 <= i < len(links):
            return links[i][0], data.get("reason", "")
        return None

    async def guess_careers_url(self, company: str, website: str) -> Optional[str]:
        """Ask the model for the company's careers / job-board URL from its own knowledge.
        The agent always fetches and verifies the answer, so a wrong guess costs one request."""
        if not self.enabled or not company:
            return None
        data = await self._ask(
            f"Company: {company}\nWebsite: {website or 'unknown'}\n"
            "What is the URL of this company's official page listing its open jobs "
            "(its careers site or ATS board, e.g. Workday/Greenhouse/Lever)? "
            "Return null if you are not confident.", _GUESS)
        u = (data or {}).get("url")
        return u if isinstance(u, str) and u.startswith("http") else None
