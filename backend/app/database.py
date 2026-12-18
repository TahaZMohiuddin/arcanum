from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from sqlalchemy.orm import DeclarativeBase
from dotenv import load_dotenv
import os

# Only load .env if it exists — in production (Railway), env vars are injected directly.
# override=False ensures Railway's injected vars are never overwritten by a local .env file.
dotenv_path = os.path.join(os.path.dirname(__file__), '..', '.env')
if os.path.exists(dotenv_path):
    load_dotenv(dotenv_path, override=False)

DATABASE_URL = os.getenv("DATABASE_URL", "")

# Supabase and most Postgres providers return postgresql:// — ensure async driver is always used
if DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+asyncpg://", 1)

# echo=True logs every SQL statement with its parameters (emails, password hashes,
# vectors) into Railway's logs. Set SQL_ECHO=1 locally when debugging a query.
engine = create_async_engine(DATABASE_URL, echo=os.getenv("SQL_ECHO") == "1")
AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False)

class Base(DeclarativeBase):
    pass

async def get_db():
    async with AsyncSessionLocal() as session:
        yield session