import argparse
import re
import sys
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from agents.base_agent import AgentRunResult, SpecializedAgent, _unittest_passed
from agents.roles import create_sdlc_agents
import tools


STAGE_ORDER = [
    ("analyst", "Stage 1: Requirements Analysis"),
    ("architect", "Stage 2: System Architecture & Design"),
    ("developer", "Stage 3: Core Implementation"),
    ("qa_debugger", "Stage 4: QA Testing & Self-Healing"),
    ("writer", "Stage 5: Technical Documentation"),
]


@dataclass
class FactoryPipelineResult:
    project_prompt: str
    success: bool
    stages: List[AgentRunResult] = field(default_factory=list)
    total_steps: int = 0
    total_tokens: int = 0
    total_elapsed_sec: float = 0.0
    failed_stage: Optional[str] = None


def _read_workspace_text(rel_path: str) -> str:
    """Safely read a UTF-8 file inside WORKSPACE_DIR if it exists."""
    fpath = tools.WORKSPACE_DIR / rel_path
    if fpath.exists() and fpath.is_file():
        return fpath.read_text(encoding="utf-8", errors="replace").strip()
    return ""


def _count_tests_and_assertions() -> tuple[int, int]:
    """Count def test_ methods and self.assert* calls across all test_*.py files in workspace."""
    ws = tools.WORKSPACE_DIR
    test_count = 0
    assert_count = 0
    for fpath in ws.glob("test_*.py"):
        try:
            text = fpath.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        test_count += len(re.findall(r"^\s*def\s+test_", text, re.MULTILINE))
        assert_count += len(re.findall(r"\bself\.assert", text))
    return test_count, assert_count


def _list_generated_files() -> List[str]:
    """List generated project files in WORKSPACE_DIR excluding metadata dirs."""
    ws = tools.WORKSPACE_DIR
    if not ws.exists():
        return []
    files: List[str] = []
    for fpath in sorted(ws.rglob("*")):
        if not fpath.is_file():
            continue
        if any(part in {".git", "__pycache__", ".factory"} for part in fpath.parts):
            continue
        files.append(fpath.relative_to(ws).as_posix())
    return files


def _build_fallback_readme(user_request: str, qa_summary: str) -> str:
    """Deterministically synthesize workspace/README.md when LLM inference is unavailable."""
    req_md = _read_workspace_text(".factory/01_requirements.md")
    arch_md = _read_workspace_text(".factory/02_architecture.md")
    files = [f for f in _list_generated_files() if f != "README.md"]

    py_entrypoints = [
        f for f in files
        if f.endswith(".py") and not _is_test_or_init_py(f)
    ]
    has_html = "index.html" in files

    lines = [
        "# Project Documentation",
        "",
        "## Overview",
        user_request.strip(),
        "",
        "## Project Files",
    ]
    if files:
        lines.extend(f"- `{f}`" for f in files)
    else:
        lines.append("- No generated source files found.")

    lines.extend(["", "## Usage"])
    if has_html:
        lines.append("- Open `index.html` in a browser (or use **Preview index.html** / `/workspace-preview/index.html`).")
    if py_entrypoints:
        lines.append(f"- Run the main Python module: `python {py_entrypoints[0]}`")
    if not has_html and not py_entrypoints:
        lines.append("- Inspect the workspace files listed above to run or import the project modules.")

    lines.extend([
        "",
        "## Running Tests",
        "```bash",
        "python -m unittest discover -v",
        "```",
    ])

    if qa_summary.strip():
        lines.extend(["", "## QA Verification", qa_summary.strip()])
    if req_md:
        lines.extend(["", "## Requirements Summary", req_md])
    if arch_md:
        lines.extend(["", "## Architecture Summary", arch_md])

    return "\n".join(lines).rstrip() + "\n"


def _is_test_or_init_py(rel_path: str) -> bool:
    name = rel_path.rsplit("/", 1)[-1]
    return name.startswith("test_") or name == "__init__.py"


def _collect_iterate_context() -> str:
    """Gather existing .factory/ specs and workspace .py/.html files for iterative edits."""
    ws = tools.WORKSPACE_DIR
    sections: List[str] = []

    for rel_path in (
        ".factory/01_requirements.md",
        ".factory/02_architecture.md",
        ".factory/03_tasks.md",
    ):
        fpath = ws / rel_path
        if fpath.exists() and fpath.is_file():
            sections.append(f"--- {rel_path} ---\n{fpath.read_text(encoding='utf-8', errors='replace')}")

    for pattern in ("*.py", "*.html"):
        for fpath in sorted(ws.rglob(pattern)):
            if not fpath.is_file() or ".git" in fpath.parts or "__pycache__" in fpath.parts:
                continue
            rel = fpath.relative_to(ws).as_posix()
            sections.append(f"--- {rel} ---\n{fpath.read_text(encoding='utf-8', errors='replace')}")

    return "\n\n".join(sections)


def _build_stage_prompt(
    stage_key: str,
    user_request: str,
    previous_summaries: Dict[str, str],
    iterate: bool = False,
) -> str:
    if stage_key == "analyst":
        return (
            f"User Project Request:\n{user_request}\n\n"
            "Produce `.factory/01_requirements.md` with explicit FR-* requirement IDs "
            "and update the SDLC checklist via `todo_write`."
        )
    if stage_key == "architect":
        return (
            f"Original Project Request:\n{user_request}\n\n"
            f"Product Analyst Summary:\n{previous_summaries.get('analyst', '')}\n\n"
            "Read `.factory/01_requirements.md` then:\n"
            "1. Write `.factory/02_architecture.md` with exact module filenames, "
            "function/class signatures, and error-handling rules.\n"
            "2. Write `.factory/03_tasks.md` with a numbered implementation task checklist "
            "where each task references the FR-* IDs it implements."
        )
    if stage_key == "developer":
        if iterate:
            context = _collect_iterate_context()
            return (
                f"Follow-up Modification Request:\n{user_request}\n\n"
                "You are modifying/extending an existing project inside `workspace/`.\n"
                "Review the existing specs and current project files below, then use `edit_file` / `write_file` "
                "to apply the requested changes cleanly and update `test_*.py` (`unittest`) to verify new/changed behavior.\n\n"
                f"Existing Specs & Workspace Files:\n{context}"
            )
        tasks_md = _read_workspace_text(".factory/03_tasks.md")
        return (
            f"Original Project Request:\n{user_request}\n\n"
            "Read `.factory/01_requirements.md`, `.factory/02_architecture.md`, and `.factory/03_tasks.md`, "
            "then implement ALL tasks from `.factory/03_tasks.md` in order.\n\n"
            f"Task Checklist:\n{tasks_md or '(read from .factory/03_tasks.md)'}"
        )
    if stage_key == "qa_debugger":
        label = "Follow-up Modification Request" if iterate else "Original Project Request"
        tasks_md = _read_workspace_text(".factory/03_tasks.md")
        return (
            f"{label}:\n{user_request}\n\n"
            "Read `.factory/01_requirements.md`, `.factory/02_architecture.md`, `.factory/03_tasks.md`, "
            "and all generated source files. "
            "Write/update unit tests (`test_*.py`) with `# Verifies FR-*` traceability comments, "
            "run `python -m unittest discover -v` via `run_command`, "
            "and fix any bugs until every test passes.\n\n"
            f"Task Checklist (for traceability):\n{tasks_md or '(read from .factory/03_tasks.md)'}"
        )
    if stage_key == "writer":
        label = "Follow-up Modification Request" if iterate else "Original Project Request"
        req_md = _read_workspace_text(".factory/01_requirements.md")
        arch_md = _read_workspace_text(".factory/02_architecture.md")
        tasks_md = _read_workspace_text(".factory/03_tasks.md")
        gen_files = _list_generated_files()
        files_listing = "\n".join(f"- {f}" for f in gen_files) if gen_files else "(none)"
        return (
            f"{label}:\n{user_request}\n\n"
            f"QA Verification Summary:\n{previous_summaries.get('qa_debugger', '')}\n\n"
            f"Generated Workspace Files:\n{files_listing}\n\n"
            f"--- .factory/01_requirements.md ---\n{req_md or '(missing)'}\n\n"
            f"--- .factory/02_architecture.md ---\n{arch_md or '(missing)'}\n\n"
            f"--- .factory/03_tasks.md ---\n{tasks_md or '(missing)'}\n\n"
            "Write/update a clear, accurate `README.md` at workspace root (`file_path='README.md'`) "
            "immediately using `write_file`."
        )
    raise ValueError(f"Unknown stage: {stage_key}")


def _write_qa_report(failure_output: str) -> None:
    """Persist a QA failure report to .factory/04_qa_report.md."""
    ws = tools.WORKSPACE_DIR
    factory_dir = ws / ".factory"
    factory_dir.mkdir(parents=True, exist_ok=True)
    report_path = factory_dir / "04_qa_report.md"
    content = (
        "# QA Failure Report\n\n"
        "The following `unittest` failures were recorded after Stage 4 QA ran.\n"
        "The Senior Developer should read this file and apply targeted bug-fixes.\n\n"
        "## Failure Output\n\n"
        f"```\n{failure_output}\n```\n"
    )
    report_path.write_text(content, encoding="utf-8")


def run_software_factory(
    user_request: str,
    on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
    confirm_fn: Optional[Callable[[str], bool]] = None,
    auto_approve_tests: bool = False,
    iterate: bool = False,
    pause_after_spec: bool = False,
    spec_approval_fn: Optional[Callable[[], bool]] = None,
) -> FactoryPipelineResult:
    """Execute the 5-stage multi-agent SDLC pipeline inside workspace/.

    Args:
        user_request:       Natural-language description of the project to build.
        on_event:           SSE event callback (dict payload).
        confirm_fn:         HITL gate for shell commands; None = auto-approve.
        auto_approve_tests: Convenience shorthand that sets confirm_fn to auto-approve.
        iterate:            If True and existing specs exist, skip Stages 1-2 and reuse them.
        pause_after_spec:   If True (and not iterating), pause after Stage 2 and wait for
                            spec_approval_fn() to return True before Stage 3 begins.
        spec_approval_fn:   Callable that blocks until the user approves or cancels the spec.
                            Return True = approved, False = cancelled.
    """
    agents = create_sdlc_agents()
    pipeline_start = time.time()
    stage_results: List[AgentRunResult] = []
    summaries: Dict[str, str] = {}
    is_iterate = iterate and (tools.WORKSPACE_DIR / ".factory" / "01_requirements.md").exists()

    def emit(payload: Dict[str, Any]) -> None:
        if on_event:
            on_event(payload)

    if auto_approve_tests and confirm_fn is None:
        confirm_fn = lambda _cmd: True

    emit({
        "type": "pipeline_start",
        "request": user_request,
        "total_stages": len(STAGE_ORDER),
        "iterate": is_iterate,
    })

    for idx, (stage_key, stage_title) in enumerate(STAGE_ORDER, start=1):
        emit({
            "type": "stage_start",
            "stage_index": idx,
            "stage_key": stage_key,
            "stage_title": stage_title,
        })

        agent = agents[stage_key]

        # ── Iterate mode: skip analyst + architect if specs exist ──────────
        if is_iterate and stage_key in ("analyst", "architect"):
            spec_path = ".factory/01_requirements.md" if stage_key == "analyst" else ".factory/02_architecture.md"
            spec_file = tools.WORKSPACE_DIR / spec_path
            if spec_file.exists():
                summaries[stage_key] = spec_file.read_text(encoding="utf-8", errors="replace")
            res = AgentRunResult(
                role=agent.role,
                success=True,
                summary="Reused Existing Spec",
                steps_used=0,
                total_tokens=0,
                elapsed_sec=0.0,
            )
            stage_results.append(res)
            emit({
                "type": "stage_end",
                "stage_index": idx,
                "stage_key": stage_key,
                "stage_title": stage_title,
                "success": True,
                "skipped": True,
                "steps_used": 0,
                "total_tokens": 0,
                "elapsed_sec": 0.0,
                "artifacts_touched": [],
                "summary": res.summary,
            })
            continue

        stage_prompt = _build_stage_prompt(stage_key, user_request, summaries, iterate=is_iterate)

        # ── QA stage: deterministic pre-flight + anti-cheat snapshot ──────
        if stage_key == "qa_debugger":
            stage_t0 = time.perf_counter()
            test_files = list(tools.WORKSPACE_DIR.glob("test_*.py"))
            workspace_files = _list_generated_files()
            files_listing = "\n".join(f"- {f}" for f in workspace_files) or "(none)"
            code_snapshot = "\n\n".join(
                f"--- {f.name} ---\n{f.read_text(encoding='utf-8', errors='replace')}"
                for f in sorted(tools.WORKSPACE_DIR.glob("*.py"))
            )

            # Anti-cheating snapshot: record test/assertion counts before QA touches anything
            qa_pre_tests, qa_pre_asserts = _count_tests_and_assertions()

            if test_files and (confirm_fn is None or confirm_fn("python -m unittest discover -v")):
                emit({"type": "tool_call", "stage_key": stage_key, "role": agent.role,
                      "tool": "run_command", "args": {"command": "python -m unittest discover -v"}})
                test_out = tools.run_command("python -m unittest discover -v", auto_approve=True)
                emit({"type": "tool_result", "stage_key": stage_key, "role": agent.role,
                      "tool": "run_command", "result": test_out})

                if _unittest_passed(test_out):
                    stage_elapsed = round(time.perf_counter() - stage_t0, 2)
                    res = AgentRunResult(
                        role=agent.role,
                        success=True,
                        summary=f"All unit tests passed on first execution.\n{test_out}",
                        steps_used=1,
                        total_tokens=0,
                        elapsed_sec=stage_elapsed,
                    )
                    stage_results.append(res)
                    summaries[stage_key] = res.summary
                    emit({
                        "type": "stage_end",
                        "stage_index": idx,
                        "stage_key": stage_key,
                        "stage_title": stage_title,
                        "role": agent.role,
                        "success": True,
                        "steps_used": 1,
                        "total_tokens": 0,
                        "elapsed_sec": stage_elapsed,
                        "summary": res.summary,
                        "error": None,
                    })
                    continue

                stage_prompt += (
                    f"\n\nInitial test run output:\n{test_out}"
                    f"\n\nCurrent workspace files:\n{files_listing}"
                    f"\n\nCurrent workspace Python files:\n{code_snapshot}"
                    "\n\nFix the failing assertions, missing/misnamed test_*.py files, or source bugs directly "
                    "with edit_file/write_file and re-run `python -m unittest discover -v`."
                )
            elif not test_files:
                stage_prompt += (
                    "\n\nNo `test_*.py` file was found at workspace root."
                    f"\n\nCurrent workspace files:\n{files_listing}"
                    f"\n\nCurrent workspace Python files:\n{code_snapshot}"
                    "\n\nCreate or rename tests into a `test_*.py` file subclassing `unittest.TestCase` "
                    "with `def test_*` methods and run `python -m unittest discover -v`."
                )

        # ── Writer stage: LLM with deterministic fallback ─────────────────
        if stage_key == "writer":
            writer_t0 = time.perf_counter()
            try:
                res = agent.run(
                    task_prompt=stage_prompt,
                    on_event=on_event,
                    confirm_fn=confirm_fn,
                )
            except Exception as exc:
                res = AgentRunResult(
                    role=agent.role,
                    success=False,
                    summary=f"{agent.role} failed: {exc}",
                    error=str(exc),
                )
            if not res.success:
                readme_text = _build_fallback_readme(user_request, summaries.get("qa_debugger", ""))
                write_res = tools.write_file("README.md", readme_text)
                emit({
                    "type": "tool_result",
                    "stage_key": stage_key,
                    "role": agent.role,
                    "tool": "write_file",
                    "output": write_res,
                })
                res = AgentRunResult(
                    role=agent.role,
                    success=True,
                    summary="DEGRADED (offline fallback): Generated README.md using deterministic template because LLM inference was unavailable.",
                    steps_used=res.steps_used or 1,
                    total_tokens=res.total_tokens,
                    elapsed_sec=round(time.perf_counter() - writer_t0, 2),
                    artifacts_touched=["README.md"],
                )
        else:
            res = agent.run(
                task_prompt=stage_prompt,
                on_event=on_event,
                confirm_fn=confirm_fn,
            )

        # ── QA post-processing: anti-cheat + bounded Dev feedback loop ────
        if stage_key == "qa_debugger":
            # Anti-cheating guardrail: verify QA did not delete or weaken tests
            qa_post_tests, qa_post_asserts = _count_tests_and_assertions()
            if qa_post_tests < qa_pre_tests or qa_post_asserts < qa_pre_asserts:
                rollback_msg = tools.undo_last_checkpoint()
                cheat_msg = (
                    f"[ANTI-CHEAT] QA stage reduced test methods "
                    f"({qa_pre_tests} -> {qa_post_tests}) or assertion count "
                    f"({qa_pre_asserts} -> {qa_post_asserts}). "
                    "Tests must not be deleted or weakened to make them pass. "
                    f"Workspace rolled back: {rollback_msg}"
                )
                emit({"type": "anti_cheat_violation", "stage_key": stage_key, "detail": cheat_msg})
                res = AgentRunResult(
                    role=agent.role,
                    success=False,
                    summary=cheat_msg,
                    steps_used=res.steps_used,
                    total_tokens=res.total_tokens,
                    elapsed_sec=round(time.perf_counter() - stage_t0, 2),
                    error="anti_cheat_violation",
                )

            elif not res.success:
                # QA failed legitimately (not anti-cheat) → try one bounded Developer repair pass
                emit({"type": "tool_call", "stage_key": stage_key, "role": agent.role,
                      "tool": "run_command", "args": {"command": "python -m unittest discover -v"}})
                verify_out = tools.run_command("python -m unittest discover -v", auto_approve=True)
                emit({"type": "tool_result", "stage_key": stage_key, "role": agent.role,
                      "tool": "run_command", "result": verify_out})

                if _unittest_passed(verify_out):
                    res.success = True
                    res.error = None
                    res.summary = f"Unit tests verified passing after QA edits.\n{verify_out}"
                else:
                    # Write failure report and invoke a bounded Developer repair pass
                    _write_qa_report(verify_out)
                    emit({"type": "qa_feedback_loop_start",
                          "stage_key": stage_key,
                          "detail": "QA tests still failing — invoking bounded Developer repair pass."})

                    tasks_md = _read_workspace_text(".factory/03_tasks.md")
                    qa_report = _read_workspace_text(".factory/04_qa_report.md")
                    dev_repair_prompt = (
                        f"Original Project Request:\n{user_request}\n\n"
                        "URGENT — QA has detected test failures. Read `.factory/04_qa_report.md` for the "
                        "exact failure tracebacks and apply the minimum targeted fixes to the production source "
                        "code (do NOT modify `test_*.py` files) to make all tests pass.\n\n"
                        f"--- .factory/04_qa_report.md ---\n{qa_report}\n\n"
                        f"--- .factory/03_tasks.md ---\n{tasks_md or '(read from workspace)'}"
                    )
                    dev_repair_agent = SpecializedAgent(
                        role="Senior Developer",
                        allowed_tools=["read_file", "write_file", "edit_file", "list_files"],
                        max_steps=6,
                        system_prompt=agents["developer"].system_prompt,
                    )
                    repair_res = dev_repair_agent.run(
                        task_prompt=dev_repair_prompt,
                        on_event=on_event,
                        confirm_fn=confirm_fn,
                    )
                    emit({"type": "qa_feedback_loop_end",
                          "stage_key": stage_key,
                          "developer_success": repair_res.success,
                          "developer_summary": repair_res.summary})

                    # Final verification after repair
                    emit({"type": "tool_call", "stage_key": stage_key, "role": agent.role,
                          "tool": "run_command", "args": {"command": "python -m unittest discover -v"}})
                    final_out = tools.run_command("python -m unittest discover -v", auto_approve=True)
                    emit({"type": "tool_result", "stage_key": stage_key, "role": agent.role,
                          "tool": "run_command", "result": final_out})

                    if _unittest_passed(final_out):
                        res.success = True
                        res.error = None
                        res.summary = (
                            f"Unit tests passed after Developer repair pass.\n{final_out}"
                        )
                        res.steps_used += repair_res.steps_used
                        res.total_tokens += repair_res.total_tokens
                        res.artifacts_touched = sorted(set(
                            res.artifacts_touched + repair_res.artifacts_touched
                        ))
                    else:
                        res.error = "qa_tests_still_failing_after_repair"
                        res.summary = (
                            f"Tests still failing after bounded Developer repair pass.\n{final_out}"
                        )

            res.elapsed_sec = round(time.perf_counter() - stage_t0, 2)

        # ── Spec approval gate: pause after Stage 2 if requested ──────────
        if stage_key == "architect" and pause_after_spec and not is_iterate and res.success:
            req_md = _read_workspace_text(".factory/01_requirements.md")
            arch_md = _read_workspace_text(".factory/02_architecture.md")
            tasks_md = _read_workspace_text(".factory/03_tasks.md")
            emit({
                "type": "spec_approval_required",
                "stage_key": stage_key,
                "artifacts": {
                    ".factory/01_requirements.md": req_md,
                    ".factory/02_architecture.md": arch_md,
                    ".factory/03_tasks.md": tasks_md,
                },
            })
            # Block until approval or cancellation
            if spec_approval_fn is not None:
                approved = spec_approval_fn()
            else:
                approved = True  # no gate provided → auto-approve

            if not approved:
                # User cancelled the spec — stop the pipeline cleanly
                cancel_res = AgentRunResult(
                    role=agent.role,
                    success=False,
                    summary="Pipeline cancelled by user during spec review.",
                    steps_used=res.steps_used,
                    total_tokens=res.total_tokens,
                    elapsed_sec=res.elapsed_sec,
                    error="spec_review_cancelled",
                )
                # Replace the architect result with the cancellation result
                stage_results.append(cancel_res)
                summaries[stage_key] = cancel_res.summary
                emit({
                    "type": "stage_end",
                    "stage_index": idx,
                    "stage_key": stage_key,
                    "stage_title": stage_title,
                    "success": False,
                    "skipped": False,
                    "steps_used": cancel_res.steps_used,
                    "total_tokens": cancel_res.total_tokens,
                    "elapsed_sec": cancel_res.elapsed_sec,
                    "artifacts_touched": res.artifacts_touched,
                    "summary": cancel_res.summary,
                })
                total_steps = sum(r.steps_used for r in stage_results)
                total_tokens = sum(r.total_tokens for r in stage_results)
                elapsed = round(time.time() - pipeline_start, 2)
                emit({"type": "pipeline_error", "failed_stage": stage_title,
                      "error": cancel_res.error})
                return FactoryPipelineResult(
                    project_prompt=user_request,
                    success=False,
                    stages=stage_results,
                    total_steps=total_steps,
                    total_tokens=total_tokens,
                    total_elapsed_sec=elapsed,
                    failed_stage=stage_title,
                )
            # Approved — emit a confirmation event and continue
            emit({"type": "spec_approved", "stage_key": stage_key})

        stage_results.append(res)
        summaries[stage_key] = res.summary

        emit({
            "type": "stage_end",
            "stage_index": idx,
            "stage_key": stage_key,
            "stage_title": stage_title,
            "success": res.success,
            "steps_used": res.steps_used,
            "total_tokens": res.total_tokens,
            "elapsed_sec": res.elapsed_sec,
            "artifacts_touched": res.artifacts_touched,
            "summary": res.summary,
        })

        if not res.success:
            total_steps = sum(r.steps_used for r in stage_results)
            total_tokens = sum(r.total_tokens for r in stage_results)
            elapsed = round(time.time() - pipeline_start, 2)
            emit({"type": "pipeline_error", "failed_stage": stage_title,
                  "error": res.error or res.summary})
            return FactoryPipelineResult(
                project_prompt=user_request,
                success=False,
                stages=stage_results,
                total_steps=total_steps,
                total_tokens=total_tokens,
                total_elapsed_sec=elapsed,
                failed_stage=stage_title,
            )

    total_steps = sum(r.steps_used for r in stage_results)
    total_tokens = sum(r.total_tokens for r in stage_results)
    elapsed = round(time.time() - pipeline_start, 2)

    emit({
        "type": "pipeline_done",
        "success": True,
        "total_steps": total_steps,
        "total_tokens": total_tokens,
        "total_elapsed_sec": elapsed,
    })

    return FactoryPipelineResult(
        project_prompt=user_request,
        success=True,
        stages=stage_results,
        total_steps=total_steps,
        total_tokens=total_tokens,
        total_elapsed_sec=elapsed,
    )


def run_quick_fix(
    error_output: str,
    target_file: str = "",
    on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """Run a bounded QA/Developer repair pass on failing workspace code with anti-cheat guardrails."""
    def emit(payload: Dict[str, Any]) -> None:
        if on_event:
            on_event(payload)

    cleaned_error = (error_output or "").strip()
    if not cleaned_error:
        return {
            "status": "error",
            "success": False,
            "summary": "Error output cannot be empty.",
            "verification": "",
            "artifacts_touched": [],
        }

    agents = create_sdlc_agents()
    pre_tests, pre_asserts = _count_tests_and_assertions()
    _write_qa_report(cleaned_error)

    context = _collect_iterate_context()
    target_hint = f"\nActive / Target File: `{target_file.strip()}`\n" if target_file and target_file.strip() else ""
    fix_prompt = (
        "URGENT — Unit tests or execution failed in `workspace/`.\n"
        f"{target_hint}\n"
        "Diagnose the failure traceback below and inspect the workspace files. "
        "Apply the minimum targeted bug fix using `edit_file` or `write_file` "
        "(do NOT delete or weaken existing `test_*.py` tests or assertions), "
        "then verify with `python -m unittest discover -v`.\n\n"
        f"--- Failure Output ---\n{cleaned_error}\n\n"
        f"--- Current Workspace Context ---\n{context or '(empty)'}"
    )

    repair_agent = SpecializedAgent(
        role="QA & Debugger",
        allowed_tools=agents["qa_debugger"].allowed_tools,
        max_steps=8,
        system_prompt=agents["qa_debugger"].system_prompt,
    )

    emit({"type": "quick_fix_start", "target_file": target_file})
    res = repair_agent.run(
        task_prompt=fix_prompt,
        on_event=on_event,
        confirm_fn=lambda _cmd: True,
    )

    post_tests, post_asserts = _count_tests_and_assertions()
    if post_tests < pre_tests or post_asserts < pre_asserts:
        rollback_msg = tools.undo_last_checkpoint()
        cheat_msg = (
            f"[ANTI-CHEAT] Quick fix reduced test methods ({pre_tests} -> {post_tests}) "
            f"or assertion count ({pre_asserts} -> {post_asserts}). "
            f"Workspace rolled back: {rollback_msg}"
        )
        emit({"type": "anti_cheat_violation", "detail": cheat_msg})
        return {
            "status": "blocked",
            "success": False,
            "summary": cheat_msg,
            "verification": "",
            "artifacts_touched": [],
        }

    verify_out = tools.run_command("python -m unittest discover -v", auto_approve=True)
    tests_passed = _unittest_passed(verify_out)
    emit({"type": "quick_fix_end", "success": res.success, "tests_passed": tests_passed})

    status = "fixed" if (res.success and tests_passed) else ("applied" if res.success else "failed")
    return {
        "status": status,
        "success": bool(res.success and tests_passed),
        "summary": res.summary,
        "verification": verify_out,
        "artifacts_touched": res.artifacts_touched,
    }


def _cli_event_printer(event: Dict[str, Any]) -> None:
    etype = event.get("type")
    if etype == "stage_start":
        print(f"\n{'='*65}\n[{event['stage_index']}/5] {event['stage_title']}\n{'='*65}")
    elif etype == "tool_call":
        print(f"  -> ({event.get('role', '?')}) {event['tool']}({list(event.get('args', {}).keys())})")
    elif etype == "stage_end":
        status = "PASS" if event["success"] else "FAIL"
        print(
            f"  [{status}] {event['stage_title']} | "
            f"Steps: {event['steps_used']} | Tokens: {event['total_tokens']} | "
            f"Time: {event['elapsed_sec']}s"
        )
    elif etype == "spec_approval_required":
        print("\n[SPEC REVIEW] Specs are ready. Review .factory/ and press Enter to approve (or type 'cancel').")
    elif etype == "qa_feedback_loop_start":
        print(f"  [QA->Dev] {event.get('detail', 'Bounded repair pass starting...')}")
    elif etype == "qa_feedback_loop_end":
        ok = event.get("developer_success")
        print(f"  [QA->Dev] Developer repair {'succeeded' if ok else 'failed'}.")


def main() -> None:
    parser = argparse.ArgumentParser(description="AIVAR Agentic Software Factory CLI")
    parser.add_argument("prompt", nargs="*", help="Software project specification to build")
    parser.add_argument("--auto-approve", action="store_true", help="Auto-approve QA test commands")
    parser.add_argument("--pause-after-spec", action="store_true",
                        help="Pause after Stage 2 for manual spec review before Stage 3")
    parser.add_argument("--undo", action="store_true", help="Roll back the last workspace checkpoint")
    args = parser.parse_args()

    if args.undo:
        print(tools.undo_last_checkpoint())
        return

    user_prompt = " ".join(args.prompt).strip()
    if not user_prompt:
        user_prompt = input("Describe the software project to build: ").strip()
    if not user_prompt:
        print("Error: Empty project description.")
        sys.exit(1)

    def cli_spec_approval() -> bool:
        answer = input("Approve specs and begin implementation? [y/n]: ").strip().lower()
        return answer == "y"

    result = run_software_factory(
        user_request=user_prompt,
        on_event=_cli_event_printer,
        auto_approve_tests=args.auto_approve,
        pause_after_spec=args.pause_after_spec,
        spec_approval_fn=cli_spec_approval if args.pause_after_spec else None,
    )

    print("\n" + "=" * 65)
    print(f"FACTORY RUN {'SUCCEEDED' if result.success else 'FAILED'}")
    print(f"Total Steps: {result.total_steps} | Total Tokens: {result.total_tokens} | Time: {result.total_elapsed_sec}s")
    print("=" * 65)


if __name__ == "__main__":
    main()
