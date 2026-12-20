"""CLI: python cli.py <linkedin job url> [...]"""
import asyncio, json, sys
from jobsource.agent import JobSourceAgent

async def main(urls):
    async with JobSourceAgent() as agent:
        for u in urls:
            r = await agent.run(u)
            print(json.dumps(r.to_dict(), indent=2))

if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
