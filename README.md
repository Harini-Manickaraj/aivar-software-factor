# AIVAR Agentic Software Factory (Project 2)

An autonomous multi-agent Software Development Lifecycle (SDLC) factory that turns a natural-language feature prompt into a tested, documented Python codebase across five specialized agent stages.

---

## Evolution: Project 1 → Project 2

* **Project 1 (`aivar-coding-agent`):** Built a single autonomous ReAct execution loop (`plan -> tool call -> observe -> decide -> stop`) capable of reading/editing files and running shell commands inside a sandboxed directory.
* **Project 2 (`aivar-software-factor`):** Extracts Project 1's core ReAct loop into `agents/base_agent.py` and scales it into a **5-stage collaborative SDLC ecosystem** (`pipeline/orchestrator.py`), adding role-based least-privilege tool scoping (`agents/roles.py`), structured `.factory/` artifact handoffs, deterministic pre-flight `unittest` verification, a self-healing QA retry loop, and a real-time FastAPI web workbench (`web_server.py`).

---

## System Architecture

```mermaid
flowchart LR
    Prompt([User Feature Prompt]) --> S1
    subgraph Pipeline["5-Stage SDLC Orchestrator (pipeline/orchestrator.py)"]
        direction LR
        S1["1. Product Analyst<br/><i>agents/roles.py</i>"] -->|".factory/01_requirements.md"| S2["2. System Architect"]
        S2 -->|".factory/02_architecture.md"| S3["3. Senior Developer"]
        S3 -->|"module.py"| S4{"4. QA & Debugger<br/><i>Self-Healing Loop</i>"}
        S4 -->|"Exit Code: 0"| S5["5. Technical Writer"]
    end
    S5 --> Output(["README.md + Verified Code"])

### Stage Roles & Least-Privilege Permissions

| Stage | Agent Role | Permitted Tools | Output Artifact |
| :--- | :--- | :--- | :--- |
| **1. Requirements** | Product Analyst | `write_file`, `todo_write` | `.factory/01_requirements.md` |
| **2. Design** | System Architect | `read_file`, `write_file` | `.factory/02_architecture.md` |
| **3. Implementation** | Senior Developer | `read_file`, `write_file`, `edit_file`, `list_files` | Production Python modules |
| **4. QA & Self-Healing** | QA & Debugger | `list_files`, `read_file`, `write_file`, `edit_file`, `grep_search`, `run_command` | `test_*.py` + automated test/debug loop |
| **5. Documentation** | Technical Writer | `list_files`, `read_file`, `write_file` | `README.md` |

---

## Key Engineering Features
* **Least-Privilege Tool Enforcement (`agents/roles.py`, `agents/base_agent.py`):** Each agent receives only the tool declarations required for its SDLC stage, enforced at both Gemini schema generation and runtime dispatch.
* **Defense-in-Depth Workspace Sandbox (`tools.py`):** Canonical path resolution (`_safe_path`), symlink & `.git` metadata blocking, regex `COMMAND_DENYLIST`, human-in-the-loop (`confirm_fn`) approval gates, and isolated `workspace/.git` checkpoints with one-click rollback.
* **Deterministic Fast-Path & Self-Healing QA (`pipeline/orchestrator.py`):** Runs `python -m unittest discover -v` deterministically first; on failure, injects inline `.py` snapshots into Stage 4, auto-runs `unittest` after every Python edit, and exits immediately upon `Exit Code: 0` (capped at 8 steps).
* **Dual CLI & 5-Stage Web Workbench (`web_server.py`, `static/index.html`):** Run headlessly via CLI or monitor live SSE tool streams, step/token telemetry, unified diffs, and HITL approval prompts in the browser.

---

## Sample Output Showcase (`examples/password_checker/`)

Inspect a complete, verified end-to-end factory run directly in [`examples/password_checker/`](examples/password_checker/) (completed in **25 steps / 73.37s**):
* [`examples/password_checker/.factory/01_requirements.md`](examples/password_checker/.factory/01_requirements.md) — Stage 1 functional requirements & edge cases
* [`examples/password_checker/.factory/02_architecture.md`](examples/password_checker/.factory/02_architecture.md) — Stage 2 module & function contracts
* [`examples/password_checker/password_checker.py`](examples/password_checker/password_checker.py) — Stage 3 implementation
* [`examples/password_checker/test_password_checker.py`](examples/password_checker/test_password_checker.py) — Stage 4 verified `unittest` suite
* [`examples/password_checker/README.md`](examples/password_checker/README.md) — Stage 5 generated documentation

For full architectural diagrams, design trade-offs, and bug root-cause analyses, see [`REPORT.md`](REPORT.md).

---

## Quick Start

```powershell
# 1. Install dependencies
pip install -r requirements.txt

# 2. Copy .env.example to .env and set your Gemini API key
Copy-Item .env.example .env
# Edit .env -> GEMINI_API_KEY=your_api_key_here

# 3. Run the 5-Stage Factory CLI
python -m pipeline.orchestrator --auto-approve "Build a Python password strength checker module password_checker.py with unit tests."

# 4. Launch the 5-Stage Web Workbench UI
python -m uvicorn web_server:app --port 8000
# Open [http://127.0.0.1:8000](http://127.0.0.1:8000) in your browser

# 5. Run automated unit & integration tests
python -m unittest discover -s tests -v
```
