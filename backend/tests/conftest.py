import os

from cryptography.fernet import Fernet

os.environ.setdefault("APP_ENV", "test")
os.environ["SESSION_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
os.environ.setdefault("BILLING_ENFORCE", "false")  # most tests use users without a subscription
os.environ.setdefault("EMAIL_VERIFICATION", "false")  # tests of ADR-053 turn it on themselves
os.environ.setdefault("JWT_SECRET", "test-secret-test-secret-test-secret-0123")

import asyncpg  # noqa: E402
import pytest  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

TEST_DB = "tgaibot_test"
TEST_DB_URL = f"postgresql+asyncpg://tgaibot:tgaibot@localhost:5432/{TEST_DB}"


@pytest.fixture
async def db():
    """Fresh schema in a separate test database (docker compose Postgres). Skipped when Postgres is down."""
    import app.models  # noqa: F401
    from app.db.base import Base

    try:
        admin = await asyncpg.connect("postgresql://tgaibot:tgaibot@localhost:5432/tgaibot")
    except (OSError, asyncpg.PostgresError):
        pytest.skip("Postgres is not running")
    if not await admin.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", TEST_DB):
        await admin.execute(f'CREATE DATABASE "{TEST_DB}"')
    await admin.close()

    engine = create_async_engine(TEST_DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()
