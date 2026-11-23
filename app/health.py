from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request

from app import __version__

UNAVAILABLE = "unavailable"

router = APIRouter()


async def _first_line(*cmd: str) -> str:
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        out, _ = await proc.communicate()
    except OSError:
        return UNAVAILABLE
    if proc.returncode != 0:
        return UNAVAILABLE
    lines = out.decode(errors="replace").splitlines()
    return lines[0].strip() if lines and lines[0].strip() else UNAVAILABLE


async def tool_versions() -> dict[str, str]:
    yt_dlp, ffmpeg = await asyncio.gather(
        _first_line("yt-dlp", "--version"),
        _first_line("ffmpeg", "-version"),
    )
    return {"yt_dlp": yt_dlp, "ffmpeg": ffmpeg}


@router.get("/health")
async def health(request: Request) -> dict[str, str]:
    versions = getattr(request.app.state, "versions", None) or {}
    return {
        "status": "ok",
        "version": __version__,
        "yt_dlp": versions.get("yt_dlp", UNAVAILABLE),
        "ffmpeg": versions.get("ffmpeg", UNAVAILABLE),
    }
