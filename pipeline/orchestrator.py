import argparse
import sys
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from agents.base_agent import AgentRunResult, _unittest_passed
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

    for rel_path in (".factory/01_requirements.md", ".factory/02_architecture.md"):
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
            "Produce `.factory/01_requirements.md` and update the SDLC checklist via `todo_write`."
        )
    if stage_key == "architect":
        return (
            f"Original Project Request:\n{user_request}\n\n"
            f"Product Analyst Summary:\n{previous_summaries.get('analyst', '')}\n\n"
            "Read `.factory/01_requirements.md` and write `.factory/02_architecture.md` with exact module "
            "filenames, function/class signatures, and error-handling rules."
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
        return (
            f"Original Project Request:\n{user_request}\n\n"
            "Read `.factory/01_requirements.md` and `.factory/02_architecture.md`, then implement all "
            "required Python modules cleanly in `workspace/`."
        )
    if stage_key == "qa_debugger":
        label = "Follow-up Modification Request" if iterate else "Original Project Request"
        return (
            f"{label}:\n{user_request}\n\n"
            "Read `.factory/01_requirements.md`, `.factory/02_architecture.md`, and all generated source files. "
            "Write/update unit tests (`test_*.py`), run `python -m unittest discover -v` via `run_command`, "
            "and fix any bugs until every test passes."
        )
    if stage_key == "writer":
        label = "Follow-up Modification Request" if iterate else "Original Project Request"
        req_md = _read_workspace_text(".factory/01_requirements.md")
        arch_md = _read_workspace_text(".factory/02_architecture.md")
        gen_files = _list_generated_files()
        files_listing = "\n".join(f"- {f}" for f in gen_files) if gen_files else "(none)"
        return (
            f"{label}:\n{user_request}\n\n"
            f"QA Verification Summary:\n{previous_summaries.get('qa_debugger', '')}\n\n"
            f"Generated Workspace Files:\n{files_listing}\n\n"
            f"--- .factory/01_requirements.md ---\n{req_md or '(missing)'}\n\n"
            f"--- .factory/02_architecture.md ---\n{arch_md or '(missing)'}\n\n"
            "Write/update a clear, accurate `README.md` at workspace root (`file_path='README.md'`) "
            "immediately using `write_file`."
        )
    raise ValueError(f"Unknown stage: {stage_key}")


def run_software_factory(
    user_request: str,
    on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
    confirm_fn: Optional[Callable[[str], bool]] = None,
    auto_approve_tests: bool = False,
    iterate: bool = False,
) -> FactoryPipelineResult:
    """Execute the 5-stage multi-agent SDLC pipeline inside workspace/."""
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
        if stage_key == "qa_debugger":
            stage_t0 = time.perf_counter()
            import tools as _tools
            test_files = list(_tools.WORKSPACE_DIR.glob("test_*.py"))
            workspace_files = _list_generated_files()
            files_listing = "\n".join(f"- {f}" for f in workspace_files) or "(none)"
            code_snapshot = "\n\n".join(
                f"--- {f.name} ---\n{f.read_text(encoding='utf-8', errors='replace')}"
                for f in sorted(_tools.WORKSPACE_DIR.glob("*.py"))
            )
            if test_files and (confirm_fn is None or confirm_fn("python -m unittest discover -v")):
                if on_event:
                    on_event({"type": "tool_call", "stage_key": stage_key, "role": agent.role, "tool": "run_command", "args": {"command": "python -m unittest discover -v"}})
                test_out = _tools.run_command("python -m unittest discover -v", auto_approve=True)
                if on_event:
                    on_event({"type": "tool_result", "stage_key": stage_key, "role": agent.role, "tool": "run_command", "result": test_out})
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
                    if on_event:
                        on_event({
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
                    summary="Generated README.md (offline fallback)",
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
        if stage_key == "qa_debugger":
            if not res.success:
                import tools as _tools
                emit({"type": "tool_call", "stage_key": stage_key, "role": agent.role, "tool": "run_command", "args": {"command": "python -m unittest discover -v"}})
                verify_out = _tools.run_command("python -m unittest discover -v", auto_approve=True)
                emit({"type": "tool_result", "stage_key": stage_key, "role": agent.role, "tool": "run_command", "result": verify_out})
                if _unittest_passed(verify_out):
                    res.success = True
                    res.error = None
                    res.summary = f"Unit tests verified passing after QA edits.\n{verify_out}"
            res.elapsed_sec = round(time.perf_counter() - stage_t0, 2)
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
            emit({"type": "pipeline_error", "failed_stage": stage_title, "error": res.error or res.summary})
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


def _cli_event_printer(event: Dict[str, Any]) -> None:
    etype = event.get("type")
    if etype == "stage_start":
        print(f"\n{'='*65}\n[{event['stage_index']}/5] {event['stage_title']}\n{'='*65}")
    elif etype == "tool_call":
        print(f"  -> ({event['role']}) {event['tool']}({list(event.get('args', {}).keys())})")
    elif etype == "stage_end":
        status = "PASS" if event["success"] else "FAIL"
        print(
            f"  [{status}] {event['stage_title']} | "
            f"Steps: {event['steps_used']} | Tokens: {event['total_tokens']} | "
            f"Time: {event['elapsed_sec']}s"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="AIVAR Agentic Software Factory CLI")
    parser.add_argument("prompt", nargs="*", help="Software project specification to build")
    parser.add_argument("--auto-approve", action="store_true", help="Auto-approve QA test commands")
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

    result = run_software_factory(
        user_request=user_prompt,
        on_event=_cli_event_printer,
        auto_approve_tests=args.auto_approve,
    )

    print("\n" + "=" * 65)
    print(f"FACTORY RUN {'SUCCEEDED' if result.success else 'FAILED'}")
    print(f"Total Steps: {result.total_steps} | Total Tokens: {result.total_tokens} | Time: {result.total_elapsed_sec}s")
    print("=" * 65)


if __name__ == "__main__":
    main()
