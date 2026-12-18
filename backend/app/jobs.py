"""Entrypoints for the Railway cron services, one job per process.

    python -m app.jobs vibe_tags       # Railway cron: 0 */4 * * *
    python -m app.jobs taste_vectors   # Railway cron: 0 3 * * *  (UTC)

Logging is configured here because the job modules only call logger.info(),
and without basicConfig those lines never reach Railway's logs. One
asyncio.run() per process: chain steps inside one coroutine, never two runs.
"""
import asyncio
import logging
import sys

from app.scheduler import aggregate_vibe_tags
from app.taste_vector import compute_taste_vectors

# Job name (the command-line argument) -> the async function to run.
JOBS = {
    "vibe_tags": aggregate_vibe_tags,
    "taste_vectors": compute_taste_vectors,
}


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    job = JOBS.get(sys.argv[1] if len(sys.argv) > 1 else "")
    if job is None:
        # A typo in a Railway start command exits non-zero, so the run shows as failed.
        sys.exit(f"Usage: python -m app.jobs [{' | '.join(JOBS)}]")
    # No try/except on purpose: an exception must propagate so the process exits
    # non-zero and Railway marks the run failed, instead of a silent "success".
    asyncio.run(job())


if __name__ == "__main__":
    main()