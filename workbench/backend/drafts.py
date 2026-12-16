import asyncio
import json
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from .news_management import ARCHIVE_PATTERN


def initialize(connection):
    # NULL ownership quarantines legacy rows until explicitly assigned.
    connection.execute("""CREATE TABLE IF NOT EXISTS drafts (
        id INTEGER PRIMARY KEY, title TEXT NOT NULL, body TEXT NOT NULL,
        article_ids TEXT NOT NULL, updated_at TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1, archived_at TEXT)""")
    if "archived_at" not in {row["name"] for row in connection.execute("PRAGMA table_info(drafts)")}:
        connection.execute("ALTER TABLE drafts ADD COLUMN archived_at TEXT")
    if "workspace" not in {row["name"] for row in connection.execute("PRAGMA table_info(drafts)")}:
        connection.execute("ALTER TABLE drafts ADD COLUMN workspace TEXT")
    connection.execute("CREATE INDEX IF NOT EXISTS drafts_owner ON drafts(workspace, updated_at DESC, id DESC)")


def draft_row(row):
    if row is None:
        raise HTTPException(404,"草稿不存在")
    item=dict(row)
    item.pop("workspace", None)
    item["article_ids"]=json.loads(item["article_ids"])
    return item

class DraftCreate(BaseModel):
    article_ids: list[int] = Field(default_factory=list,max_length=20)

class DraftUpdate(BaseModel):
    title: str = Field(min_length=1,max_length=160)
    body: str = Field(max_length=25000)
    revision: int = Field(ge=1)


class DraftVersion(BaseModel):
    revision: int = Field(ge=1)

def single_line(value):
    return " ".join(value.split())

def build_router(draft_db, workspace, news_db, article, COLUMNS):
    router = APIRouter()

    @router.get("/drafts")
    def drafts(archived: bool = False):
        with draft_db() as connection:
            condition = "IS NOT NULL" if archived else "IS NULL"
            rows = connection.execute(f"""SELECT id,title,article_ids,updated_at,revision,archived_at FROM drafts
                WHERE workspace=? AND archived_at {condition} ORDER BY updated_at DESC,id DESC LIMIT 100""", (workspace(),))
            return [draft_row(row) for row in rows]

    @router.get("/drafts/{draft_id}")
    def get_draft(draft_id: int):
        with draft_db() as connection:
            return draft_row(connection.execute("SELECT * FROM drafts WHERE workspace=? AND id=?",(workspace(),draft_id)).fetchone())

    @router.post("/drafts", status_code=201)
    async def create_draft(data: DraftCreate):
        ids=list(dict.fromkeys(data.article_ids))
        rows=[]
        if ids:
            async with news_db() as cursor:
                await cursor.execute(f"SELECT {COLUMNS} FROM news_items WHERE id IN ({','.join(['%s']*len(ids))})"
                                     " AND COALESCE(skip_reason,'') NOT LIKE %s", (*ids, ARCHIVE_PATTERN))
                found={row["id"]:article(row) for row in await cursor.fetchall()}
            if len(found)!=len(ids):
                raise HTTPException(409,"部分新闻已不在新闻库，请刷新后重试。")
            rows=[found[i] for i in ids]
        title="新闻简报草稿"
        sections=[]
        for number,row in enumerate(rows,1):
            url = row["url"] or "暂无原文链接"
            sections.append(f"## {number}. {single_line(row['title'])}\n\n{single_line(row['summary'])}\n\n来源：{single_line(row['source'])}\n原文：{url}")
        body="\n\n".join(sections)
        return await asyncio.to_thread(insert_draft, title, body, ids)


    def insert_draft(title, body, ids):
        with draft_db() as connection:
            cursor=connection.execute("INSERT INTO drafts(workspace,title,body,article_ids,updated_at) VALUES(?,?,?,?,?)",
                                      (workspace(),title,body,json.dumps(ids),datetime.now(timezone.utc).isoformat()))
            return draft_row(connection.execute("SELECT * FROM drafts WHERE workspace=? AND id=?",(workspace(),cursor.lastrowid)).fetchone())

    @router.put("/drafts/{draft_id}")
    def update_draft(draft_id: int, data: DraftUpdate):
        if not data.title.strip():
            raise HTTPException(422,"请输入简报标题")
        with draft_db() as connection:
            cursor=connection.execute("""UPDATE drafts SET title=?,body=?,updated_at=?,revision=revision+1
                WHERE workspace=? AND id=? AND revision=? AND archived_at IS NULL""",(data.title.strip(),data.body,datetime.now(timezone.utc).isoformat(),workspace(),draft_id,data.revision))
            row=connection.execute("SELECT * FROM drafts WHERE workspace=? AND id=?",(workspace(),draft_id)).fetchone()
            if cursor.rowcount!=1 and row is not None:
                raise HTTPException(409,"草稿已经更新，请重新打开后再保存。")
            return draft_row(row)


    def change_draft_archive(draft_id, expected, archive):
        condition = "IS NULL" if archive else "IS NOT NULL"
        now = datetime.now(timezone.utc).isoformat()
        with draft_db() as connection:
            updated = connection.execute(f"""UPDATE drafts SET archived_at=?, updated_at=?, revision=revision+1
                WHERE workspace=? AND id=? AND revision=? AND archived_at {condition}""",
                (now if archive else None, now, workspace(), draft_id, expected))
            if not updated.rowcount:
                if not connection.execute("SELECT 1 FROM drafts WHERE workspace=? AND id=?",(workspace(),draft_id)).fetchone():
                    raise HTTPException(404,"草稿不存在。")
                raise HTTPException(409,"简报状态已更新，请刷新后再操作。")
        return Response(status_code=204)


    @router.delete("/drafts/{draft_id}", status_code=204)
    def archive_draft(draft_id: int, data: DraftVersion):
        return change_draft_archive(draft_id, data.revision, True)


    @router.post("/drafts/{draft_id}/restore", status_code=204)
    def restore_draft(draft_id: int, data: DraftVersion):
        return change_draft_archive(draft_id, data.revision, False)

    return router
