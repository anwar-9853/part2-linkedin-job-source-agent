"""Web app + API for the Job Source Agent.

    uvicorn app:app --host 0.0.0.0 --port 8000

GET  /                      UI: paste 1..10 LinkedIn job URLs
POST /api/resolve           {"url": "..."}            -> result
POST /api/batch             {"urls": ["...", ...]}    -> server-sent events, one result per URL
GET  /api/benchmark/latest  latest benchmark report (JSON)
"""
from __future__ import annotations

import asyncio
import glob
import json
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

if sys.platform == "win32":  # Playwright needs subprocess support on Windows
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from jobsource.agent import JobSourceAgent

ROOT = Path(__file__).parent
MAX_BATCH = int(os.getenv("MAX_BATCH", "10"))
agent: JobSourceAgent | None = None
_sem = asyncio.Semaphore(int(os.getenv("CONCURRENCY", "4")))


@asynccontextmanager
async def lifespan(_app):
    global agent
    agent = JobSourceAgent(use_browser=os.getenv("DISABLE_BROWSER") is None)
    yield
    await agent.close()


app = FastAPI(title="Jobnova - LinkedIn Job Source Agent", lifespan=lifespan)


class One(BaseModel):
    url: str = Field(..., examples=["https://www.linkedin.com/jobs/view/4427787182/"])


class Many(BaseModel):
    urls: list[str]


async def _resolve(url: str) -> dict:
    async with _sem:
        r = await agent.run(url.strip())
        return r.to_dict()


@app.get("/")
async def index():
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/healthz")
async def healthz():
    return {"ok": True, "llm": agent.nav.enabled if agent else False}


@app.post("/api/resolve")
async def resolve(body: One):
    if not body.url.strip():
        raise HTTPException(400, "url is required")
    return JSONResponse(await _resolve(body.url))


@app.post("/api/batch")
async def batch(body: Many):
    urls = [u.strip() for u in body.urls if u.strip()][:MAX_BATCH]
    if not urls:
        raise HTTPException(400, "urls is required")

    async def stream():
        async def job(i: int, u: str):
            return i, await _resolve(u)

        yield f"event: start\ndata: {json.dumps({'total': len(urls)})}\n\n"
        for fut in asyncio.as_completed([job(i, u) for i, u in enumerate(urls)]):
            idx, res = await fut
            yield f"data: {json.dumps({'index': idx, **res})}\n\n"
        yield "event: done\ndata: {}\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/benchmark/latest")
async def latest_benchmark():
    files = sorted(glob.glob(str(ROOT / "results" / "benchmark_*.json")))
    if not files:
        raise HTTPException(404, "no benchmark yet")
    pinned = ROOT / "results" / "official_benchmark.json"
    return JSONResponse(json.loads((pinned if pinned.exists() else Path(files[-1])).read_text(encoding="utf-8")))
