"""
User-Friendly ChatGPT-Style Conversational & Streaming API:
- POST /api/v1/chat/stream -> Real SSE stream (`step`, `artifacts`, `token`, `done`)
- POST /api/v1/chat        -> Clean unified JSON response `{reply, steps, cards, latency_ms}`
"""

from typing import Callable

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from travel_intel.agents.streaming import ChatStreamRequest, run_chat_sync, stream_chat_events


def create_chat_router(get_db_dep: Callable) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["Conversational Travel Concierge"])

    @router.post("/chat/stream")
    def chat_stream(payload: ChatStreamRequest, db: Session = Depends(get_db_dep)):
        return StreamingResponse(
            stream_chat_events(db, payload),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @router.post("/chat")
    def chat_sync(payload: ChatStreamRequest, db: Session = Depends(get_db_dep)):
        return run_chat_sync(db, payload)

    return router
