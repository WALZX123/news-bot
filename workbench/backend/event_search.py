"""Bounded event lookup. One instance per workbench lifespan."""
import asyncio

from src.related import event_groups
from .news_management import ARCHIVE_PATTERN


class EventCapacity(Exception):
    pass


class EventSearch:
    def __init__(self, load):
        self._load = load
        self._queries = {}
        self._revision = 0
        self._slots = asyncio.Semaphore(2)

    def invalidate(self):
        self._revision += 1

    async def drain(self):
        await asyncio.gather(*self._queries.values(), return_exceptions=True)

    async def search(self, keyword):
        key = (self._revision, keyword)
        if key not in self._queries:
            if len(self._queries) >= 16:
                raise EventCapacity
            task = asyncio.create_task(self._lookup(key))
            # Observe failures even when the last client has disconnected.
            task.add_done_callback(lambda done: None if done.cancelled() else done.exception())
            self._queries[key] = task
        return await asyncio.shield(self._queries[key])

    async def _lookup(self, key):
        try:
            async with self._slots:
                return await self._load(key[1])
        finally:
            self._queries.pop(key, None)


async def load_events(q, news_db, columns, article):
    async with news_db() as cursor:
        await cursor.execute(f"""SELECT {columns} FROM news_items
            WHERE COALESCE(skip_reason,'') NOT LIKE %s
              AND (%s='' OR LOCATE(%s,title)>0 OR LOCATE(%s,summary)>0)
            ORDER BY id DESC LIMIT 100""", (ARCHIVE_PATTERN, q, q, q))
        rows = await cursor.fetchall()
    return await asyncio.to_thread(render_events, rows, article)


def render_events(rows, article):
    return [[article(row) for row in group] for group in event_groups(rows)]
