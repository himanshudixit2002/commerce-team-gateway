from pathlib import Path

from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import Settings
class Database:
    def __init__(self, settings: Settings):
        if settings.app_database_url.startswith("sqlite"):
            Path(".local").mkdir(mode=0o700, exist_ok=True)
        self.engine = create_async_engine(settings.app_database_url, pool_pre_ping=True)
        if settings.app_database_url.startswith("sqlite"):
            @event.listens_for(self.engine.sync_engine, "connect")
            def sqlite_foreign_keys(connection, _):
                connection.execute("PRAGMA foreign_keys=ON")
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

    async def initialize(self):
        from alembic import command
        from alembic.config import Config

        def migrate(connection):
            config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        async with self.engine.begin() as conn:
            await conn.run_sync(migrate)

    async def close(self):
        await self.engine.dispose()
