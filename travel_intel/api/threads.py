"""
Server-side Chat Thread Persistence API.
Stores threads in DB so history is accessible from any browser/session.
Routes: GET/POST /api/v1/threads, PUT/DELETE /api/v1/threads/{thread_id}
"""

import json
from datetime import datetime, timezone
from typing import Callable, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from travel_intel.db.models import ChatThread


# ── Pydantic schemas ──────────────────────────────────────────────────────────

class ThreadCreate(BaseModel):
    id: str                        # client-generated e.g. th_1234_abcd
    title: str = "New Travel Chat"
    messages: list = []


class ThreadUpdate(BaseModel):
    title: Optional[str] = None
    messages: Optional[list] = None


class ThreadOut(BaseModel):
    id: str
    title: str
    messages: list
    created_at: str
    updated_at: str

    model_config = {"from_attributes": True}


# ── Router factory ────────────────────────────────────────────────────────────

def create_threads_router(get_db: Callable) -> APIRouter:
    router = APIRouter(prefix="/api/v1/threads", tags=["threads"])

    def _serialize(t: ChatThread) -> dict:
        msgs = t.messages_json
        if isinstance(msgs, str):
            try:
                msgs = json.loads(msgs)
            except Exception:
                msgs = []
        return {
            "id": t.thread_id,
            "title": t.title,
            "messages": msgs or [],
            "created_at": t.created_at.isoformat(),
            "updated_at": t.updated_at.isoformat(),
        }

    @router.get("")
    def list_threads(db: Session = Depends(get_db)):
        """Return all threads, newest first (max 50)."""
        rows = (
            db.execute(
                select(ChatThread)
                .order_by(ChatThread.updated_at.desc())
                .limit(50)
            )
            .scalars()
            .all()
        )
        return {"threads": [_serialize(r) for r in rows]}

    @router.post("", status_code=201)
    def create_thread(body: ThreadCreate, db: Session = Depends(get_db)):
        """Create or upsert a thread (idempotent on thread_id)."""
        existing = db.scalar(
            select(ChatThread).where(ChatThread.thread_id == body.id)
        )
        if existing:
            return {"thread": _serialize(existing)}

        t = ChatThread(
            thread_id=body.id,
            title=body.title[:200],
            messages_json=json.dumps(body.messages),
        )
        db.add(t)
        db.commit()
        db.refresh(t)
        return {"thread": _serialize(t)}

    @router.put("/{thread_id}")
    def update_thread(thread_id: str, body: ThreadUpdate, db: Session = Depends(get_db)):
        """Update title and/or messages of an existing thread."""
        t = db.scalar(select(ChatThread).where(ChatThread.thread_id == thread_id))
        if not t:
            raise HTTPException(status_code=404, detail="Thread not found")

        if body.title is not None:
            t.title = body.title[:200]
        if body.messages is not None:
            t.messages_json = json.dumps(body.messages)
        t.updated_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(t)
        return {"thread": _serialize(t)}

    @router.delete("/{thread_id}", status_code=204)
    def delete_thread(thread_id: str, db: Session = Depends(get_db)):
        """Permanently delete a thread."""
        t = db.scalar(select(ChatThread).where(ChatThread.thread_id == thread_id))
        if not t:
            raise HTTPException(status_code=404, detail="Thread not found")
        db.delete(t)
        db.commit()

    return router
