# Technical Project Report: Juno AI — Agentic SDLC Workbench

**Project:** Project 2 — Juno AI — Agentic SDLC Workbench (Multi-Agent SDLC Ecosystem)  
**Repository:** [Harini-Manickaraj/juno-ai](https://github.com/Harini-Manickaraj/juno-ai)  
**Author:** Harini Manickaraj  
**Date:** December 2026  

---

## 1. Executive Summary & Evolution from Project 1

In **Project 1 (`aivar-coding-agent`)**, a single autonomous ReAct agent executed iterative file edits and shell commands to solve isolated coding prompts. Scaling a single agent across full software engineering workflows exposes three bottlenecks:

1. **Context Dilution:** Mixing requirements analysis, system design, implementation, debugging, and documentation inside one prompt degrades output structure.
2. **Over-Privileged Execution:** Granting shell execution during planning phases creates unnecessary safety risks.
3. **Unbounded Debugging Loops:** Letting an LLM decide when testing is "finished" often wastes tokens or hits step limits even after all unit tests pass.

**Project 2 (`juno-ai` — Juno AI — Agentic SDLC Workbench)** extends the single-agent loop into a **5-stage role-specialized multi-agent SDLC workbench**. Five distinct agents collaborate across the Software Development Lifecycle (SDLC) through structured file artifacts inside `workspace/`, supervised by a deterministic orchestrator and a FastAPI + VS Code-style dark web workbench.

---

## 2. System Architecture

### 2.1 End-to-End 5-Stage SDLC Pipeline

```mermaid
flowchart LR
    Prompt([User Feature Prompt]) --> S1
    subgraph Pipeline["5-Stage Orchestrated SDLC Pipeline (pipeline/orchestrator.py)"]
        direction LR
        S1["1. Product Analyst"] -->|".factory/01_requirements.md"| S2["2. System Architect"]
        S2 -->|".factory/02_architecture.md + 03_tasks.md"| S3["3. Senior Developer"]
        S3 -->|"module.py + test_*.py"| S4{"4. QA & Debugger"}
        S4 -->|"Exit Code: 0"| S5["5. Technical Writer"]
    end
    S5 --> Output(["README.md + Verified Codebase"])
```

### 2.2 Stage 4 Deterministic Fast-Path & Self-Healing Loop

```mermaid
flowchart TD
    Start([Stage 4 Entry]) --> Checkpoint["git checkpoint + AST-hash snapshot"]
    Checkpoint --> PreTest["Run python -m unittest discover -v"]
    PreTest --> Check1{"Line 1 == Exit Code: 0?"}
    Check1 -->|Yes| Pass([Immediate Stage 4 Pass])
    Check1 -->|No| Snapshot["Capture Traceback + Inline .py Files"]
    Snapshot --> QAAgent["Invoke QA & Debugger (max_steps=10)"]
    QAAgent --> Edit["Patch non-test source or write .factory/04_qa_report.md"]
    Edit --> AutoTest["Auto-Run unittest Immediately"]
    AutoTest --> Check2{"Line 1 == Exit Code: 0?"}
    Check2 -->|Yes| AntiCheat["Verify AST Hashes"]
    AntiCheat --> EarlyExit([Early Exit: Stage 4 Pass])
    Check2 -->|No| RepairPass["Bounded Developer Repair Pass (max_steps=6)"]
```

### 2.3 Component Responsibilities

| Module | Responsibility |
| :--- | :--- |
| `pipeline/orchestrator.py` | Coordinates sequential SDLC execution, artifact handoffs, deterministic pre-flight testing, `stage_start_commit` AST-hash anti-cheat rollbacks, cooperative `cancel_event` checks, and `run_quick_fix()`. |
| `agents/base_agent.py` | Implements the ReAct tool-calling loop, Gemini model failover (2 attempts per model with linear sleep), pair-safe `_trim_history(max_messages=24)`, line-1 `_unittest_passed()`, and post-edit `unittest` early-exit triggers. |
| `agents/roles.py` | Configures the 5 SDLC roles with least-privilege tool allowlists and per-stage step caps (`Analyst: 6`, `Architect: 8`, `Developer: 12`, `QA & Debugger: 10`, `Technical Writer: 10`). |
| `tools.py` | Provides path-resolve-first sandboxed filesystem operations (`_safe_path`, `check_write_permission` with Windows `.casefold()` and trailing dot/space normalization), 15-variable allowlisted `_make_safe_env()`, `workspace/.git` checkpointing/atomic rollback, and cooperatively cancellable `run_command()`. |
| `web_server.py` | FastAPI backend with `TrustedHostMiddleware`, `Origin` + `SESSION_TOKEN` CSRF guards, global `_is_factory_busy()` run-lock, HITL `pending_gate` routing + timeout events, bounded `event_history` SSE replay (`?last_index=`), `WS /ws/terminal`, and sandboxed `/workspace-preview/`. |
| `static/index.html`, `static/app.css`, `static/app.js` | Modular VS Code-style 3-pane dark IDE frontend using `apiFetch` (`X-AIVAR-Token`), `?token=` SSE/WebSocket auth, line-numbered editor, tabbed bottom terminal/activity/diff panel, and prompt drawer. |
| `tests/test_factory.py` | Isolated temporary-workspace unit & integration test suite verifying orchestration, ACLs, HITL routing, AST-hash anti-cheat, CSRF/Origin/Host/token guards, cooperative stop, history trimming, and env allowlisting. |

---

## 3. Key Architectural & Design Decisions

1. **Artifact-Driven Handoffs Over Shared Chat History:** Each stage writes structured deliverables to `workspace/` (`.factory/01_requirements.md`, `.factory/02_architecture.md`, `.factory/03_tasks.md`, `module.py` + `test_*.py`, `README.md`) instead of passing bloated raw conversation logs downstream.
2. **Defense-in-Depth Test Integrity:** `Senior Developer` authors `test_*.py` in Stage 3; `QA & Debugger` is blocked at `check_write_permission()` from creating, modifying, or deleting `test_*.py` (directing QA to fix non-test source files or log `.factory/04_qa_report.md` for the Developer repair pass), while `orchestrator.py` also enforces `stage_start_commit` AST-hash anti-cheat rollback.
3. **Deterministic Verification & Immediate Exit in QA:** The orchestrator runs `unittest` deterministically before invoking the QA LLM, verifies `Exit Code: 0` strictly on line 1 (`_unittest_passed`), and exits Stage 4 the instant `unittest` passes after an edit.
4. **Model Failover & Real-Time Observability:** `SpecializedAgent._call_gemini()` configures `google.genai` with a 30,000ms HTTP timeout (`HttpRetryOptions(attempts=1)`) and iterates `MODEL_CHAIN` with `max_attempts = 2` and linear sleep backoff (`min(2.0, 1.0 * (attempt + 1))`) on `429`/`500`/`502`/`503`/`504`, while the FastAPI workbench streams indexed SSE telemetry with a 500-event replay buffer.
5. **Pair-Safe History Trimming:** `SpecializedAgent._trim_history(contents, max_messages=24)` preserves the initial prompt/context and trims older turns strictly on complete `(model function_call, user function_response)` boundaries so long runs never submit orphaned `function_response` turns to Gemini.

---

## 4. Engineering Challenges & Solutions

| Challenge Encountered | Root Cause | Solution Implemented |
| :--- | :--- | :--- |
| **Stage 4 QA `anti_cheat_violation` trap** | QA previously had write permission on `test_*.py`, so fixing a mismatched assertion directly triggered AST-hash anti-cheat rollback. | Blocked `QA & Debugger` from writing/creating/deleting `test_*.py` in `check_write_permission()` (returning guidance to fix source or write `.factory/04_qa_report.md`) while keeping AST-hash rollback as defense-in-depth. |
| **HITL command approval misrouting** | `spec_approved` started as `None`, causing `approve_command()` to route command approvals to `spec_approved`. | Tracked explicit `pending_gate` (`"spec"` vs `"command"`) with dedicated `threading.Event`s and explicit `approval_timeout` SSE events. |
| **Truncated history HTTP 400 errors** | Slicing `contents[-23:]` and popping until `user` text broke `(function_call, function_response)` pairs. | Grouped turns into atomic `(model_fc, user_fr)` pairs in `_trim_history()` before slicing from the tail. |
| **Stdlib `stdout` exit-code spoofing** | Substring matching `"exit code: 0" in output.lower()` could be spoofed by printed test output. | Restricted `_unittest_passed()` to validate `output.splitlines()[0].strip() == "Exit Code: 0"`. |
| **Unit tests wiping real `workspace/`** | Test `setUp`/`tearDown` previously called `reset_workspace()` on the live `workspace/` folder. | Isolated every test in `tempfile.mkdtemp()` by patching `tools.WORKSPACE_DIR` and cleaning up in `tearDown()`. |

---

## 5. Verification & Benchmark Results

* **Automated Test Suite (`tests/test_factory.py`):** Verified via `python -m unittest discover -s tests -v` in isolated temporary workspaces (and via cross-platform GitHub Actions CI across `ubuntu-latest` / `windows-latest` on Python 3.11 and 3.12), covering 5-stage orchestration, least-privilege & Windows case-folded/traversal ACLs, HITL gate routing & timeout events, AST-hash anti-cheat multi-file rollback, CSRF/Origin/Host/token rejection, widened 409 run-locks, cooperative stop cancellation, pair-safe `_trim_history()`, line-1 `_unittest_passed()`, and strict `_make_safe_env()` allowlisting.
* **Sample End-to-End Artifact Set (`examples/password_checker/`):** Demonstrates a full 5-stage run producing `.factory/01_requirements.md`, `.factory/02_architecture.md`, `password_checker.py`, `test_password_checker.py`, and `README.md`.

---

## 6. Evaluation Reflections & Hardening Evolution

* **Separation of Duties vs. Defense-in-Depth:** Relying solely on post-hoc AST-hash rollback caused wasted turns when QA tried to patch test expectations directly. Blocking `test_*.py` writes upfront in `check_write_permission()` prevents the trap while keeping `stage_start_commit` AST-hash verification intact against any indirect bypass.
* **Local Single-User Guardrails vs. OS Sandboxing:** Moving from a credential blocklist to a 15-variable `_SAFE_ENV_ALLOWLIST` + `sys.executable` PATH pinning eliminates accidental secret leakage, and `SESSION_TOKEN` + `TrustedHostMiddleware` + `Origin` checks mitigate localhost CSRF; however, `shell=True` subprocesses still share the host OS user boundary.
* **Preview CSP Trade-Off:** `connect-src 'none'` on `/workspace-preview/` protects the workbench from exfiltration by generated HTML/JS, at the cost of blocking generated web apps that expect live `fetch()` calls.
* **Browser State & Concurrency:** Widening `_is_factory_busy()` to guard `/api/reset`, `/api/undo`, `/api/workspace/save`, `/api/workspace/fix`, `/api/factory/start`, and `WS /ws/terminal` eliminated mid-run race conditions, while `event_history` replay (`?last_index=`) makes browser refreshes non-destructive.

---

## 7. Design Alternatives Rejected & Current Limitations

### 7.1 Architectural Alternatives Rejected

| Decision Area | Chosen Approach | Alternative Rejected | Why Rejected |
| :--- | :--- | :--- | :--- |
| **Inter-Agent State** | Structured `.factory/*.md` & `.py` files on disk | Passing full multi-turn chat history across stages | Shared chat logs inflate token cost quadratically and distract downstream agents with early reasoning noise. |
| **Test Execution** | Deterministic `unittest` pre-flight + post-edit auto-run | Letting the QA LLM decide when to run tests and stop | LLMs frequently waste turns re-reading files or exceed `max_steps` after tests already pass. |
| **Tool Permissions** | Per-role allowlists (`agents/roles.py`) + path-resolve-first ACLs (`tools.py`) | Giving all 5 agents identical full-access tools | Allowing planning/doc agents to execute shell commands or QA to rewrite tests violates least privilege and weakens verification. |
| **Framework Choice** | Custom Python ReAct loop (`agents/base_agent.py`) + FastAPI | Heavy multi-agent frameworks (LangGraph / CrewAI) | Writing the loop directly preserves transparent control over step budgets, Gemini failover, HITL gates, cooperative cancellation, and SSE replay. |

### 7.2 Current Limitations & Future Work

* **Single-Language Execution Focus:** Stage 4's deterministic test runner currently targets Python (`unittest`); supporting Node.js/Go/Rust requires pluggable language test adapters.
* **Process-Level vs. Container Isolation:** `_safe_path()`, `_make_safe_env()`, and `COMMAND_DENYLIST` are local single-user guardrails; multi-tenant or untrusted deployments should execute commands inside ephemeral Docker containers (`--network none --read-only`).
* **Sequential Pipeline Topology:** Stages 1–5 execute sequentially; large multi-module apps could parallelize Stage 3 file generation across independent modules.
