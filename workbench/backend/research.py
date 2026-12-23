"""Topic HTTP contracts, evidence checks and export orchestration."""
import asyncio
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, Field

from .research_store import TopicStore


class ResearchItem(BaseModel):
    news_id: int = Field(gt=0)
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    quote: str = Field(default="", max_length=500)
    claim: str = Field(default="", max_length=500)
    origin: str = Field(default="", max_length=240)
    source_type: Literal["未知", "原始文件", "原创报道", "转载", "评论"] = "未知"
    verdict: Literal["待核实", "原文支持", "存在争议", "已更正"] = "待核实"


class ResearchTopic(BaseModel):
    id: int | None = Field(default=None, gt=0)
    revision: int = Field(default=0, ge=0)
    title: str = Field(min_length=1, max_length=160)
    keyword: str = Field(default="", max_length=80)
    stage: Literal["待观察", "候选选题", "调查中", "资料齐备", "创作中", "已完成", "已归档"]
    notes: str = Field(default="", max_length=8000)
    items: list[ResearchItem] = Field(max_length=30)


def build_router(connect, workspace, selected_articles, article):
    router = APIRouter()

    def store():
        return TopicStore(connect, workspace())

    @router.get("/research")
    def research_list(limit: int | None = Query(None, ge=1, le=50),
                      cursor: str = Query("", max_length=100),
                      q: str = Query("", max_length=120), stage: str = Query("", max_length=20)):
        before = None
        if cursor:
            stamp, _, identifier = cursor.rpartition("|")
            try:
                datetime.fromisoformat(stamp)
            except ValueError:
                raise HTTPException(422, "[research.cursor] 请从第一页重新查询。") from None
            if not identifier.isdecimal() or not 0 < int(identifier) < 2**63 or limit is None:
                raise HTTPException(422, "[research.cursor] 请从第一页重新查询。")
            before = (stamp, int(identifier))
        page = store().list_topics(limit, before, q, stage)
        return page if limit is not None else page["topics"]

    def previous_evidence(repository, identifier, version):
        return {(entry["news_id"], entry["revision"]): entry["article"]
                for entry in repository.saved_research(identifier, version)["items"]}

    @router.get("/research/{identifier}/export/{kind}")
    def export_topic(identifier: int, kind: Literal["docx", "csv"], version: int = Query(ge=1)):
        from .research_export import MIME, csv_bytes, docx_bytes
        topic = store().saved_research(identifier, version)
        render = docx_bytes if kind == "docx" else csv_bytes
        return Response(render(topic, version), media_type=MIME[kind], headers={"Cache-Control":"no-store"})

    @router.post("/research")
    async def save_research(topic: ResearchTopic):
        ids = [item.news_id for item in topic.items]
        if not topic.title.strip() or len(set(ids)) != len(ids):
            raise HTTPException(422, "请填写标题并移除重复新闻。")
        repository = store()
        retained = {}
        if topic.id:
            retained = await asyncio.to_thread(previous_evidence, repository, topic.id, topic.revision)
        fresh = [i.news_id for i in topic.items if (i.news_id, i.revision) not in retained]
        current = {r["id"]: article(r) for r in await selected_articles(fresh)} if fresh else {}
        payload = topic.model_dump(exclude={"id", "revision", "items"})
        payload["items"] = []
        for item in topic.items:
            record = retained.get((item.news_id, item.revision)) or current[item.news_id]
            if record["revision"] != item.revision:
                raise HTTPException(409, f"[research.article_changed #{item.news_id}] 新闻已更新，请重新选择，核对摘录。")
            if item.quote and not any(item.quote in (record[key] or "") for key in ("summary", "title")):
                raise HTTPException(422, f"[research.quote_mismatch #{item.news_id}] 证据须逐字摘自该条新闻的标题或 RSS 摘录。")
            if item.verdict == "原文支持" and not (item.quote.strip() and item.claim.strip()):
                raise HTTPException(422, f"[research.support_missing #{item.news_id}] 标记原文支持时请填写事实和证据。")
            payload["items"].append(dict(item.model_dump(), article=record))
        return await asyncio.to_thread(repository.persist_topic, topic.id, topic.revision, payload)

    return router
