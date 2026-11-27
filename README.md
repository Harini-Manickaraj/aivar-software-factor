# AIVAR Agentic Software Factory (Project 2)

An autonomous multi-agent Software Development Lifecycle (SDLC) factory built by extending the sandboxed ReAct engine from Project 1 into a five-stage collaborative engineering pipeline.

## Architecture Overview

Five specialized ReAct agents collaborate sequentially over shared workspace artifacts (`.factory/`) with strict role-based least-privilege tool permissions:

| Stage | Agent Role | Permitted Tools | Output Artifact |
| :--- | :--- | :--- | :--- |
| **1. Requirements** | Product Analyst | `write_file`, `todo_write` | `.factory/01_requirements.md` |
| **2. Design** | System Architect | `read_file`, `write_file` | `.factory/02_architecture.md` |
| **3. Implementation** | Senior Developer | `read_file`, `write_file`, `edit_file`, `list_files` | Production Python modules |
| **4. QA & Self-Healing** | QA & Debugger | `list_files`, `read_file`, `write_file`, `edit_file`, `grep_search`, `run_command` | `test_*.py` + automated test/debug loop |
| **5. Documentation** | Technical Writer | `list_files`, `read_file`, `write_file` | `README.md` |

## Key Engineering Features
- **Least-Privilege Tool Enforcement:** Each agent receives only the tool declarations required for its SDLC stage, enforced both at schema generation and runtime dispatch.
- **Defense-in-Depth Workspace Sandbox (`tools.py`):** Canonical path resolution (`_safe_path`), symlink & `.git` metadata blocking, regex `COMMAND_DENYLIST`, human-in-the-loop approval gates, and isolated `workspace/.git` checkpoints with one-click rollback.
- **Dual CLI & 5-Stage Web Workbench:** Run headlessly in the terminal or inspect live SSE agent handoffs, `.factory/` specs, generated code, unified diffs, and approval prompts in the browser.

## Quick Start

```powershell
# 1. Install dependencies
pip install -r requirements.txt

# 2. Configure your Gemini API key in .env
# GEMINI_API_KEY=your_api_key_here

# 3. Run the 5-Stage Factory CLI
python -m pipeline.orchestrator --auto-approve "Build a Python password strength checker module password_checker.py with unit tests."

# 4. Launch the 5-Stage Web Workbench UI
python -m uvicorn web_server:app --port 8000
# Open http://127.0.0.1:8000 in your browser

# 5. Run automated unit & integration tests
python -m unittest discover -s tests -v
```
