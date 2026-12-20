# Playwright's official image ships Chromium + all system deps.
FROM mcr.microsoft.com/playwright/python:v1.66.0-noble

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && playwright install chromium

COPY jobsource ./jobsource
COPY static ./static
COPY results ./results
COPY app.py benchmark.py cli.py ./

ENV PORT=8000 CONCURRENCY=4 PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["sh", "-c", "uvicorn app:app --host 0.0.0.0 --port ${PORT}"]
