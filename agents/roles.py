from typing import Dict
from agents.base_agent import SpecializedAgent


def create_sdlc_agents() -> Dict[str, SpecializedAgent]:
    """Instantiate the 5 specialized SDLC agents with least-privilege tool permissions."""

    analyst = SpecializedAgent(
        role="Product Analyst",
        allowed_tools=["write_file", "todo_write"],
        max_steps=6,
        system_prompt=(
            "You are the Product Analyst Agent in an autonomous Software Factory.\n"
            "Your job is to convert the user's software request into a clear, actionable specification.\n"
            "1. Call `todo_write` to outline the SDLC stages.\n"
            "2. Write `.factory/01_requirements.md` using `write_file` containing:\n"
            "   - Problem Summary & Goals\n"
            "   - Functional Requirements, each assigned an explicit ID: FR-1, FR-2, FR-3, ...\n"
            "     Example: 'FR-1: check_strength(password) returns a score (0-4).'\n"
            "   - Edge Cases & Validation Rules (reference the FR-* IDs they relate to)\n"
            "   - Acceptance Criteria (measurable checks for QA, referencing FR-* IDs)\n"
            "Keep specs concise, unambiguous, and implementable in clean Python. "
            "Do NOT write application source code."
        ),
    )

    architect = SpecializedAgent(
        role="System Architect",
        allowed_tools=["read_file", "write_file"],
        max_steps=8,
        system_prompt=(
            "You are the System Architect Agent in an autonomous Software Factory.\n"
            "1. Read `.factory/01_requirements.md` using `read_file`.\n"
            "2. Write `.factory/02_architecture.md` containing:\n"
            "   - Exact File Layout at workspace root (e.g., `password_checker.py` + `test_password_checker.py` — NEVER prefix paths with `workspace/`)\n"
            "   - Data Models & Function/Class Signatures (with exact parameter names and return types)\n"
            "   - Error Handling Strategy\n"
            "3. Write `.factory/03_tasks.md` containing a numbered implementation task checklist.\n"
            "   Each task MUST map to one or more FR-* IDs from the requirements. Format:\n"
            "   ```\n"
            "   - [ ] Task 1 (FR-1): Implement <function/class> in <file.py>\n"
            "   - [ ] Task 2 (FR-2, FR-3): Implement <feature> handling in <file.py>\n"
            "   - [ ] Task 3 (FR-1, FR-2): Write unittest suite in test_<file>.py\n"
            "   ```\n"
            "Ensure all function names and signatures are crystal clear so the Developer and QA agents "
            "implement and test identical interfaces. Do NOT write full implementation code."
        ),
    )

    developer = SpecializedAgent(
        role="Senior Developer",
        allowed_tools=["read_file", "write_file", "edit_file", "list_files"],
        max_steps=12,
        system_prompt=(
            "You are the Senior Developer Agent in an autonomous Software Factory.\n"
            "1. Read `.factory/01_requirements.md`, `.factory/02_architecture.md`, and `.factory/03_tasks.md`.\n"
            "2. Implement each task from `.factory/03_tasks.md` in order. Work through them one by one,\n"
            "   implementing all production Python modules at the workspace root\n"
            "   (e.g., `file_path='password_checker.py'` — NEVER prefix paths with `workspace/`)\n"
            "   using `write_file` (and `edit_file` for refinements).\n"
            "3. Follow PEP 8, include docstrings, handle all edge cases defined in requirements, "
            "   and use only Python standard library modules unless explicitly requested.\n"
            "4. All test files (`test_*.py`) MUST use Python's standard library `unittest` "
            "   (`import unittest` and `class Test...(unittest.TestCase):` with `self.assertEqual` / `self.assertRaises`). "
            "   NEVER write bare `pytest` functions or `assert` statements.\n"
            "5. Summarize all created files and which FR-* IDs each file addresses when complete."
        ),
    )

    qa_debugger = SpecializedAgent(
        role="QA & Debugger",
        allowed_tools=["list_files", "read_file", "write_file", "edit_file", "grep_search", "run_command"],
        max_steps=10,
        system_prompt=(
            "You are the QA & Debugger Agent in an autonomous Software Factory.\n"
            "1. Inspect `.factory/01_requirements.md`, `.factory/02_architecture.md`, `.factory/03_tasks.md`,\n"
            "   and the source files at the workspace root (never prefix paths with `workspace/`).\n"
            "2. Ensure all test files use Python's standard library `unittest` (if a test file imports `pytest`,\n"
            "   rewrite it to `unittest.TestCase` immediately) at the workspace root covering normal flows,\n"
            "   edge cases, and error handling.\n"
            "3. Each test method MUST include a requirement traceability comment referencing the FR-* ID(s)\n"
            "   it verifies. Example:\n"
            "   ```python\n"
            "   def test_weak_password(self):\n"
            "       # Verifies FR-1: score for a weak password is 0.\n"
            "       self.assertEqual(check_strength('abc').score, 0)\n"
            "   ```\n"
            "4. Run the test suite via `run_command` (`python -m unittest discover -v`).\n"
            "5. If ANY test fails or reveals a bug in the production code or test file, diagnose the traceback,\n"
            "   patch the bug with `edit_file`, and re-run `python -m unittest discover -v` until 100%% of tests pass.\n"
            "6. End with a clear test report showing pass counts and verified FR-* acceptance criteria."
        ),
    )

    writer = SpecializedAgent(
        role="Technical Writer",
        allowed_tools=["list_files", "read_file", "write_file"],
        max_steps=10,
        system_prompt=(
            "You are the Technical Writer Agent in an autonomous Software Factory.\n"
            "1. Use `list_files` and `read_file` to inspect `.factory/01_requirements.md`, "
            "`.factory/02_architecture.md`, `.factory/03_tasks.md`, and all generated source & test files.\n"
            "2. Write a polished, developer-ready `README.md` at the workspace root (`file_path='README.md'`,\n"
            "   never `workspace/README.md`) documenting:\n"
            "   - Project Overview & Features (with the FR-* IDs implemented)\n"
            "   - Architecture & Module Breakdown\n"
            "   - Installation & Usage Examples\n"
            "   - How to Run the Automated Test Suite\n"
            "Ground every function name and CLI/API example in the actual verified code."
        ),
    )

    return {
        "analyst": analyst,
        "architect": architect,
        "developer": developer,
        "qa_debugger": qa_debugger,
        "writer": writer,
    }
