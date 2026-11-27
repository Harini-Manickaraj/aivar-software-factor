import argparse
import sys
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from agents.base_agent import AgentRunResult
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


def _build_stage_prompt(stage_key: str, user_request: str, previous_summaries: Dict[str, str]) -> str:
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
        return (
            f"Original Project Request:\n{user_request}\n\n"
            "Read `.factory/01_requirements.md` and `.factory/02_architecture.md`, then implement all "
            "required Python modules cleanly in `workspace/`."
        )
    if stage_key == "qa_debugger":
        return (
            f"Original Project Request:\n{user_request}\n\n"
            "Read `.factory/01_requirements.md`, `.factory/02_architecture.md`, and all generated source files. "
            "Write unit tests (`test_*.py`), run `python -m unittest discover -v` via `run_command`, "
            "and fix any bugs until every test passes."
        )
    if stage_key == "writer":
        return (
            f"Original Project Request:\n{user_request}\n\n"
            f"QA Verification Summary:\n{previous_summaries.get('qa_debugger', '')}\n\n"
            "Inspect all generated files and write a clear, accurate `README.md` inside `workspace/`."
        )
    raise ValueError(f"Unknown stage: {stage_key}")


def run_software_factory(
    user_request: str,
    on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
    confirm_fn: Optional[Callable[[str], bool]] = None,
    auto_approve_tests: bool = False,
) -> FactoryPipelineResult:
    """Execute the 5-stage multi-agent SDLC pipeline inside workspace/."""
    agents = create_sdlc_agents()
    pipeline_start = time.time()
    stage_results: List[AgentRunResult] = []
    summaries: Dict[str, str] = {}

    def emit(payload: Dict[str, Any]) -> None:
        if on_event:
            on_event(payload)

    if auto_approve_tests and confirm_fn is None:
        confirm_fn = lambda _cmd: True

    emit({"type": "pipeline_start", "request": user_request, "total_stages": len(STAGE_ORDER)})

    for idx, (stage_key, stage_title) in enumerate(STAGE_ORDER, start=1):
        emit({
            "type": "stage_start",
            "stage_index": idx,
            "stage_key": stage_key,
            "stage_title": stage_title,
        })

        stage_prompt = _build_stage_prompt(stage_key, user_request, summaries)
        agent = agents[stage_key]
        if stage_key == "qa_debugger":
            import tools as _tools
            test_files = list(_tools.WORKSPACE_DIR.glob("test_*.py"))
            if test_files and (confirm_fn is None or confirm_fn("python -m unittest discover -v")):
                if on_event:
                    on_event({"type": "tool_call", "stage_key": stage_key, "role": agent.role, "tool": "run_command", "args": {"command": "python -m unittest discover -v"}})
                test_out = _tools.run_command("python -m unittest discover -v", auto_approve=True)
                if on_event:
                    on_event({"type": "tool_result", "stage_key": stage_key, "role": agent.role, "tool": "run_command", "result": test_out})
                if "exit code: 0" in test_out.lower() and "Ran 0 tests" not in test_out:
                    stage_elapsed = round(time.time() - stage_t0, 2)
                    from agents.base_agent import AgentRunResult
                    res = AgentRunResult(
                        role=agent.role,
                        success=True,
                        summary=f"All unit tests passed on first execution.\n{test_out}",
                        steps_used=1,
                        total_tokens=0,
                        elapsed_sec=stage_elapsed,
                    )
                    stage_results.append(res)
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
                code_snapshot = "\n\n".join(f"--- {f.name} ---\n{f.read_text(encoding='utf-8', errors='replace')}" for f in sorted(_tools.WORKSPACE_DIR.glob("*.py")))
                stage_prompt += f"\n\nInitial test run output:\n{test_out}\n\nCurrent workspace Python files:\n{code_snapshot}\n\nFix the failing assertions or source bugs directly with edit_file/write_file and re-run `python -m unittest discover -v`."

        res = agent.run(
            task_prompt=stage_prompt,
            on_event=on_event,
            confirm_fn=confirm_fn,
        )
        if stage_key == "qa_debugger" and not res.success:
            import tools as _tools
            verify_out = _tools.run_command("python -m unittest discover -v", auto_approve=True)
            if "exit code: 0" in verify_out.lower() and "ran 0 tests" not in verify_out.lower():
                res.success = True
                res.error = None
                res.summary = f"Unit tests verified passing after QA edits.\n{verify_out}" 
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
