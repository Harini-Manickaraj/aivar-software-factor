# Technical Project Report: AIVAR Agentic Software Factory

**Project:** Project 2 — Agentic Software Factory (Multi-Agent SDLC Ecosystem)  
**Repository:** [Harini-Manickaraj/aivar-software-factor](https://github.com/Harini-Manickaraj/aivar-software-factor)  
**Author:** Harini Manickaraj  
**Date:** November 2026  

---

## 1. Executive Summary & Evolution from Project 1

In **Project 1 (`aivar-coding-agent`)**, a single autonomous ReAct agent executed iterative file edits and shell commands to solve isolated coding prompts. Scaling a single agent across full software engineering workflows exposes three bottlenecks:

1. **Context Dilution:** Mixing requirements analysis, system design, implementation, debugging, and documentation inside one prompt degrades output structure.
2. **Over-Privileged Execution:** Granting shell execution during planning phases creates unnecessary safety risks.
3. **Unbounded Debugging Loops:** Letting an LLM decide when testing is "finished" often wastes tokens or hits step limits even after all unit tests pass.

**Project 2 (`aivar-software-factor`)** extends the single-agent loop into a **5-stage role-specialized Agentic Software Factory**. Five distinct agents collaborate across the Software Development Lifecycle (SDLC) through structured file artifacts inside a sandboxed workspace, supervised by a deterministic orchestrator and a real-time FastAPI web workbench.

---

## 2. System Architecture

### 2.1 End-to-End 5-Stage SDLC Pipeline

```mermaid
flowchart LR
    Prompt([User Feature Prompt]) --> S1
    subgraph Pipeline["5-Stage Orchestrated SDLC Pipeline (pipeline/orchestrator.py)"]
        direction LR
        S1["1. Product Analyst"] -->|".factory/01_requirements.md"| S2["2. System Architect"]
        S2 -->|".factory/02_architecture.md"| S3["3. Senior Developer"]
        S3 -->|"module.py + test_*.py"| S4{"4. QA & Debugger"}
        S4 -->|"Exit Code: 0"| S5["5. Technical Writer"]
    end
    S5 --> Output(["README.md + Verified Codebase"])
```

### 2.2 Stage 4 Deterministic Fast-Path & Self-Healing Loop

```mermaid
flowchart TD
    Start([Stage 4 Entry]) --> PreTest["Run python -m unittest discover -v"]
    PreTest --> Check1{"Exit Code == 0?"}
    Check1 -->|Yes| Pass([Immediate Stage 4 Pass])
    Check1 -->|No| Snapshot["Capture Traceback + Inline .py Files"]
    Snapshot --> QAAgent["Invoke QA & Debugger ReAct Loop"]
    QAAgent --> Edit["write_file / edit_file on .py"]
    Edit --> AutoTest["Auto-Run unittest Immediately"]
    AutoTest --> Check2{"Exit Code == 0?"}
    Check2 -->|Yes| EarlyExit([Early Exit: Stage 4 Pass])
    Check2 -->|No| QAAgent
```

### 2.3 Component Responsibilities

| Module | Responsibility |
| :--- | :--- |
| `pipeline/orchestrator.py` | Coordinates sequential SDLC execution, artifact handoffs, deterministic pre-flight testing, and stage telemetry. |
| `agents/base_agent.py` | Implements the ReAct tool-calling loop, role definitions, Gemini model failover with exponential backoff, and post-edit `unittest` early-exit triggers. |
| `tools.py` | Provides sandboxed filesystem operations (`read_file`, `write_file`, `edit_file`, `list_files`, `grep_search`) and HITL-gated command execution (`run_command`). |
| `web_server.py` | FastAPI backend exposing REST endpoints, real-time SSE execution streams, workspace file inspection, diff viewing, and checkpoint rollback. |
| `tests/test_factory.py` | Automated unit and integration suite verifying 5-stage orchestration, least-privilege role permissions, sandbox traversal blocks, and FastAPI endpoints. |

---

## 3. Key Architectural & Design Decisions

1. **Artifact-Driven Handoffs Over Shared Chat History:** Each stage writes a crisp deliverable to `workspace/` (`.factory/01_requirements.md`, `.factory/02_architecture.md`, `module.py` + `test_*.py`, `README.md`) instead of passing bloated raw conversation logs downstream.
2. **Least-Privilege Tool Scoping & Sandboxing:** Only `QA & Debugger` has access to `run_command` (gated by HITL `confirm_fn`), while `_safe_path()` in `tools.py` blocks directory traversal (`../.env`) and `.git/` metadata access.
3. **Deterministic Verification & Immediate Exit in QA:** The orchestrator runs `unittest` deterministically before invoking the QA LLM, injects inline `.py` source snapshots on failure, and exits Stage 4 the instant `unittest` returns `Exit Code: 0` after any Python edit.
4. **Model Failover & Real-Time Observability:** Automatic Gemini model failover with 3-attempt exponential backoff handles transient `503`/`504` spikes, while the FastAPI workbench streams live SSE step, token, and latency metrics.

---

## 4. Engineering Challenges & Solutions

| Challenge Encountered | Root Cause | Solution Implemented |
| :--- | :--- | :--- |
| **Stage 4 `max_steps_exceeded` after fixing bugs** | QA wasted turns reading files and continued tool calls instead of stopping after `unittest` passed. | Injected inline `.py` snapshots on failure and added automatic `unittest` verification + immediate early-exit in `base_agent.py`. |
| **Test runner mismatch (`pytest` vs `unittest`)** | Generated tests occasionally imported `pytest` (not installed in sandbox). | Enforced standard-library `unittest` across `Senior Developer` and `QA & Debugger` role prompts. |
| **Transient Gemini `503` / `504` timeouts** | High-latency QA prompts hit deadline timeouts or capacity spikes. | Trimmed redundant prompt context and added model failover with 3-attempt exponential backoff. |
| **HITL callback JSON serialization error** | Passing a Python `confirm_fn` callable inside tool schemas broke JSON schema serialization. | Separated runtime `confirm_fn` resolution in `base_agent.py` from JSON-serializable schemas in `tools.py`. |

---

## 5. Verification & Benchmark Results

* **Automated Test Suite (`tests/test_factory.py`):** All 4 unit and integration tests pass (`python -m unittest discover -s tests -v`), verifying 5-stage orchestration, least-privilege role scoping, sandbox path traversal blocks, and FastAPI endpoints.
* **Live End-to-End Factory Run (`password_checker.py`):** Completed all 5 SDLC stages (`Factory Succeeded`) in **25 steps** and **73.37 seconds** (`69,436` total tokens), with Stage 4 self-healing failing test assertions and verifying the full `unittest` suite in 5 steps (`8.78s`).

---

## 7. Design Alternatives Rejected & Current Limitations

### 7.1 Architectural Alternatives Rejected

| Decision Area | Chosen Approach | Alternative Rejected | Why Rejected |
| :--- | :--- | :--- | :--- |
| **Inter-Agent State** | Structured `.factory/*.md` & `.py` files on disk | Passing full multi-turn chat history across stages | Shared chat logs inflate token cost quadratically and distract downstream agents with early reasoning noise. |
| **Test Execution** | Deterministic `unittest` pre-flight + post-edit auto-run | Letting the QA LLM decide when to run tests and stop | LLMs frequently waste turns re-reading files or exceed `max_steps` after tests already pass. |
| **Tool Permissions** | Per-role allowlists (`agents/roles.py`) enforced at schema & dispatch | Giving all 5 agents identical full-access tools | Allowing planning/doc agents to execute shell commands violates least privilege and increases blast radius. |
| **Framework Choice** | Custom Python ReAct loop (`agents/base_agent.py`) + FastAPI | Heavy multi-agent frameworks (LangGraph / CrewAI) | Writing the loop directly preserves transparent control over step budgets, Gemini failover, HITL gates, and SSE events. |

### 7.2 Current Limitations & Future Work
* **Single-Language Execution Focus:** Stage 4's deterministic test runner currently targets Python (`unittest`); supporting Node.js/Go/Rust requires pluggable language test adapters.
* **Process-Level vs. Container Isolation:** `_safe_path()` and `COMMAND_DENYLIST` isolate filesystem paths and dangerous shell patterns at the Python process level; multi-tenant deployments should wrap `run_command` inside ephemeral Docker containers.
* **Sequential Pipeline Topology:** Stages 1–5 execute sequentially; large multi-module apps could parallelize Stage 3 file generation across independent modules.
