import pytest
from sqlalchemy import select, text

from app.config import Settings
from app.db import Database
from app.models import Base, User

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


async def test_initial_migration_is_versioned_and_restart_preserves_state(tmp_path):
    database = Database(Settings(app_database_url=f"sqlite+aiosqlite:///{tmp_path / 'fresh.db'}"))
    await database.initialize()
    async with database.sessions() as db:
        db.add(User(email="kept@example.test", password_hash="opaque-test-hash", role="member"))
        await db.commit()
    await database.initialize()
    async with database.sessions() as db:
        assert await db.scalar(text("SELECT version_num FROM alembic_version")) == "0002"
        assert (await db.scalar(select(User))).email == "kept@example.test"
    await database.close()


async def test_exact_pre_migration_baseline_can_be_adopted_without_recreating_data(tmp_path):
    database = Database(Settings(app_database_url=f"sqlite+aiosqlite:///{tmp_path / 'baseline.db'}"))
    async with database.engine.begin() as connection:
        await connection.run_sync(lambda conn: Base.metadata.create_all(conn, tables=[
            table for name, table in Base.metadata.tables.items() if name not in {"order_reviews", "review_actions"}
        ]))
    async with database.sessions() as db:
        db.add(User(email="baseline@example.test", password_hash="opaque-test-hash", role="admin"))
        await db.commit()
    await database.initialize()
    async with database.sessions() as db:
        assert await db.scalar(text("SELECT version_num FROM alembic_version")) == "0002"
        assert (await db.scalar(select(User))).email == "baseline@example.test"
    await database.close()
