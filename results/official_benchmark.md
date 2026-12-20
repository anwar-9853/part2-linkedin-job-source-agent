# Job Source Agent - official benchmark (20 random LinkedIn job postings)

- **Manually verified success (reached the company's job listing page): 15/20 = 75%**
- Agent-reported success: 18/20 = 90%
- Verified ATS job boards (open jobs counted via the ATS public API): 13/20
- Avg time per URL: 45.4s (4 in parallel; wall clock 268s)
- Sample: random 20 of 150 harvested from LinkedIn search (seed=31415). Mode: rule-based crawler + headless Chromium, no LLM key.

| # | Company | Job list page | ATS | Method | Jobs | Verified |
|---|---|---|---|---|---|---|
| 1 | [Cerebras](https://www.linkedin.com/jobs/view/4441200391/) | https://jobs.ashbyhq.com/cerebras | ashby | crawl | 115 | ✅ |
| 2 | [ICON](https://www.linkedin.com/jobs/view/4483155847/) | https://job-boards.greenhouse.io/iconcareers | greenhouse | crawl | 54 | ✅ |
| 3 | [Amplitude](https://www.linkedin.com/jobs/view/4492713781/) | https://jobs.ashbyhq.com/amplitude | ashby | crawl | 50 | ✅ |
| 4 | [Binti](https://www.linkedin.com/jobs/view/4471172353/) | https://jobs.ashbyhq.com/binti | ashby | crawl | 12 | ✅ |
| 5 | [Schneider Electric](https://www.linkedin.com/jobs/view/4499620931/) | https://www.se.com/ww/en/about-us/careers/overview/ |  | careers-page |  | ❌ careers overview page; open jobs not listed on it |
| 6 | [DaVita Kidney Care](https://www.linkedin.com/jobs/view/4503046449/) | https://davita.wd1.myworkdayjobs.com/DKC_External | workday | crawl |  | ✅ |
| 7 | [Coderio](https://www.linkedin.com/jobs/view/4490379952/) | https://jobs.lever.co/coderio | lever | crawl | 44 | ✅ |
| 8 | [Enverus](https://www.linkedin.com/jobs/view/4494029410/) | https://jobs.jobvite.com/drillinginfo/jobs | jobvite | crawl |  | ✅ |
| 9 | [Illumio](https://www.linkedin.com/jobs/view/4494390973/) | https://jobs.ashbyhq.com/illumio | ashby | crawl | 90 | ✅ |
| 10 | [Cloudflare](https://www.linkedin.com/jobs/view/4476442324/) | https://job-boards.greenhouse.io/cloudflare | greenhouse | crawl | 554 | ✅ |
| 11 | [Deel](https://www.linkedin.com/jobs/view/4455894531/) | https://www.deel.com/careers/ |  | careers-page |  | ❌ careers page; open jobs not listed on it |
| 12 | [Amazon](https://www.linkedin.com/jobs/view/4502723939/) | https://atoz.amazon/en-us/jobs/ | own-site | branded-domain+own-site-listing |  | ✅ |
| 13 | [Brigham and Women's Hospital](https://www.linkedin.com/jobs/view/4501592102/) | https://massgeneralbrigham.wd1.myworkdayjobs.com/MGBExternal | workday | crawl |  | ✅ |
| 14 | [Burns Engineering, Inc.](https://www.linkedin.com/jobs/view/4443897211/) | https://job-boards.greenhouse.io/burnsengineeringinc | greenhouse | crawl | 37 | ✅ |
| 15 | [ClosedWon Talent](https://www.linkedin.com/jobs/view/4496636164/) | https://www.closedwontalent.com/control-your-career-book |  | careers-page |  | ❌ wrong page (recruiting firm; picked a book landing page) |
| 16 | [Crawford Thomas Recruiting](https://www.linkedin.com/jobs/view/4475709742/) | - |  | timeout |  | ❌ timeout (recruiting agency site) |
| 17 | [CPS, Inc.](https://www.linkedin.com/jobs/view/4416731151/) | - |  | timeout |  | ❌ timeout (recruiting agency site) |
| 18 | [SentiLink](https://www.linkedin.com/jobs/view/4490431334/) | https://jobs.ashbyhq.com/sentilink | ashby | crawl | 57 | ✅ |
| 19 | [CommonSpirit Health](https://www.linkedin.com/jobs/view/4497761751/) | https://www.commonspirit.careers/search-jobs | own-site | own-site-listing |  | ✅ |
| 20 | [Raising Cane's Chicken Fingers](https://www.linkedin.com/jobs/view/4471106260/) | https://jobs.smartrecruiters.com/RaisingCanes | smartrecruiters | crawl | 620 | ✅ |
