"""
User-Friendly ChatGPT-Style Async Conversational & Streaming API:
- POST /api/v1/chat/stream -> Non-blocking async SSE stream (`step`, `artifacts`, `token`, `done`)
- POST /api/v1/chat        -> Non-blocking async JSON response `{reply, steps, cards, latency_ms}`
"""

from typing import Callable

from fastapi import APIRouter, Depends
from fastapi.concurrency import iterate_in_threadpool, run_in_threadpool
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from travel_intel.agents.streaming import ChatStreamRequest, run_chat_sync, stream_chat_events


def create_chat_router(get_db_dep: Callable) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["Conversational Travel Concierge"])

    @router.post("/chat/stream")
    async def chat_stream(payload: ChatStreamRequest, db: Session = Depends(get_db_dep)):
        return StreamingResponse(
            iterate_in_threadpool(stream_chat_events(db, payload)),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @router.post("/chat")
    async def chat_sync(payload: ChatStreamRequest, db: Session = Depends(get_db_dep)):
        return await run_in_threadpool(run_chat_sync, db, payload)

    return router
