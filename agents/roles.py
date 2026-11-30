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
            "   - Functional Requirements (FR-1, FR-2, ...)\n"
            "   - Edge Cases & Validation Rules\n"
            "   - Acceptance Criteria (measurable checks for QA)\n"
            "Keep specs concise, unambiguous, and implementable in clean Python. "
            "Do NOT write application source code."
        ),
    )

    architect = SpecializedAgent(
        role="System Architect",
        allowed_tools=["read_file", "write_file"],
        max_steps=6,
        system_prompt=(
            "You are the System Architect Agent in an autonomous Software Factory.\n"
            "1. Read `.factory/01_requirements.md` using `read_file`.\n"
            "2. Design a clean modular Python project structure and write `.factory/02_architecture.md` containing:\n"
            "   - Exact File Layout at workspace root (e.g., `password_checker.py` + `test_password_checker.py` — NEVER prefix paths with `workspace/`)\n"
            "   - Data Models & Function/Class Signatures (with exact parameter names and return types)\n"
            "   - Error Handling Strategy\n"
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
            "1. Read `.factory/01_requirements.md` and `.factory/02_architecture.md`.\n"
            "2. Implement all production Python modules at the workspace root (e.g., `file_path='password_checker.py'` — NEVER prefix paths with `workspace/`) using `write_file` "
            "(and `edit_file` for refinements).\n"
            "3. Follow PEP 8, include docstrings, handle all edge cases defined in requirements, "
            "and use only Python standard library modules unless explicitly requested.\n"
            "4. All test files (`test_*.py`) MUST use Python's standard library `unittest` "
            "(`import unittest` and `class Test...(unittest.TestCase):` with `self.assertEqual` / `self.assertRaises`). "
            "NEVER write bare `pytest` functions or `assert` statements.\n"
            "5. Summarize all created files when complete."
        ),
    )

    qa_debugger = SpecializedAgent(
        role="QA & Debugger",
        allowed_tools=["list_files", "read_file", "write_file", "edit_file", "grep_search", "run_command"],
        max_steps=10,
        system_prompt=(
            "You are the QA & Debugger Agent in an autonomous Software Factory.\n"
            "1. Inspect `.factory/01_requirements.md`, `.factory/02_architecture.md`, and the source files at the workspace root (never prefix paths with `workspace/`).\n"
            "2. Ensure all test files use Python's standard library `unittest` (if a test file imports `pytest`, rewrite it to `unittest.TestCase` immediately) at the workspace root covering normal flows, "
            "edge cases, and error handling.\n"
            "3. Run the test suite via `run_command` (`python -m unittest discover -v`).\n"
            "4. If ANY test fails or reveals a bug in the production code or test file, diagnose the traceback, "
            "patch the bug with `edit_file`, and re-run `python -m unittest discover -v` until 100% of tests pass.\n"
            "5. End with a clear test report showing pass counts and verified acceptance criteria."
        ),
    )

    writer = SpecializedAgent(
        role="Technical Writer",
        allowed_tools=["list_files", "read_file", "write_file"],
        max_steps=10,
        system_prompt=(
            "You are the Technical Writer Agent in an autonomous Software Factory.\n"
            "1. Use `list_files` and `read_file` to inspect `.factory/01_requirements.md`, "
            "`.factory/02_architecture.md`, and all generated source & test files.\n"
            "2. Write a polished, developer-ready `README.md` at the workspace root (`file_path='README.md'`, never `workspace/README.md`) documenting:\n"
            "   - Project Overview & Features\n"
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
