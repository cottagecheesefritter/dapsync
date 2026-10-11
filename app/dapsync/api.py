"""HTTP API and the static web UI (SPEC §9). No login: the port is bound to 127.0.0.1 only."""
import asyncio
import json
import os

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import config
from .engine import Busy, Engine
from .youtube import AuthError

engine = Engine()
app = FastAPI(title="DapSync", docs_url=None, redoc_url=None, openapi_url=None)


@app.on_event("startup")
def _startup():
    engine.start()


@app.middleware("http")
async def _no_stale_ui(request, call_next):
    """The UI has no build step or versioned file names: always revalidate it."""
    response = await call_next(request)
    if not request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.exception_handler(Busy)
def _busy(_request, exc):
    return JSONResponse({"error": str(exc)}, status_code=409)


@app.exception_handler(AuthError)
def _auth(_request, exc):
    return JSONResponse({"error": str(exc)}, status_code=400)


@app.get("/api/state")
def state():
    return engine.snapshot()


@app.get("/api/events")
async def events(request: Request):
    """Server-Sent Events: a `state` snapshot on every change, and `log` lines."""
    async def stream():
        seen_version, seen_log, idle = -1, engine.log_seq - 50, 0
        while not await request.is_disconnected():
            if engine.version != seen_version:
                snap = engine.snapshot()
                seen_version = snap["version"]
                yield f"event: state\ndata: {json.dumps(snap)}\n\n"
                for line in engine.logs_since(seen_log):
                    seen_log = line["seq"]
                    yield f"event: log\ndata: {json.dumps(line)}\n\n"
                idle = 0
            else:
                idle += 1
                if idle >= 60:
                    idle = 0
                    yield ": keepalive\n\n"
            await asyncio.sleep(0.25)
    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---- YouTube ----

@app.post("/api/auth/login")
def login():
    return engine.yt.start_login()


@app.post("/api/auth/cancel")
def login_cancel():
    engine.yt.cancel_login()
    return {"ok": True}


@app.post("/api/auth/logout")
def logout():
    engine.yt.logout()
    return {"ok": True}


# ---- device ----

@app.post("/api/device/register")
def register(body: dict = Body(default={})):
    engine.register(body.get("label") or "TempoTec V1")
    return {"ok": True}


@app.post("/api/device/mount")
def mount():
    engine.mount()
    return {"ok": True}


@app.post("/api/device/eject")
def eject():
    return engine.eject()


# ---- check and sync ----

@app.post("/api/check")
def check(body: dict = Body(default={})):
    return {"started": engine.start_check(force=bool(body.get("force")))}


@app.post("/api/sync/prepare")
def prepare():
    engine.start_prepare()
    return {"ok": True}


@app.get("/api/sync/plan")
def get_plan():
    return engine.get_plan()


@app.post("/api/sync/start")
def start(body: dict = Body(...)):
    choices = {k: {str(a): bool(b) for a, b in (body.get(k) or {}).items()} for k in ("new", "delete", "remove")}
    engine.start_sync(choices)
    return {"ok": True}


@app.post("/api/sync/cancel")
def cancel():
    engine.cancel()
    return {"ok": True}


@app.post("/api/sync/close")
def close():
    engine.abandon()
    return {"ok": True}


@app.post("/api/loose/start")
def loose_start():
    engine.start_loose()
    return {"ok": True}


@app.get("/api/loose")
def loose_results():
    return engine.get_loose()


@app.post("/api/loose/apply")
def loose_apply(body: dict = Body(...)):
    return engine.apply_loose([str(v) for v in body.get("accept") or []])


@app.post("/api/loose/close")
def loose_close():
    engine.close_loose()
    return {"ok": True}


@app.get("/api/runs/last")
def last_run():
    return engine.last_run or {}


# ---- settings ----

@app.get("/api/playlists")
def playlists():
    return engine.playlists()


@app.put("/api/playlists/{pid}")
def set_playlist(pid: str, body: dict = Body(...)):
    engine.set_switch(pid, bool(body.get("sync")))
    return {"ok": True}


@app.get("/api/playlists/{pid}/cover")
def cover(pid: str):
    path = config.COVER_CACHE / f"{pid}.jpg"
    if "/" in pid or not path.exists():
        raise HTTPException(404)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "no-cache"})


@app.post("/api/cookies")
async def upload_cookies(request: Request):
    data = await request.body()
    if len(data) > 2_000_000 or b"\t" not in data:
        raise HTTPException(400, "That doesn't look like a Netscape cookies.txt file")
    fd = os.open(config.COOKIES, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    engine.bump()
    return {"ok": True}


@app.delete("/api/cookies")
def delete_cookies():
    config.COOKIES.unlink(missing_ok=True)
    engine.bump()
    return {"ok": True}


app.mount("/", StaticFiles(directory=config.WEB, html=True), name="web")
