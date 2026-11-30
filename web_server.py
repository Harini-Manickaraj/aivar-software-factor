import asyncio
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from pipeline.orchestrator import STAGE_ORDER, run_software_factory
import tools

load_dotenv()

app = FastAPI(title="AIVAR Agentic Software Factory Workbench")
STATIC_DIR = Path(__file__).parent / "static"
STATIC_DIR.mkdir(exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
tools.WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)
app.mount(
    "/workspace-preview",
    StaticFiles(directory=str(tools.WORKSPACE_DIR), html=True),
    name="workspace-preview",
)

SESSIONS: Dict[str, Dict[str, Any]] = {}


class FactoryRunRequest(BaseModel):
    prompt: str
    auto_approve_tests: bool = True
    iterate: bool = False


class ApprovalDecision(BaseModel):
    approved: bool


class WorkspaceRunRequest(BaseModel):
    command: str
    stdin_input: str = ""


def _list_workspace_files() -> List[str]:
    ws = tools.WORKSPACE_DIR
    ws.mkdir(parents=True, exist_ok=True)
    files: List[str] = []
    for p in sorted(ws.rglob("*")):
        if p.is_file() and ".git" not in p.parts and "__pycache__" not in p.parts:
            files.append(p.relative_to(ws).as_posix())
    return files


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    html_file = STATIC_DIR / "index.html"
    if not html_file.exists():
        return HTMLResponse("<h1>Static UI missing</h1>", status_code=500)
    return HTMLResponse(html_file.read_text(encoding="utf-8"))


@app.get("/api/health")
def health() -> Dict[str, Any]:
    return {
        "status": "ok",
        "api_key_configured": bool(os.getenv("GEMINI_API_KEY", "").strip()),
        "stages": [{"key": k, "title": t} for k, t in STAGE_ORDER],
    }


@app.get("/api/workspace")
def get_workspace() -> Dict[str, Any]:
    return {"files": _list_workspace_files()}


@app.get("/api/file")
def get_file(path: str) -> Dict[str, Any]:
    try:
        safe = tools._safe_path(path)
        if not safe.exists() or not safe.is_file():
            raise HTTPException(status_code=404, detail="File not found")
        return {"path": path, "content": safe.read_text(encoding="utf-8", errors="replace")}
    except ValueError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.get("/api/diff")
def get_diff() -> Dict[str, Any]:
    try:
        res = tools._git("diff", "HEAD~1", "HEAD")
        diff_text = res.stdout.strip() if res.returncode == 0 else ""
        return {"diff": diff_text or "No checkpoint diff available yet."}
    except Exception as exc:
        return {"diff": f"Diff unavailable: {exc}"}


@app.post("/api/undo")
def undo_checkpoint() -> Dict[str, Any]:
    msg = tools.undo_last_checkpoint()
    return {"message": msg, "files": _list_workspace_files()}


@app.post("/api/reset")
def reset_workspace() -> Dict[str, Any]:
    ws = tools.WORKSPACE_DIR
    if ws.exists():
        for item in ws.iterdir():
            if item.is_dir():
                shutil.rmtree(item, ignore_errors=True)
            else:
                item.unlink(missing_ok=True)
    ws.mkdir(parents=True, exist_ok=True)
    return {"message": "Workspace reset cleanly.", "files": []}


@app.post("/api/workspace/run")
def run_workspace_command(req: WorkspaceRunRequest) -> Dict[str, Any]:
    cmd = req.command.strip()
    if not cmd:
        raise HTTPException(status_code=400, detail="Command cannot be empty.")

    for blocked in tools.COMMAND_DENYLIST:
        if re.search(blocked, cmd, flags=re.IGNORECASE):
            raise HTTPException(
                status_code=403,
                detail=f"Security Error: Command blocked by denylist policy (matched `{blocked}`).",
            )

    tools.WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.run(
            cmd,
            shell=True,
            cwd=str(tools.WORKSPACE_DIR),
            input=req.stdin_input,
            timeout=10,
            capture_output=True,
            text=True,
        )
        return {
            "exit_code": proc.returncode,
            "stdout": proc.stdout,
            "stderr": proc.stderr,
        }
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        timeout_msg = "Error: Command timed out after 10 seconds."
        combined_err = f"{timeout_msg}\n{err}".strip() if err else timeout_msg
        return {
            "exit_code": -1,
            "stdout": out,
            "stderr": combined_err,
        }


@app.post("/api/factory/start")
async def start_factory(req: FactoryRunRequest) -> Dict[str, Any]:
    if not req.prompt.strip():
        raise HTTPException(status_code=400, detail="Project prompt cannot be empty.")
    if not os.getenv("GEMINI_API_KEY", "").strip():
        raise HTTPException(status_code=400, detail="GEMINI_API_KEY is missing in .env")

    if not req.iterate:
        reset_workspace()
    session_id = str(uuid.uuid4())
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()
    approval_event = threading.Event()
    session_state: Dict[str, Any] = {
        "queue": queue,
        "loop": loop,
        "approval_event": approval_event,
        "approved": False,
        "done": False,
    }
    SESSIONS[session_id] = session_state

    def push_event(payload: Dict[str, Any]) -> None:
        loop.call_soon_threadsafe(queue.put_nowait, payload)

    def confirm_fn(command: str) -> bool:
        if req.auto_approve_tests:
            push_event({"type": "auto_approved", "command": command})
            return True
        approval_event.clear()
        session_state["approved"] = False
        push_event({"type": "approval_required", "command": command})
        approval_event.wait(timeout=300)
        return bool(session_state["approved"])

    def worker() -> None:
        try:
            run_software_factory(
                user_request=req.prompt.strip(),
                on_event=push_event,
                confirm_fn=confirm_fn,
                auto_approve_tests=req.auto_approve_tests,
                iterate=req.iterate,
            )
        except Exception as exc:
            push_event({"type": "pipeline_error", "failed_stage": "Runtime", "error": str(exc)})
        finally:
            session_state["done"] = True
            push_event({"type": "stream_close"})

    threading.Thread(target=worker, daemon=True).start()
    return {"session_id": session_id}


@app.post("/api/factory/approve/{session_id}")
def approve_command(session_id: str, decision: ApprovalDecision) -> Dict[str, Any]:
    session = SESSIONS.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    session["approved"] = decision.approved
    session["approval_event"].set()
    return {"ok": True, "approved": decision.approved}


@app.get("/api/factory/stream/{session_id}")
async def stream_factory(session_id: str) -> StreamingResponse:
    session = SESSIONS.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    queue: asyncio.Queue = session["queue"]

    async def event_generator():
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), timeout=1.0)
                yield f"data: {json.dumps(item)}\n\n"
                if item.get("type") == "stream_close":
                    break
            except asyncio.TimeoutError:
                yield ": ping\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        },
    )
