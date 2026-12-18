import os
from urllib.parse import urlparse

# Tests always run against a dedicated *_test database. The URL is pinned BEFORE
# anything imports app.database. Its load_dotenv(override=False) won't overwrite
# values already set here, so .env can never redirect a test run to dev or prod.
TEST_DB = os.environ.get(
    "TEST_DATABASE_URL", "postgresql://arcanum:arcanum@localhost:5432/arcanum_test"
)
_url = urlparse(TEST_DB)

# Explicit raises, not asserts: this is a safety check, and asserts vanish under python -O.
if _url.hostname not in {"localhost", "127.0.0.1", "db", "arcanum_db"}:
    raise RuntimeError(
        f"REFUSING to run tests: TEST_DATABASE_URL host is {_url.hostname!r}, not local."
    )
if not _url.path.lstrip("/").endswith("_test"):
    raise RuntimeError(
        f"REFUSING to run tests: {_url.path.lstrip('/')!r} is not a *_test database, "
        "and create_tables drops every table on teardown."
    )
os.environ["SYNC_DATABASE_URL"] = TEST_DB
os.environ["DATABASE_URL"] = TEST_DB.replace("postgresql://", "postgresql+asyncpg://", 1)

import pytest  # noqa: E402  (everything below must import after the env is pinned)
from sqlalchemy import create_engine, text  # noqa: E402
from app.database import Base  # noqa: E402
# Registers every table on Base.metadata. Without this, create_all() only builds the
# tables of whatever modules happen to be imported already, which depends on test order.
from app import models  # noqa: E402,F401


@pytest.fixture(scope="session")
def create_tables():
    """Create all tables before tests run, drop after.
    NOT autouse: request explicitly in any test needing a live DB.
    The guards above ensure this only ever touches a local database whose name
    ends in _test, so the drop_all() calls below can't reach dev data.
    """
    engine = create_engine(TEST_DB)

    with engine.connect() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.commit()

    # Drop first: an interrupted earlier run leaves its tables behind, and create_all()
    # never alters an existing table. A model that gained a column since then would
    # fail with UndefinedColumnError. Starting clean makes each run independent.
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)
    engine.dispose()