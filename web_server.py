import asyncio
import codecs
import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import tools

tools.load_app_env()

import pipeline.orchestrator
from pipeline.orchestrator import STAGE_ORDER, run_software_factory

ALLOWED_ORIGINS = {"http://127.0.0.1:8000", "http://localhost:8000"}
ALLOWED_HOSTS = {"127.0.0.1:8000", "localhost:8000", "testserver"}
ALLOWED_SAVE_EXTENSIONS = {".py", ".html", ".css", ".js", ".md", ".json", ".csv", ".txt"}
TERMINAL_TIMEOUT_SEC = 60
MAX_COMPLETED_SESSIONS = 20
PREVIEW_CSP = (
    "sandbox allow-scripts; default-src 'none'; "
    "script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "img-src data:; connect-src 'none'"
)

app = FastAPI(title="AIVAR Agentic Software Factory Workbench")

# Restrict CORS to localhost origins only — no wildcard
app.add_middleware(
    CORSMiddleware,
    allow_origins=sorted(ALLOWED_ORIGINS),
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


@app.middleware("http")
async def origin_and_host_guard(request: Request, call_next):
    """Reject cross-origin CSRF attempts (including text/plain) and invalid Host headers on /api/*."""
    if request.url.path.startswith("/api/"):
        host = (request.headers.get("host") or "").strip().lower()
        if host not in ALLOWED_HOSTS:
            return JSONResponse({"detail": "Forbidden: Invalid Host header."}, status_code=403)
        origin = request.headers.get("origin")
        if origin is not None and origin.strip().lower() not in ALLOWED_ORIGINS:
            return JSONResponse({"detail": "Forbidden: Cross-origin request blocked."}, status_code=403)
    return await call_next(request)


STATIC_DIR = Path(__file__).parent / "static"
STATIC_DIR.mkdir(exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
tools.WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)


@app.get("/workspace-preview/{path:path}", response_class=Response)
async def workspace_preview(path: str) -> Response:
    """Serve workspace files in a strict null-origin sandbox before existence checks."""
    rel = path.lstrip("/")
    if not rel or rel.endswith("/"):
        rel = f"{rel}index.html"

    # Validate path and reject .env / .factory BEFORE checking existence (prevents 404 vs 403 leak)
    try:
        file_path = tools._safe_path(rel)
    except ValueError:
        return Response("Access denied", status_code=403, headers={"Content-Security-Policy": PREVIEW_CSP})

    rel_parts = file_path.relative_to(tools.WORKSPACE_DIR).parts
    if any(part.lower() == ".factory" for part in rel_parts):
        return Response("Access denied", status_code=403, headers={"Content-Security-Policy": PREVIEW_CSP})

    if not file_path.exists() or not file_path.is_file():
        return Response("Not found", status_code=404, headers={"Content-Security-Policy": PREVIEW_CSP})

    content = file_path.read_bytes()
    suffix = file_path.suffix.lower()
    content_type_map = {
        ".html": "text/html; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".js": "application/javascript; charset=utf-8",
        ".json": "application/json; charset=utf-8",
        ".txt": "text/plain; charset=utf-8",
    }
    ctype = content_type_map.get(suffix, "application/octet-stream")
    headers = {
        "Content-Security-Policy": PREVIEW_CSP,
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store",
    }
    return Response(content=content, media_type=ctype, headers=headers)

SESSIONS: Dict[str, Dict[str, Any]] = {}
_SESSIONS_LOCK = threading.Lock()


def _prune_completed_sessions(max_completed: int = MAX_COMPLETED_SESSIONS) -> None:
    """Evict completed sessions older than the most recent `max_completed` runs."""
    with _SESSIONS_LOCK:
        completed_ids = [sid for sid, state in SESSIONS.items() if state.get("done", False)]
        excess = len(completed_ids) - max_completed
        if excess > 0:
            for sid in completed_ids[:excess]:
                SESSIONS.pop(sid, None)


class FactoryRunRequest(BaseModel):
    prompt: str
    auto_approve_tests: bool = True
    iterate: bool = False
    pause_after_spec: bool = False  # pause after Stage 2 for user spec review before Stage 3


class ApprovalDecision(BaseModel):
    approved: bool


class WorkspaceRunRequest(BaseModel):
    command: str
    stdin_input: str = ""
    confirm_execution: bool = False  # must be True unless auto_approve is set by API context


class WorkspaceSaveRequest(BaseModel):
    path: str
    content: str


class WorkspaceFixRequest(BaseModel):
    error_output: str
    target_file: str = ""


_FIX_LOCK = threading.Lock()


def _find_blocked_command_pattern(cmd: str) -> Optional[str]:
    """Return the first matching COMMAND_DENYLIST pattern, or None if allowed."""
    for blocked in tools.COMMAND_DENYLIST:
        if re.search(blocked, cmd, flags=re.IGNORECASE):
            return blocked
    return None


def _kill_windows_tree_kernel32(root_pid: int) -> None:
    """Fallback Windows process-tree terminator using kernel32 toolhelp snapshot."""
    import ctypes
    import ctypes.wintypes as wintypes

    th32cs_snapprocess = 0x00000002
    process_terminate = 0x0001

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    kernel32 = ctypes.windll.kernel32
    snap = kernel32.CreateToolhelp32Snapshot(th32cs_snapprocess, 0)
    if snap == wintypes.HANDLE(-1).value:
        return

    children: Dict[int, List[int]] = {}
    try:
        entry = PROCESSENTRY32W(dwSize=ctypes.sizeof(PROCESSENTRY32W))
        if kernel32.Process32FirstW(snap, ctypes.byref(entry)):
            while True:
                children.setdefault(entry.th32ParentProcessID, []).append(entry.th32ProcessID)
                if not kernel32.Process32NextW(snap, ctypes.byref(entry)):
                    break
    finally:
        kernel32.CloseHandle(snap)

    tree: List[int] = []
    stack = [root_pid]
    seen = set()
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        tree.append(pid)
        stack.extend(children.get(pid, []))

    for pid in reversed(tree):
        handle = kernel32.OpenProcess(process_terminate, False, pid)
        if handle:
            try:
                kernel32.TerminateProcess(handle, 1)
            finally:
                kernel32.CloseHandle(handle)


def _kill_process_tree(proc: subprocess.Popen) -> None:
    """Terminate a subprocess and all of its child processes cleanly."""
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            res = subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=3,
                check=False,
            )
            if res.returncode != 0:
                _kill_windows_tree_kernel32(proc.pid)
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except (ProcessLookupError, subprocess.TimeoutExpired, OSError):
        if os.name == "nt":
            _kill_windows_tree_kernel32(proc.pid)
    if proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass


def _list_workspace_files() -> List[str]:
    ws = tools.WORKSPACE_DIR
    ws.mkdir(parents=True, exist_ok=True)
    files: List[str] = []
    for p in sorted(ws.rglob("*")):
        if (
            p.is_file()
            and ".git" not in p.parts
            and "__pycache__" not in p.parts
            and not any(tools._is_env_name(part) for part in p.relative_to(ws).parts)
        ):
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

    # Require explicit confirmation from the UI
    if not req.confirm_execution:
        raise HTTPException(
            status_code=403,
            detail="Execution requires confirm_execution: true in the request body.",
        )

    blocked = _find_blocked_command_pattern(cmd)
    if blocked:
        raise HTTPException(
            status_code=403,
            detail=f"Security Error: Command blocked by denylist policy (matched `{blocked}`).",
        )

    tools.WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)

    # Build a scrubbed environment: strip all credential variables
    safe_env = tools._make_safe_env()

    try:
        proc = subprocess.run(
            cmd,
            shell=True,
            cwd=str(tools.WORKSPACE_DIR),
            input=req.stdin_input,
            timeout=10,
            capture_output=True,
            text=True,
            env=safe_env,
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


@app.post("/api/workspace/save")
def save_workspace_file(req: WorkspaceSaveRequest) -> Dict[str, Any]:
    """Save a workspace file safely with extension allowlist, .factory protection, and checkpointing."""
    raw_path = req.path.strip()
    if not raw_path or raw_path.endswith(("/", "\\")):
        raise HTTPException(status_code=403, detail="Invalid file path.")

    try:
        safe = tools._safe_path(raw_path)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail=str(exc))

    rel_path = safe.relative_to(tools.WORKSPACE_DIR).as_posix()

    try:
        tools.check_write_permission("Senior Developer", rel_path, operation="write")
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))

    if safe.suffix.lower() not in ALLOWED_SAVE_EXTENSIONS:
        raise HTTPException(
            status_code=403,
            detail=f"File extension '{safe.suffix or '(none)'}' is not allowed.",
        )

    if safe.exists() and safe.is_dir():
        raise HTTPException(status_code=403, detail="Cannot overwrite a directory.")

    tools.checkpoint_workspace(f"before save_file({rel_path})")
    safe.parent.mkdir(parents=True, exist_ok=True)
    safe.write_text(req.content, encoding="utf-8", newline="")
    tools.checkpoint_workspace(f"after save_file({rel_path})")

    return {"status": "saved", "path": rel_path}


@app.post("/api/workspace/fix")
async def fix_workspace(req: WorkspaceFixRequest) -> Dict[str, Any]:
    """Run a bounded AI repair pass on failing workspace code when no factory run is active."""
    if not req.error_output.strip():
        raise HTTPException(status_code=400, detail="Error output cannot be empty.")

    with _SESSIONS_LOCK:
        active_session = any(not s.get("done", False) for s in SESSIONS.values())
    if active_session:
        raise HTTPException(
            status_code=409,
            detail="A factory pipeline session is currently active.",
        )

    if not _FIX_LOCK.acquire(blocking=False):
        raise HTTPException(
            status_code=409,
            detail="A workspace quick-fix is already in progress.",
        )

    try:
        result = await asyncio.to_thread(
            pipeline.orchestrator.run_quick_fix,
            error_output=req.error_output,
            target_file=req.target_file,
        )
    finally:
        _FIX_LOCK.release()

    return {
        "status": result.get("status", "failed"),
        "success": bool(result.get("success", False)),
        "summary": result.get("summary", ""),
        "verification": result.get("verification", ""),
        "artifacts_touched": result.get("artifacts_touched", []),
        "diff": get_diff()["diff"],
        "files": _list_workspace_files(),
    }


@app.websocket("/ws/terminal")
async def terminal_websocket(websocket: WebSocket) -> None:
    """Interactive WebSocket terminal scoped to WORKSPACE_DIR with scrubbed env and 60s timeout."""
    origin = websocket.headers.get("origin")
    if origin is not None and origin not in ALLOWED_ORIGINS:
        await websocket.close(code=1008)
        return

    await websocket.accept()
    loop = asyncio.get_running_loop()
    out_queue: asyncio.Queue[Optional[Dict[str, Any]]] = asyncio.Queue()

    state: Dict[str, Any] = {
        "proc": None,
        "started_at": 0.0,
        "last_activity": 0.0,
        "timed_out": False,
    }

    def enqueue(payload: Optional[Dict[str, Any]]) -> None:
        try:
            loop.call_soon_threadsafe(out_queue.put_nowait, payload)
        except RuntimeError:
            pass

    async def sender_loop() -> None:
        try:
            while True:
                item = await out_queue.get()
                if item is None:
                    break
                await websocket.send_json(item)
        except (WebSocketDisconnect, RuntimeError):
            pass

    async def timeout_watcher() -> None:
        try:
            while True:
                await asyncio.sleep(0.5)
                proc = state["proc"]
                if proc is not None and proc.poll() is None and not state["timed_out"]:
                    now = time.monotonic()
                    if (now - state["started_at"] >= TERMINAL_TIMEOUT_SEC) or (
                        now - state["last_activity"] >= TERMINAL_TIMEOUT_SEC
                    ):
                        state["timed_out"] = True
                        await out_queue.put({
                            "type": "output",
                            "data": f"\n[Process timed out after {TERMINAL_TIMEOUT_SEC}s]\n",
                        })
                        await asyncio.to_thread(_kill_process_tree, proc)
        except asyncio.CancelledError:
            pass

    def read_stdout(proc: subprocess.Popen) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        fd = proc.stdout.fileno() if proc.stdout else None
        try:
            if fd is not None:
                while True:
                    chunk = os.read(fd, 4096)
                    if not chunk:
                        break
                    text = decoder.decode(chunk, final=False)
                    if text:
                        state["last_activity"] = time.monotonic()
                        enqueue({"type": "output", "data": text})
                tail = decoder.decode(b"", final=True)
                if tail:
                    enqueue({"type": "output", "data": tail})
        except OSError:
            pass
        finally:
            if proc.stdout:
                try:
                    proc.stdout.close()
                except OSError:
                    pass
            if proc.stdin:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
            code = proc.wait()
            if state["timed_out"]:
                code = -1
            if state["proc"] is proc:
                state["proc"] = None
            enqueue({"type": "exit", "code": code})

    sender_task = asyncio.create_task(sender_loop())
    watcher_task = asyncio.create_task(timeout_watcher())

    try:
        while True:
            try:
                raw = await websocket.receive_text()
            except WebSocketDisconnect:
                break

            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                await out_queue.put({"type": "output", "data": "Error: Invalid JSON frame.\n"})
                continue

            if not isinstance(msg, dict):
                await out_queue.put({"type": "output", "data": "Error: JSON frame must be an object.\n"})
                continue

            msg_type = msg.get("type")
            if msg_type == "start":
                active = state["proc"]
                if active is not None and active.poll() is None:
                    await out_queue.put({
                        "type": "output",
                        "data": "Error: A process is already running on this connection.\n",
                    })
                    continue

                cmd = str(msg.get("command", "")).strip()
                if not cmd:
                    await out_queue.put({"type": "output", "data": "Error: Command cannot be empty.\n"})
                    await out_queue.put({"type": "exit", "code": -1})
                    continue

                blocked = _find_blocked_command_pattern(cmd)
                if blocked:
                    await out_queue.put({
                        "type": "output",
                        "data": f"Security Error: Command blocked by denylist policy (matched `{blocked}`).\n",
                    })
                    await out_queue.put({"type": "exit", "code": -1})
                    continue

                tools.WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)
                safe_env = tools._make_safe_env()
                safe_env["PYTHONUNBUFFERED"] = "1"

                popen_kwargs: Dict[str, Any] = {
                    "shell": True,
                    "cwd": str(tools.WORKSPACE_DIR),
                    "stdin": subprocess.PIPE,
                    "stdout": subprocess.PIPE,
                    "stderr": subprocess.STDOUT,
                    "bufsize": 0,
                    "env": safe_env,
                }
                if os.name == "nt":
                    popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
                else:
                    popen_kwargs["start_new_session"] = True

                try:
                    proc = subprocess.Popen(cmd, **popen_kwargs)
                except Exception as exc:
                    await out_queue.put({"type": "output", "data": f"Error starting command: {exc}\n"})
                    await out_queue.put({"type": "exit", "code": -1})
                    continue

                now = time.monotonic()
                state["proc"] = proc
                state["started_at"] = now
                state["last_activity"] = now
                state["timed_out"] = False
                threading.Thread(target=read_stdout, args=(proc,), daemon=True).start()

            elif msg_type == "stdin":
                proc = state["proc"]
                data = str(msg.get("data", ""))
                if proc is not None and proc.poll() is None and proc.stdin is not None:
                    try:
                        proc.stdin.write(data.encode("utf-8"))
                        proc.stdin.flush()
                        state["last_activity"] = time.monotonic()
                    except (BrokenPipeError, OSError, ValueError):
                        pass

            elif msg_type == "stop":
                proc = state["proc"]
                if proc is not None and proc.poll() is None:
                    await asyncio.to_thread(_kill_process_tree, proc)

    finally:
        watcher_task.cancel()
        proc = state["proc"]
        if proc is not None and proc.poll() is None:
            _kill_process_tree(proc)
        enqueue(None)
        sender_task.cancel()
        await asyncio.gather(watcher_task, sender_task, return_exceptions=True)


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
    spec_approval_event = threading.Event()
    session_state: Dict[str, Any] = {
        "queue": queue,
        "loop": loop,
        "approval_event": approval_event,
        "spec_approval_event": spec_approval_event,
        "approved": False,
        "spec_approved": None,  # None = pending, True = approved, False = cancelled
        "done": False,
    }
    with _SESSIONS_LOCK:
        SESSIONS[session_id] = session_state
    _prune_completed_sessions()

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

    def spec_approval_fn() -> bool:
        """Block until the user approves or cancels the spec via the UI."""
        spec_approval_event.clear()
        session_state["spec_approved"] = None
        # The pipeline emits spec_approval_required right before calling this fn,
        # but we emit here too so the UI is guaranteed to see it.
        push_event({
            "type": "spec_approval_required",
            "session_id": session_id,
            "message": "Specs are ready for review. Approve to continue to Stage 3 or cancel.",
        })
        spec_approval_event.wait(timeout=3600)  # 1h to review
        return bool(session_state["spec_approved"])

    def worker() -> None:
        try:
            run_software_factory(
                user_request=req.prompt.strip(),
                on_event=push_event,
                confirm_fn=confirm_fn,
                auto_approve_tests=req.auto_approve_tests,
                iterate=req.iterate,
                pause_after_spec=req.pause_after_spec,
                spec_approval_fn=spec_approval_fn if (req.pause_after_spec and not req.iterate) else None,
            )
        except Exception as exc:
            push_event({"type": "pipeline_error", "failed_stage": "Runtime", "error": str(exc)})
        finally:
            session_state["done"] = True
            _prune_completed_sessions()
            push_event({"type": "stream_close"})

    threading.Thread(target=worker, daemon=True).start()
    return {"session_id": session_id}


@app.post("/api/factory/approve/{session_id}")
def approve_command(session_id: str, decision: ApprovalDecision) -> Dict[str, Any]:
    session = SESSIONS.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    # Check which event is pending: spec approval takes precedence
    # (spec_approved is None when waiting, non-None when already resolved)
    if session.get("spec_approved") is None and "spec_approval_event" in session:
        session["spec_approved"] = decision.approved
        session["spec_approval_event"].set()
        return {"ok": True, "approved": decision.approved, "gate": "spec"}

    # Fall back to command approval
    session["approved"] = decision.approved
    session["approval_event"].set()
    return {"ok": True, "approved": decision.approved, "gate": "command"}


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
