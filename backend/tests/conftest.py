import os
from urllib.parse import urlparse

import pytest
from sqlalchemy import create_engine, text
from app.database import Base
from dotenv import load_dotenv

load_dotenv()

# Hard guard — refuses to even start pytest against a non-local database.
# The autouse removal narrowed the window where a stray test run could drop_all()
# against production; it didn't close it, since test_api.py hits TestClient(app)
# against whatever .env points at regardless of this fixture. This assertion runs
# at collection time, before any engine or app import touches a real connection.
_host = urlparse(os.environ.get("SYNC_DATABASE_URL", "")).hostname or ""
assert _host in {"localhost", "127.0.0.1", "db", "arcanum_db"}, (
    f"REFUSING to run tests — SYNC_DATABASE_URL points at '{_host}', "
    f"not a local database. Fix .env before running pytest."
)


@pytest.fixture(scope="session")
def create_tables():
    """Create all tables before tests run, drop after.
    NOT autouse — request explicitly in any test needing a live DB.
    The module-level assertion above already guarantees this only ever
    touches a local database, but keeping it non-autouse still avoids
    the unnecessary connection cost for pure-function tests.
    """
    SYNC_DATABASE_URL = os.getenv("SYNC_DATABASE_URL")
    engine = create_engine(SYNC_DATABASE_URL)

    with engine.connect() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.commit()

    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)