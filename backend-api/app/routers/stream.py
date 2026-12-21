"""SSE streaming route handler."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from typing import AsyncGenerator

import orjson
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from ..auth import basic_auth
from ..celery_app import celery_app
from ..deps import redis

logger = logging.getLogger(__name__)

router = APIRouter(tags=["stream"])

_TELEMETRY_KEYS = (
    "requested_encoder", "resolved_encoder", "actual_encoder",
    "hardware_used", "hardware_type", "hardware_device", "render_device",
    "fallback_occurred", "fallback_stage", "fallback_reason", "decoder",
)


def _telemetry_from_info(info: dict) -> dict:
    return {
        key: info[key]
        for key in _TELEMETRY_KEYS
        if info.get(key) is not None
    }


def _terminal_or_progress_event(task_id: str) -> dict | None:
    """Replay durable task state so reconnects cannot miss the terminal event."""
    result = celery_app.AsyncResult(task_id)
    state = str(result.state or "PENDING").upper()
    info = result.info if isinstance(result.info, dict) else {}

    if state in {"STARTED", "PROGRESS"}:
        event = {
            "type": "progress",
            "task_id": task_id,
            "progress": info.get("progress", 0.0),
            "phase": info.get("phase") or "encoding",
        }
        telemetry = _telemetry_from_info(info)
        if telemetry:
            event["telemetry"] = telemetry
        return event
    if state == "SUCCESS":
        stats = info.get("stats") if isinstance(info.get("stats"), dict) else {}
        if not stats and isinstance(result.result, dict):
            stats = result.result
        return {"type": "done", "task_id": task_id, "stats": stats}
    if state == "FAILURE":
        detail = info.get("detail") or info.get("message")
        if not detail:
            try:
                detail = str(result.result or "Compression failed")
            except Exception:
                detail = "Compression failed"
        return {"type": "error", "task_id": task_id, "message": str(detail)}
    if state in {"REVOKED", "CANCELED"}:
        return {"type": "canceled", "task_id": task_id, "message": "Job canceled by user"}
    return None


_CRITICAL_EVENT_TYPES = {"done", "error", "canceled", "telemetry", "connected"}
_QUEUE_MAXSIZE = 128


def _event_type(payload: str) -> str | None:
    try:
        value = orjson.loads(payload)
        if isinstance(value, dict):
            return value.get("type")
    except Exception:
        pass
    return None


async def _enqueue_bounded(queue: asyncio.Queue[str], payload: str) -> None:
    """Enqueue an SSE frame while bounding memory.

    On overflow, drop the oldest non-critical ``log``/``progress``/``ping``
    frame so terminal/telemetry events are never lost.
    """
    try:
        queue.put_nowait(payload)
        return
    except asyncio.QueueFull:
        pass

    incoming_critical = _event_type(payload) in _CRITICAL_EVENT_TYPES
    buffered: list[str] = []
    dropped = False
    while True:
        try:
            item = queue.get_nowait()
        except asyncio.QueueEmpty:
            break
        if not dropped and _event_type(item) not in _CRITICAL_EVENT_TYPES:
            dropped = True
            continue
        buffered.append(item)
    for item in buffered:
        try:
            queue.put_nowait(item)
        except asyncio.QueueFull:
            break

    if dropped:
        try:
            queue.put_nowait(payload)
        except asyncio.QueueFull:
            if incoming_critical:
                await queue.put(payload)
    elif incoming_critical:
        await queue.put(payload)


async def _sse_event_generator(task_id: str, request: Request | None = None) -> AsyncGenerator[bytes, None]:
    """SSE stream combining Redis pubsub messages with periodic heartbeats.

    Heartbeats help keep connections alive across proxies that drop idle SSE.
    """
    channel = f"progress:{task_id}"
    pubsub = redis.pubsub()
    await pubsub.subscribe(channel)

    queue: asyncio.Queue[str] = asyncio.Queue(maxsize=_QUEUE_MAXSIZE)

    await _enqueue_bounded(queue, orjson.dumps({"type": "connected", "task_id": task_id, "ts": time.time()}).decode())
    try:
        replay = await asyncio.to_thread(_terminal_or_progress_event, task_id)
        if replay is not None:
            await _enqueue_bounded(queue, orjson.dumps(replay).decode())
        # Also replay the durable queue snapshot. This covers deployments
        # where the Celery result backend has not yet refreshed, while keeping
        # Redis Pub/Sub as a live transport rather than the source of truth.
        durable_raw = await redis.get(f"job:{task_id}")
        if durable_raw:
            durable = orjson.loads(durable_raw)
            if isinstance(durable, dict):
                telemetry = _telemetry_from_info(durable)
                if telemetry:
                    await _enqueue_bounded(queue, orjson.dumps({
                        "type": "telemetry",
                        "task_id": task_id,
                        "telemetry": telemetry,
                    }).decode())
    except Exception as exc:
        logger.debug("[SSE %s] status replay unavailable: %s", task_id[:8], exc)

    async def reader():
        try:
            async for msg in pubsub.listen():
                if msg.get("type") != "message":
                    continue
                data = msg.get("data")
                # Per-message trace is extremely noisy (ffmpeg progress lines every ~100ms).
                if logger.isEnabledFor(logging.DEBUG):
                    preview = data[:120] if isinstance(data, str) else data
                    logger.debug("[SSE %s] redis: %s", task_id[:8], preview)
                await _enqueue_bounded(queue, str(data))
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error("[SSE %s] pubsub error: %s", task_id[:8], e)
            try:
                await _enqueue_bounded(queue, orjson.dumps({"type": "error", "message": f"[SSE] pubsub error: {e}"}).decode())
            except Exception:
                pass

    async def heartbeater():
        try:
            while True:
                await asyncio.sleep(20)
                try:
                    await _enqueue_bounded(queue, orjson.dumps({"type": "ping", "ts": time.time()}).decode())
                except Exception:
                    pass
        except asyncio.CancelledError:
            pass

    reader_task = asyncio.create_task(reader())
    hb_task = asyncio.create_task(heartbeater())
    try:
        logger.info("[SSE %s] stream opened", task_id[:8])
        while True:
            if request is not None and await request.is_disconnected():
                logger.info("[SSE %s] client disconnected", task_id[:8])
                return
            try:
                data = await asyncio.wait_for(queue.get(), timeout=1.0)
            except asyncio.TimeoutError:
                continue
            if logger.isEnabledFor(logging.DEBUG):
                logger.debug(
                    "[SSE %s] yield %s",
                    task_id[:8],
                    data[:120] if len(data) > 120 else data,
                )
            yield f"data: {data}\n\n".encode()
            if _event_type(data) in {"done", "error", "canceled"}:
                return
    finally:
        logger.info("[SSE %s] stream closed", task_id[:8])
        reader_task.cancel()
        hb_task.cancel()
        with contextlib.suppress(Exception):
            await pubsub.unsubscribe(channel)
            await pubsub.close()


@router.get("/api/stream/{task_id}", dependencies=[Depends(basic_auth)])
async def stream(task_id: str, request: Request):
    return StreamingResponse(
        _sse_event_generator(task_id, request),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        }
    )
