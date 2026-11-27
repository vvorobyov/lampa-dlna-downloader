"""HTTP API for download tasks: create, list, retry and delete."""

from __future__ import annotations

import hmac
import urllib.parse
from datetime import datetime, timezone
from typing import Annotated, Any, Literal

from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config import Settings
from app.messages import TEXTS, describe, error_body
from app.db import ACTIVE, Database, Status, TaskRecord
from app.naming import VOICE_MAX_BYTES, build_target, existing_final, sanitize_component
from app.streams import StreamType, split_reserve
from app.urls import lampac_base
from app.urlguard import UrlRejected, check_url_syntax
from app.worker import EXPIRED_TOTAL_KEY, USE_RESERVE_KEY, Worker, temp_dir, work_file

MAX_BODY_BYTES = 1024 * 1024
MAX_HEADERS = 10
TOKEN_HEADER = "X-Api-Token"

MSG_NO_URL = TEXTS["no_url"]
MSG_NO_TITLE = TEXTS["no_title"]
MSG_BAD_FIELD = TEXTS["bad_field"]
MSG_BAD_REQUEST = TEXTS["bad_request"]
MSG_NOT_FOUND = TEXTS["not_found"]
MSG_ALREADY_DONE = TEXTS["already_done"]
MSG_RETRY_NOT_ALLOWED = TEXTS["retry_not_allowed"]
MSG_BAD_TOKEN = TEXTS["bad_token"]
MSG_TOO_LARGE = TEXTS["too_large"]
MSG_STILL_STOPPING = TEXTS["still_stopping"]

# Fields whose problems get their own message instead of the generic "bad field" one.
_FIELD_MESSAGES = (("url", MSG_NO_URL), ("title", MSG_NO_TITLE))
_RETRYABLE = {Status.failed, Status.canceled}


class DownloadRequest(BaseModel):
    """What the Lampa plugin sends; fields it may add later are ignored."""

    model_config = ConfigDict(extra="ignore")

    url: str
    title: str
    qualities: dict[str, str] | None = None
    selected_quality: str | None = None
    url_reserve: str | None = None
    media_type: Literal["movie", "tv"] = "movie"
    original_title: str | None = None
    year: int | None = None
    tmdb_id: int | None = None
    season: Annotated[int, Field(ge=0)] | None = None
    episode: Annotated[int, Field(ge=0)] | None = None
    file_title: str | None = None
    headers: Annotated[dict[str, str], Field(max_length=MAX_HEADERS)] | None = None
    voice_name: str | None = None
    card: dict | None = None
    season_data: dict | None = None
    thumb_url: str | None = None

    @field_validator("url", "title")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value


class TaskOut(BaseModel):
    id: str
    status: Status
    display_name: str | None
    progress: float
    downloaded_bytes: int
    total_bytes: int | None
    speed_bps: float | None
    eta_seconds: int | None
    # Partial file relative to the media folder while the task is active and its stream type is known.
    current_path: str | None
    final_path: str | None
    error: str | None
    created_at: str
    finished_at: str | None
    media_type: str | None
    tmdb_id: int | None
    season: int | None
    episode: int | None
    voice_name: str | None
    # The card's original title: the plugin builds the shared watch-position key from it.
    original_title: str | None


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def task_out(task: TaskRecord, settings: Settings) -> dict[str, Any]:
    """Public view of a task. The stored request is left out: it may carry cookies and other headers."""
    error_code, error_params = describe(task.error)
    current_path = None
    if task.status in ACTIVE and task.stream_type:
        work = work_file(temp_dir(settings, task.id), StreamType(task.stream_type))
        current_path = work.relative_to(settings.media_dir).as_posix()
    return {
        "id": task.id,
        "status": task.status.value,
        "display_name": task.display_name,
        "progress": task.progress,
        "downloaded_bytes": task.downloaded_bytes,
        "total_bytes": task.total_bytes,
        "speed_bps": task.speed_bps,
        "eta_seconds": task.eta_seconds,
        "current_path": current_path,
        "final_path": task.final_path,
        "error": task.error,
        # The error's message code and values, for the plugin to show it in the viewer's language.
        "error_code": error_code,
        "error_params": error_params,
        "created_at": _iso(task.created_at),
        "finished_at": _iso(task.finished_at),
        "media_type": task.media_type,
        "tmdb_id": task.tmdb_id,
        "season": task.season,
        "episode": task.episode,
        "voice_name": task.voice_name,
        "title": task.title,
        "original_title": task.original_title,
    }


def _check_links(body: DownloadRequest, settings: Settings) -> None:
    """Every link the worker may fall back to is checked now, so a bad one never becomes a task."""
    values = [body.url, *(body.qualities or {}).values()]
    if body.url_reserve:
        values.append(body.url_reserve)
    for value in values:
        # Lampa packs a reserve link into one value as "primary or reserve".
        source = split_reserve(value)
        for link in (source.url, source.reserve_url):
            if link is not None:
                check_url_syntax(link, allow_private=settings.allow_private_targets)


def _db(request: Request) -> Database:
    return request.app.state.db


def _worker(request: Request) -> Worker:
    return request.app.state.worker


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _already_done(rel: str) -> JSONResponse:
    return JSONResponse(error_body(MSG_ALREADY_DONE.format(rel=rel)), status_code=409)


def _not_found() -> JSONResponse:
    return JSONResponse(error_body(MSG_NOT_FOUND), status_code=404)


def _visible(db: Database, task_id: str) -> TaskRecord | None:
    """A task as the downloads list knows it: one the user removed from the list is not found."""
    task = db.get(task_id)
    return None if task is None or task.hidden else task


def _original_title(body: DownloadRequest) -> str | None:
    """The title Lampa keys the watch position by: always the card's `original_title`.

    Show cards usually have none (they carry `original_name`), and Lampa then uses an empty
    string, so the card wins over the request field whenever a card was sent.
    """
    if isinstance(body.card, dict) and body.card:
        value = body.card.get("original_title")
        return value if isinstance(value, str) and value else None
    return body.original_title


def _voice_key(voice: str | None) -> str:
    """A voice-over name as it appears in a file name, so spelling variants count as one voice."""
    return sanitize_component(voice or "", VOICE_MAX_BYTES)


router = APIRouter(prefix="/api/downloads")


@router.post("", response_model=TaskOut, status_code=202, responses={200: {"model": TaskOut}})
async def create_download(body: DownloadRequest, request: Request) -> Response:
    settings, db = _settings(request), _db(request)
    _check_links(body, settings)
    voice = (body.voice_name or "").strip() or None
    voice_key = _voice_key(voice)

    def voice_taken(rel_dir: str, base_stem: str) -> bool:
        """Whether the plain episode name already belongs to a different voice-over."""
        owners = [t for t in db.list_in_dir(rel_dir)
                  if t.final_stem == base_stem or (t.final_stem or "").startswith(base_stem + " [")]
        # The same voice asking again must land on its own file, so the duplicate is detected.
        if any(t.final_stem == base_stem and _voice_key(t.voice_name) == voice_key for t in owners):
            return False
        if existing_final(settings.media_dir, rel_dir, base_stem):
            return True
        return any(_voice_key(t.voice_name) != voice_key for t in owners)

    # No awaits from here to the insert: two identical requests cannot both pass the duplicate check.
    target = build_target(body.model_dump(), settings, voice_taken)
    active = db.find_active(target.rel_dir, target.final_stem)
    if active is not None:
        return JSONResponse(task_out(active, settings), status_code=200)
    existing = existing_final(settings.media_dir, target.rel_dir, target.final_stem)
    if existing:
        return _already_done(existing)
    task = db.create({
        "request": body.model_dump(),
        "media_type": body.media_type,
        "title": body.title,
        "year": body.year,
        "tmdb_id": body.tmdb_id,
        "season": target.season,
        "episode": target.episode,
        "voice_name": voice,
        "display_name": target.display_name,
        "rel_dir": target.rel_dir,
        "final_stem": target.final_stem,
        "folder_name": target.folder_name,
        "meta_rel_dirs": target.meta_rel_dirs,
        "original_title": _original_title(body),
    })
    _worker(request).wake()
    return JSONResponse(task_out(task, settings), status_code=202)


@router.get("", response_model=list[TaskOut])
async def list_downloads(request: Request) -> Response:
    settings = _settings(request)
    return JSONResponse([task_out(t, settings) for t in _db(request).list_all()])


@router.get("/{task_id}", response_model=TaskOut)
async def get_download(task_id: str, request: Request) -> Response:
    task = _visible(_db(request), task_id)
    if task is None:
        return _not_found()
    return JSONResponse(task_out(task, _settings(request)))


@router.post("/{task_id}/retry", response_model=TaskOut, status_code=202)
async def retry_download(task_id: str, request: Request) -> Response:
    settings, db = _settings(request), _db(request)
    task = _visible(db, task_id)
    if task is None:
        return _not_found()
    if task.status not in _RETRYABLE:
        return JSONResponse(error_body(MSG_RETRY_NOT_ALLOWED), status_code=409)
    if task_id in _worker(request).active_ids():
        # A canceled download is still being killed; queuing it now would race with that cleanup.
        return JSONResponse(error_body(MSG_STILL_STOPPING), status_code=409)
    if task.rel_dir and task.final_stem:
        # The same file may have been requested again or finished since this task stopped.
        active = db.find_active(task.rel_dir, task.final_stem)
        if active is not None:
            return JSONResponse(task_out(active, settings), status_code=200)
        existing = existing_final(settings.media_dir, task.rel_dir, task.final_stem)
        if existing:
            return _already_done(existing)
    stored = dict(task.request or {})
    # A fresh start: back to the main link and a clean expired-link count.
    stored.pop(USE_RESERVE_KEY, None)
    stored.pop(EXPIRED_TOTAL_KEY, None)
    task = db.update(
        task_id, status=Status.queued, attempts=0, expired_hits=0, error=None, finished_at=None,
        progress=0.0, downloaded_bytes=0, total_bytes=None, speed_bps=None, eta_seconds=None,
        stream_type=None, request=stored,
    )
    _worker(request).wake()
    return JSONResponse(task_out(task, settings), status_code=202)


@router.delete("/{task_id}", status_code=204)
async def delete_download(task_id: str, request: Request, files: bool = False) -> Response:
    db = _db(request)
    task = _visible(db, task_id)
    if task is None:
        return _not_found()
    if task.status is Status.done and not files:
        # The record stays, hidden from the list: the card button and the library still need
        # it to find the file, and the file in the media folder is not touched. Asked with
        # `files`, a finished download goes whole below, its file included.
        db.update(task_id, hidden=True)
        return Response(status_code=204)
    # Anything else is removed whole: the download is stopped, its partial files,
    # empty folders and metadata deleted, and the record last. The answer does not wait for
    # that; the task shows as "deleting" until it is gone.
    await _worker(request).delete(task_id, wait=False, files=files)
    return Response(status_code=204)


library_router = APIRouter(prefix="/api")


@library_router.get("/library")
async def library(tmdb_id: int, media_type: Literal["movie", "tv"], request: Request) -> Response:
    """Files of one title that Lampa can play now, plus downloads still in progress."""
    settings = _settings(request)
    base = lampac_base(settings, request)
    items = []
    for task in _db(request).library(tmdb_id, media_type):
        relative_path = stream_url = None
        if task.status is Status.done:
            full = settings.media_dir / (task.final_path or "")
            # A finished task whose file was removed or is empty cannot be played.
            if not task.final_path or not full.is_file() or full.stat().st_size == 0:
                continue
            relative_path = task.final_path
            stream_url = f"{base}/dlna/stream?path={urllib.parse.quote(relative_path, safe='')}"
        items.append({
            "task_id": task.id,
            "status": task.status.value,
            "progress": task.progress,
            "season": task.season,
            "episode": task.episode,
            "voice_name": task.voice_name,
            "relative_path": relative_path,
            "stream_url": stream_url,
            "_order": (task.season or 0, task.episode or 0, task.created_at),
        })
    items.sort(key=lambda item: item["_order"])
    for item in items:
        del item["_order"]
    return JSONResponse(items)


def _validation_message(errors: list[dict[str, Any]]) -> str:
    fields = []
    for error in errors:
        if error.get("type") == "json_invalid":
            return MSG_BAD_REQUEST
        loc = tuple(error.get("loc") or ())
        fields.append(loc[1:] if loc[:1] in (("body",), ("query",)) else loc)
    for name, message in _FIELD_MESSAGES:
        if (name,) in fields:
            return message
    if not fields or not fields[0]:
        return MSG_BAD_REQUEST
    return MSG_BAD_FIELD.format(loc=".".join(str(part) for part in fields[0]))


async def _on_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(error_body(_validation_message(list(exc.errors()))), status_code=422)


async def _on_url_rejected(request: Request, exc: UrlRejected) -> JSONResponse:
    return JSONResponse(error_body(exc.message), status_code=422)


class ApiGuardMiddleware:
    """Checks the API token and caps the request body size before the request reaches a route.

    Runs as plain ASGI so a wrong token is refused before the body is read, and an oversized
    body is refused whether or not the client announced its length.
    """

    def __init__(self, app: ASGIApp, settings: Settings, max_body: int = MAX_BODY_BYTES) -> None:
        self.app = app
        self.settings = settings
        self.max_body = max_body

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        if self._needs_token(scope) and not self._token_ok(headers.get(TOKEN_HEADER)):
            await JSONResponse(error_body(MSG_BAD_TOKEN), status_code=401)(scope, receive, send)
            return
        if self._declared_too_large(headers.get("content-length")):
            await self._too_large(scope, receive, send)
            return
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] != "http.request":
                # The client went away before sending the whole body.
                return
            body += message.get("body", b"")
            if len(body) > self.max_body:
                await self._too_large(scope, receive, send)
                return
            if not message.get("more_body", False):
                break
        await self.app(scope, _replay(bytes(body), receive), send)

    def _needs_token(self, scope: Scope) -> bool:
        path = scope.get("path", "")
        return (bool(self.settings.api_token) and scope.get("method") != "OPTIONS"
                and (path == "/api" or path.startswith("/api/")))

    def _token_ok(self, given: str | None) -> bool:
        if given is None:
            return False
        # Starlette decodes header bytes as latin-1; undo that to compare the raw UTF-8 bytes.
        return hmac.compare_digest(given.encode("latin-1"), self.settings.api_token.encode("utf-8"))

    def _declared_too_large(self, value: str | None) -> bool:
        try:
            return value is not None and int(value) > self.max_body
        except ValueError:
            return False

    async def _too_large(self, scope: Scope, receive: Receive, send: Send) -> None:
        # Close the connection: the rest of the oversized body is never read.
        response = JSONResponse(error_body(MSG_TOO_LARGE), status_code=413, headers={"Connection": "close"})
        await response(scope, receive, send)


def _replay(body: bytes, receive: Receive) -> Receive:
    sent = False

    async def replay() -> Message:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await receive()

    return replay


def install(app: FastAPI, settings: Settings) -> None:
    app.include_router(router)
    app.include_router(library_router)
    app.add_exception_handler(RequestValidationError, _on_validation_error)
    app.add_exception_handler(UrlRejected, _on_url_rejected)
    app.add_middleware(ApiGuardMiddleware, settings=settings)
