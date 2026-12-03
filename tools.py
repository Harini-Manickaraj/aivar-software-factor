import difflib
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

from dotenv import load_dotenv
from rich.console import Console
from rich.panel import Panel

# Pattern matching environment variable names that must never be exposed to child processes.
_SENSITIVE_ENV_RE = re.compile(
    r"(GEMINI_API_KEY|GOOGLE_API_KEY|.*_KEY$|.*_SECRET$|.*_TOKEN$)",
    re.IGNORECASE,
)


def _make_safe_env() -> dict:
    """Return a copy of os.environ with all credential variables stripped."""
    return {
        k: v
        for k, v in os.environ.items()
        if not _SENSITIVE_ENV_RE.match(k)
    }

BASE_DIR = Path(__file__).resolve().parent
WORKSPACE_DIR = (BASE_DIR / "workspace").resolve()
WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)


def resolve_env_file() -> Path:
    """Resolve .env path: AIVAR_ENV_FILE -> ~/.aivar/.env (if present) -> repo .env."""
    override = os.getenv("AIVAR_ENV_FILE", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    home_env = Path.home() / ".aivar" / ".env"
    if home_env.is_file():
        return home_env.resolve()
    return (BASE_DIR / ".env").resolve()


def load_app_env() -> Path:
    """Load environment variables from the resolved external or repo .env file."""
    env_path = resolve_env_file()
    if env_path.is_file():
        load_dotenv(dotenv_path=env_path, override=False)
    else:
        load_dotenv(override=False)
    return env_path


def _is_env_name(name: str) -> bool:
    """Return True if a filename/segment is .env or .env.* (case-insensitive)."""
    lower = name.lower()
    return lower == ".env" or lower.startswith(".env.")


def _is_blocked_env_path(resolved_target: Path) -> bool:
    """Return True if the resolved path points to any .env/.env.* file or configured env file."""
    if _is_env_name(resolved_target.name):
        return True
    if resolved_target == (BASE_DIR / ".env").resolve():
        return True
    if resolved_target == resolve_env_file():
        return True
    if resolved_target.is_relative_to(WORKSPACE_DIR):
        for part in resolved_target.relative_to(WORKSPACE_DIR).parts:
            if _is_env_name(part):
                return True
    return False

console = Console()
MAX_OUTPUT_CHARS = 8000
_CURRENT_PLAN: list[str] = []

COMMAND_DENYLIST = [
    r"\.\.",
    r"\.env",
    r"rm\s+-rf",
    r"\bsudo\b",
    r"\bcurl\b|\bwget\b|\bInvoke-WebRequest\b",
]

# ---------------------------------------------------------------------------
# Per-role write path prefix enforcement
# ---------------------------------------------------------------------------
# Each entry is a list of *allowed* path prefix strings.  The sentinel value
# None means "allow any workspace path" (developer is handled with custom logic).
_ROLE_WRITE_PREFIXES: dict[str, list[str] | None] = {
    "Product Analyst":    [".factory/01_"],
    "System Architect":   [".factory/02_", ".factory/03_tasks"],
    "Senior Developer":   None,          # custom check: allow any EXCEPT .factory/ and test_ deletion
    "QA & Debugger":      None,          # custom check: allow test_*, .factory/04_, and bug fixes; never delete tests
    "Technical Writer":   ["README.md", "docs/"],
}


def check_write_permission(role: str, file_path: str, operation: str = "write") -> None:
    """Raise PermissionError with a [PERMISSION DENIED] message if `role` cannot
    write/edit/delete `file_path`.

    Args:
        role:       The agent role name, e.g. "Product Analyst".
        file_path:  Workspace-relative path being written.
        operation:  "write" or "delete" (delete has stricter rules for QA).
    """
    prefixes = _ROLE_WRITE_PREFIXES.get(role)

    # --- Senior Developer: cannot touch .factory/ files ---
    if role == "Senior Developer":
        if file_path.startswith(".factory/"):
            raise PermissionError(
                f"[PERMISSION DENIED] Role '{role}' cannot write to '.factory/' paths."
            )
        name = file_path.rsplit("/", 1)[-1]
        if name.startswith("test_"):
            target = WORKSPACE_DIR / file_path
            if target.exists():
                raise PermissionError(
                    f"[PERMISSION DENIED] Role '{role}' cannot modify or overwrite existing "
                    f"test file '{file_path}' (only initial creation is permitted; QA owns tests afterwards)."
                )
        return  # all other workspace files are permitted

    # --- QA & Debugger: special logic ---
    if role == "QA & Debugger":
        # On DELETE operations, never allow removing test_*.py files
        if operation == "delete":
            name = file_path.rsplit("/", 1)[-1]
            if name.startswith("test_"):
                raise PermissionError(
                    f"[PERMISSION DENIED] Role '{role}' cannot delete test files ('{file_path}')."
                )
        # QA can write to test_* files, .factory/04_*, and source bug-fix files
        # It must NOT create or modify .factory/01_ or .factory/02_ docs
        for forbidden_prefix in (".factory/01_", ".factory/02_"):
            if file_path.startswith(forbidden_prefix):
                raise PermissionError(
                    f"[PERMISSION DENIED] Role '{role}' cannot modify '{file_path}'."
                )
        return

    # --- Roles with explicit prefix allowlists ---
    if prefixes is None:
        return  # no restriction
    for prefix in prefixes:
        if file_path.startswith(prefix):
            return
    raise PermissionError(
        f"[PERMISSION DENIED] Role '{role}' is not allowed to write to '{file_path}'. "
        f"Allowed prefixes: {prefixes}"
    )


# Active role for the current tool call (injected by base_agent.py before each dispatch)
_CURRENT_ROLE: str | None = None


def _get_current_role() -> str | None:
    return _CURRENT_ROLE


def set_current_role(role: str | None) -> None:
    """Called by base_agent before dispatching write_file / edit_file."""
    global _CURRENT_ROLE
    _CURRENT_ROLE = role


def _truncate(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    """Truncates oversized outputs to protect the LLM context window."""
    if len(text) <= limit:
        return text
    half = limit // 2
    omitted = len(text) - limit
    return f"{text[:half]}\n\n... [{omitted} characters truncated] ...\n\n{text[-half:]}"


def _safe_path(file_path: str) -> Path:
    """Resolves a path inside WORKSPACE_DIR and blocks traversal, symlinks, .git, and .env files."""
    if not file_path or not file_path.strip():
        raise ValueError("File path cannot be empty.")

    raw_target = WORKSPACE_DIR / file_path
    for parent in [raw_target, *raw_target.parents]:
        if parent == WORKSPACE_DIR:
            break
        if parent.is_symlink():
            raise ValueError(f"Access denied: Symlinks are not allowed ({parent.name}).")

    resolved_target = raw_target.resolve()
    if not resolved_target.is_relative_to(WORKSPACE_DIR):
        raise ValueError(f"Access denied: '{file_path}' escapes the workspace sandbox.")
    if resolved_target == WORKSPACE_DIR / ".git" or (WORKSPACE_DIR / ".git") in resolved_target.parents:
        raise ValueError("Access denied: Direct access to workspace .git metadata is blocked.")
    if _is_blocked_env_path(resolved_target):
        raise ValueError("Access denied: Direct access to .env files is blocked.")
    return resolved_target


def _rm_readonly(func, path, _):
    os.chmod(path, stat.S_IWRITE)
    func(path)


def _git(*args: str) -> subprocess.CompletedProcess:
    """Runs git pinned strictly to workspace/.git so it can never walk up to the parent repo."""
    git_dir = WORKSPACE_DIR / ".git"
    env = {
        **_make_safe_env(),
        "GIT_DIR": str(git_dir),
        "GIT_WORK_TREE": str(WORKSPACE_DIR),
    }
    return subprocess.run(
        ["git", *args],
        cwd=str(WORKSPACE_DIR),
        env=env,
        capture_output=True,
        text=True,
    )


def _ensure_workspace_git() -> None:
    """Initializes or repairs a local Git repository inside workspace/ for automatic checkpoints."""
    git_dir = WORKSPACE_DIR / ".git"
    if git_dir.exists():
        probe = _git("rev-parse", "--is-inside-work-tree")
        if probe.returncode == 0 and probe.stdout.strip() == "true":
            return
        # Broken or empty .git directory left behind by partial cleanup -> wipe and re-init
        if git_dir.is_dir():
            shutil.rmtree(git_dir, onerror=_rm_readonly)
        else:
            git_dir.unlink()

    _git("init")
    _git("config", "user.email", "agent@aivar.local")
    _git("config", "user.name", "AIVAR Agent")
    _git("config", "core.autocrlf", "false")
    _git("add", "-A")
    _git("commit", "-m", "checkpoint: initial workspace", "--allow-empty")


def checkpoint_workspace(label: str) -> None:
    """Commits a workspace snapshot pinned strictly to workspace/.git."""
    _ensure_workspace_git()
    _git("add", "-A")
    # Always commit (even if empty on 'before') so every mutation has a 1:1 before/after pair
    _git("commit", "-m", f"checkpoint: {label}", "--allow-empty")


def undo_last_checkpoint() -> str:
    """Rolls back the workspace to the 'before' snapshot of the most recent file edit."""
    git_dir = WORKSPACE_DIR / ".git"
    if not git_dir.exists():
        return "Nothing to undo: no checkpoints exist yet."

    probe = _git("rev-parse", "--is-inside-work-tree")
    if probe.returncode != 0 or probe.stdout.strip() != "true":
        return "Nothing to undo: workspace checkpoint repository is uninitialized."

    head_msg = _git("log", "-1", "--pretty=format:%s").stdout.strip()
    if not head_msg.startswith("checkpoint:"):
        return "Nothing to undo: no completed agent file edit at HEAD."

    # If HEAD is 'checkpoint: after ...', reset 1 commit to its matching 'before' snapshot.
    # If HEAD is already a 'before' snapshot (from a previous /undo), reset 2 commits to the prior 'before' snapshot.
    steps_back = 1 if head_msg.startswith("checkpoint: after") else 2
    log = _git("log", "-n", str(steps_back + 1), "--pretty=format:%h %s")
    commits = [line for line in log.stdout.splitlines() if line.strip()]
    if len(commits) <= steps_back:
        return "Nothing to undo: already at initial workspace state."

    _git("reset", "--hard", f"HEAD~{steps_back}")
    _git("clean", "-fd")
    return f"Rolled back workspace to checkpoint: {commits[steps_back]}"


def list_files(directory: str = ".") -> str:
    """Recursively lists files and folders (marked with '/') inside the workspace."""
    try:
        target = _safe_path(directory)
        if not target.exists():
            return f"Error: Directory '{directory}' does not exist."
        if not target.is_dir():
            return f"Error: '{directory}' is a file, not a directory."

        entries = []
        for root, dirs, files in os.walk(target):
            dirs[:] = sorted(d for d in dirs if d not in {"__pycache__", ".git", ".pytest_cache"})
            rel_root = Path(root).relative_to(WORKSPACE_DIR)
            for d in dirs:
                rel_d = (rel_root / d).as_posix()
                entries.append(f"{rel_d}/")
            for f in sorted(files):
                if _is_env_name(f):
                    continue
                rel_f = (rel_root / f).as_posix()
                entries.append(rel_f)

        return _truncate("\n".join(entries)) if entries else "The workspace folder is currently empty."
    except Exception as e:
        return f"Error listing files: {e}"


def read_file(file_path: str) -> str:
    """Reads a UTF-8 text file inside the workspace safely, rejecting binary and .env files."""
    try:
        target = _safe_path(file_path)
        if _is_blocked_env_path(target):
            raise ValueError("Access denied: Direct access to .env files is blocked.")
        if not target.exists() or not target.is_file():
            return f"Error: File '{file_path}' not found."

        raw_bytes = target.read_bytes()
        if b"\x00" in raw_bytes[:1024]:
            return f"Error: '{file_path}' appears to be a binary file and cannot be read as text."

        text = raw_bytes.decode("utf-8")
        return _truncate(text)
    except UnicodeDecodeError:
        return f"Error: '{file_path}' is not valid UTF-8 text."
    except Exception as e:
        return f"Error reading file '{file_path}': {e}"


def write_file(file_path: str, content: str) -> str:
    """Creates or overwrites a file inside the workspace after saving a Git checkpoint."""
    try:
        target = _safe_path(file_path)
        if _is_blocked_env_path(target):
            raise ValueError("Access denied: Direct access to .env files is blocked.")
        role = _get_current_role()
        if role:
            check_write_permission(role, file_path, operation="write")
        checkpoint_workspace(f"before write_file({file_path})")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        checkpoint_workspace(f"after write_file({file_path})")
        return f"Successfully wrote {len(content)} chars to '{file_path}'."
    except Exception as e:
        return f"Error writing file '{file_path}': {e}"


def edit_file(file_path: str, old_str: str, new_str: str) -> str:
    """Replaces an exact unique substring in an existing workspace file and returns a unified diff."""
    try:
        target = _safe_path(file_path)
        if _is_blocked_env_path(target):
            raise ValueError("Access denied: Direct access to .env files is blocked.")
        role = _get_current_role()
        if role:
            check_write_permission(role, file_path, operation="write")
        if not target.exists() or not target.is_file():
            return f"Error: File '{file_path}' not found."

        content = target.read_text(encoding="utf-8")
        occurrences = content.count(old_str)
        if occurrences == 0:
            return f"Error: `old_str` not found in '{file_path}'. Read the file first to verify exact text."
        if occurrences > 1:
            return f"Error: `old_str` matched {occurrences} times in '{file_path}'. Provide more surrounding context so the match is unique."

        checkpoint_workspace(f"before edit_file({file_path})")
        updated = content.replace(old_str, new_str, 1)
        target.write_text(updated, encoding="utf-8")
        checkpoint_workspace(f"after edit_file({file_path})")

        diff = "\n".join(
            difflib.unified_diff(
                content.splitlines(),
                updated.splitlines(),
                fromfile=f"a/{file_path}",
                tofile=f"b/{file_path}",
                lineterm="",
            )
        )
        return _truncate(f"Successfully edited '{file_path}' (1 replacement made).\n\nDiff:\n{diff}")
    except Exception as e:
        return f"Error editing file '{file_path}': {e}"


def grep_search(pattern: str, directory: str = ".") -> str:
    """Searches for a regex or text pattern across text files in the workspace."""
    try:
        target = _safe_path(directory)
        regex = re.compile(pattern)
        matches = []

        for root, dirs, files in os.walk(target):
            dirs[:] = [d for d in dirs if d not in {"__pycache__", ".git", ".pytest_cache"}]
            for fname in sorted(files):
                if _is_env_name(fname):
                    continue
                fpath = Path(root) / fname
                try:
                    lines = fpath.read_text(encoding="utf-8").splitlines()
                except Exception:
                    continue
                rel_path = fpath.relative_to(WORKSPACE_DIR).as_posix()
                for line_no, line in enumerate(lines, start=1):
                    if regex.search(line):
                        matches.append(f"{rel_path}:{line_no}: {line.strip()}")
                        if len(matches) >= 100:
                            break
            if len(matches) >= 100:
                break

        return _truncate("\n".join(matches)) if matches else f"No matches found for '{pattern}'."
    except re.error as e:
        return f"Invalid regex pattern: {e}"
    except Exception as e:
        return f"Error searching files: {e}"


def todo_write(tasks: list[str] | None = None, completed: list[str] | None = None, quiet: bool = False) -> str:
    """Updates and displays the agent's step-by-step execution plan in the terminal."""
    global _CURRENT_PLAN
    if tasks:
        _CURRENT_PLAN = tasks
    active_tasks = _CURRENT_PLAN
    completed_set = set(completed or [])
    lines = []
    for task in active_tasks:
        mark = "[x]" if task in completed_set else "[ ]"
        lines.append(f"{mark} {task}")
    plan_text = "\n".join(lines) if lines else "No tasks listed."
    if not quiet:
        console.print(Panel(plan_text, title="📋 Agent Plan", border_style="cyan"))
    return f"Plan updated ({len(completed_set)}/{len(active_tasks)} completed)."


def run_command(command: str, auto_approve: bool = False) -> str:
    """Runs a shell command inside WORKSPACE_DIR with denylist filtering and HITL approval."""
    for blocked in COMMAND_DENYLIST:
        if re.search(blocked, command, flags=re.IGNORECASE):
            return f"Security Error: Command blocked by denylist policy (matched `{blocked}`)."

    if not auto_approve:
        print(f"\n⚠️  [HIGH RISK] Agent wants to run command: {command}")
        approval = input("Allow execution? [y/n]: ").strip().lower()
        if approval != "y":
            return "Command cancelled by user."

    try:
        result = subprocess.run(
            command,
            shell=True,
            cwd=str(WORKSPACE_DIR),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
            env=_make_safe_env(),
        )
        output = f"Exit Code: {result.returncode}\n"
        if result.stdout:
            output += f"STDOUT:\n{result.stdout}\n"
        if result.stderr:
            output += f"STDERR:\n{result.stderr}\n"
        return _truncate(output)
    except subprocess.TimeoutExpired:
        return "Error: Command timed out after 60 seconds."
    except Exception as e:
        return f"Error running command: {e}"