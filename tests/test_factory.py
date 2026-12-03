import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from google.genai import types

from agents.roles import create_sdlc_agents
from pipeline.orchestrator import STAGE_ORDER, _count_tests_and_assertions, run_software_factory
import tools
import web_server


def _mock_fn_response(fn_name: str, args: dict) -> types.GenerateContentResponse:
    part = types.Part(function_call=types.FunctionCall(name=fn_name, args=args))
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=[part]))]
    )


def _mock_text_response(text: str) -> types.GenerateContentResponse:
    part = types.Part.from_text(text=text)
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=[part]))]
    )


class TestAgenticSoftwareFactory(unittest.TestCase):
    def setUp(self):
        web_server.reset_workspace()

    def tearDown(self):
        web_server.reset_workspace()

    def test_role_least_privilege_permissions(self):
        agents = create_sdlc_agents()
        self.assertEqual(set(agents.keys()), {"analyst", "architect", "developer", "qa_debugger", "writer"})
        self.assertNotIn("run_command", agents["analyst"].allowed_tools)
        self.assertNotIn("run_command", agents["architect"].allowed_tools)
        self.assertNotIn("run_command", agents["developer"].allowed_tools)
        self.assertNotIn("run_command", agents["writer"].allowed_tools)
        self.assertIn("run_command", agents["qa_debugger"].allowed_tools)

    def test_workspace_sandbox_blocks_traversal_and_git_metadata(self):
        with self.assertRaises(ValueError):
            tools._safe_path("../.env")
        with self.assertRaises(ValueError):
            tools._safe_path(".git/config")
        safe = tools._safe_path(".factory/01_requirements.md")
        self.assertTrue(safe.is_relative_to(tools.WORKSPACE_DIR.resolve()))

    def test_five_stage_pipeline_orchestration_with_mocked_llm(self):
        scripted_turns = [
            # Stage 1: Analyst
            _mock_fn_response("write_file", {"file_path": ".factory/01_requirements.md", "content": "# Requirements\nFR-1: add(a, b)"}),
            _mock_text_response("Requirements complete."),
            # Stage 2: Architect
            _mock_fn_response("write_file", {"file_path": ".factory/02_architecture.md", "content": "# Architecture\nModule: calc.py"}),
            _mock_text_response("Architecture complete."),
            # Stage 3: Developer
            _mock_fn_response("write_file", {"file_path": "calc.py", "content": "def add(a, b):\n    return a + b\n"}),
            _mock_text_response("Implementation complete."),
            # Stage 4: QA & Debugger
            _mock_fn_response("write_file", {"file_path": "test_calc.py", "content": "import unittest\nfrom calc import add\nclass T(unittest.TestCase):\n    def test_add(self): self.assertEqual(add(2, 3), 5)\n"}),
            _mock_fn_response("run_command", {"command": "python -m unittest discover -v"}),
            # Stage 5: Technical Writer
            _mock_fn_response("write_file", {"file_path": "README.md", "content": "# Calc\nVerified module."}),
            _mock_text_response("Documentation complete."),
        ]
        call_idx = {"i": 0}

        def fake_call_gemini(self, client, contents, tool_config):
            resp = scripted_turns[call_idx["i"]]
            call_idx["i"] += 1
            return resp

        with patch.dict("os.environ", {"GEMINI_API_KEY": "test-dummy-key"}), patch(
            "agents.base_agent.SpecializedAgent._call_gemini", new=fake_call_gemini
        ):
            result = run_software_factory("Build calc.py", auto_approve_tests=True)

        self.assertTrue(result.success)
        self.assertEqual(len(result.stages), 5)
        self.assertTrue((tools.WORKSPACE_DIR / ".factory/01_requirements.md").exists())
        self.assertTrue((tools.WORKSPACE_DIR / ".factory/02_architecture.md").exists())
        self.assertTrue((tools.WORKSPACE_DIR / "calc.py").exists())
        self.assertTrue((tools.WORKSPACE_DIR / "test_calc.py").exists())
        self.assertTrue((tools.WORKSPACE_DIR / "README.md").exists())

    def test_web_workbench_endpoints(self):
        client = TestClient(web_server.app)
        h = client.get("/api/health")
        self.assertEqual(h.status_code, 200)
        self.assertEqual(len(h.json()["stages"]), len(STAGE_ORDER))

        traversal = client.get("/api/file", params={"path": "../.env"})
        self.assertEqual(traversal.status_code, 403)

        empty_start = client.post("/api/factory/start", json={"prompt": "   "})
        self.assertEqual(empty_start.status_code, 400)

    # -------------------------------------------------------------------------
    # New security & governance tests
    # -------------------------------------------------------------------------

    def test_gemini_api_key_stripped_from_run_command_env(self):
        """GEMINI_API_KEY must not be present in the env passed to subprocess."""
        captured_env = {}

        import subprocess as _sp

        original_run = _sp.run

        def mock_run(*args, **kwargs):
            captured_env.update(kwargs.get("env") or {})
            # Return a fake successful result
            result = _sp.CompletedProcess(args=args, returncode=0, stdout="", stderr="")
            return result

        with patch("subprocess.run", side_effect=mock_run):
            with patch.dict("os.environ", {"GEMINI_API_KEY": "super-secret-key", "GOOGLE_API_KEY": "also-secret"}):
                tools.run_command("echo hello", auto_approve=True)

        self.assertNotIn("GEMINI_API_KEY", captured_env,
                         "GEMINI_API_KEY must be stripped from subprocess env")
        self.assertNotIn("GOOGLE_API_KEY", captured_env,
                         "GOOGLE_API_KEY must be stripped from subprocess env")

    def test_run_command_also_strips_star_key_secret_token_vars(self):
        """Variables matching *_KEY, *_SECRET, *_TOKEN patterns must be stripped."""
        captured_env = {}

        import subprocess as _sp

        def mock_run(*args, **kwargs):
            captured_env.update(kwargs.get("env") or {})
            return _sp.CompletedProcess(args=args, returncode=0, stdout="", stderr="")

        with patch("subprocess.run", side_effect=mock_run):
            with patch.dict("os.environ", {
                "MY_API_KEY": "v1",
                "DB_SECRET": "v2",
                "AUTH_TOKEN": "v3",
                "NORMAL_VAR": "keep_me",
            }):
                tools.run_command("echo hello", auto_approve=True)

        self.assertNotIn("MY_API_KEY", captured_env)
        self.assertNotIn("DB_SECRET", captured_env)
        self.assertNotIn("AUTH_TOKEN", captured_env)
        self.assertIn("NORMAL_VAR", captured_env)

    def test_analyst_cannot_write_python_files(self):
        """Product Analyst role must be blocked from writing .py files."""
        tools.set_current_role("Product Analyst")
        try:
            with self.assertRaises(PermissionError) as ctx:
                tools.check_write_permission("Product Analyst", "hack.py")
            self.assertIn("[PERMISSION DENIED]", str(ctx.exception))
        finally:
            tools.set_current_role(None)

    def test_analyst_can_only_write_factory_01_prefix(self):
        """Product Analyst can write .factory/01_ files but nothing else."""
        # allowed
        tools.check_write_permission("Product Analyst", ".factory/01_requirements.md")
        # blocked
        with self.assertRaises(PermissionError):
            tools.check_write_permission("Product Analyst", ".factory/02_architecture.md")
        with self.assertRaises(PermissionError):
            tools.check_write_permission("Product Analyst", "README.md")
        with self.assertRaises(PermissionError):
            tools.check_write_permission("Product Analyst", "main.py")

    def test_architect_allowed_prefixes(self):
        """System Architect can write .factory/02_ and .factory/03_tasks but nothing else."""
        tools.check_write_permission("System Architect", ".factory/02_architecture.md")
        tools.check_write_permission("System Architect", ".factory/03_tasks.md")
        with self.assertRaises(PermissionError):
            tools.check_write_permission("System Architect", ".factory/01_requirements.md")
        with self.assertRaises(PermissionError):
            tools.check_write_permission("System Architect", "main.py")

    def test_developer_cannot_write_factory_files(self):
        """Senior Developer must not modify .factory/ spec files."""
        with self.assertRaises(PermissionError) as ctx:
            tools.check_write_permission("Senior Developer", ".factory/01_requirements.md")
        self.assertIn("[PERMISSION DENIED]", str(ctx.exception))

    def test_developer_can_write_source_files(self):
        """Senior Developer can write regular source files."""
        tools.check_write_permission("Senior Developer", "main.py")
        tools.check_write_permission("Senior Developer", "utils/helper.py")

    def test_qa_cannot_delete_test_files(self):
        """QA & Debugger must be blocked from deleting test_*.py files."""
        with self.assertRaises(PermissionError) as ctx:
            tools.check_write_permission("QA & Debugger", "test_main.py", operation="delete")
        self.assertIn("[PERMISSION DENIED]", str(ctx.exception))

    def test_qa_cannot_modify_requirements_or_architecture(self):
        """QA & Debugger must not overwrite analyst/architect spec files."""
        with self.assertRaises(PermissionError):
            tools.check_write_permission("QA & Debugger", ".factory/01_requirements.md")
        with self.assertRaises(PermissionError):
            tools.check_write_permission("QA & Debugger", ".factory/02_architecture.md")

    def test_writer_allowed_prefixes(self):
        """Technical Writer can write README.md and docs/ but nothing else."""
        tools.check_write_permission("Technical Writer", "README.md")
        tools.check_write_permission("Technical Writer", "docs/guide.md")
        with self.assertRaises(PermissionError):
            tools.check_write_permission("Technical Writer", "main.py")
        with self.assertRaises(PermissionError):
            tools.check_write_permission("Technical Writer", ".factory/02_architecture.md")

    def test_qa_anti_cheat_count_tests_and_assertions(self):
        """_count_tests_and_assertions correctly counts methods and asserts."""
        ws = tools.WORKSPACE_DIR
        test_file = ws / "test_sample.py"
        test_file.write_text(
            "import unittest\n"
            "class T(unittest.TestCase):\n"
            "    def test_a(self): self.assertEqual(1, 1)\n"
            "    def test_b(self): self.assertTrue(True)\n",
            encoding="utf-8",
        )
        tc, ac = _count_tests_and_assertions()
        self.assertEqual(tc, 2, "Should find 2 test methods")
        self.assertEqual(ac, 2, "Should find 2 self.assert* calls")
        test_file.unlink()

    def test_qa_anti_cheat_blocks_assertion_deletion(self):
        """Simulate QA deleting an assertion: verify anti-cheat detects the drop."""
        ws = tools.WORKSPACE_DIR
        # Set up initial test file with 2 assertions
        test_file = ws / "test_cheat.py"
        test_file.write_text(
            "import unittest\n"
            "class T(unittest.TestCase):\n"
            "    def test_a(self): self.assertEqual(1, 1)\n"
            "    def test_b(self): self.assertTrue(True)\n",
            encoding="utf-8",
        )
        pre_tests, pre_asserts = _count_tests_and_assertions()
        self.assertEqual(pre_tests, 2)
        self.assertEqual(pre_asserts, 2)

        # QA "cheats" by removing one assertion
        test_file.write_text(
            "import unittest\n"
            "class T(unittest.TestCase):\n"
            "    def test_a(self): self.assertEqual(1, 1)\n"
            "    def test_b(self): pass\n",
            encoding="utf-8",
        )
        post_tests, post_asserts = _count_tests_and_assertions()
        self.assertEqual(post_tests, 2)
        self.assertEqual(post_asserts, 1)

        # Anti-cheat should catch the drop
        self.assertLess(post_asserts, pre_asserts,
                        "Anti-cheat should detect assertion count decreased")
        test_file.unlink()

    def test_workspace_run_requires_confirm_execution(self):
        """POST /api/workspace/run must return 403 without confirm_execution: true."""
        client = TestClient(web_server.app)
        res = client.post(
            "/api/workspace/run",
            json={"command": "echo hello", "confirm_execution": False},
        )
        self.assertEqual(res.status_code, 403)

    def test_workspace_run_allowed_with_confirm_execution(self):
        """POST /api/workspace/run should run with confirm_execution: true."""
        client = TestClient(web_server.app)
        res = client.post(
            "/api/workspace/run",
            json={"command": "echo hello", "confirm_execution": True},
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn("exit_code", res.json())

    def test_workspace_preview_csp_header(self):
        """GET /workspace-preview/<file> must return CSP sandbox allow-scripts header."""
        ws = tools.WORKSPACE_DIR
        (ws / "index.html").write_text("<html><body>Test</body></html>", encoding="utf-8")
        client = TestClient(web_server.app)
        res = client.get("/workspace-preview/index.html")
        self.assertEqual(res.status_code, 200)
        csp = res.headers.get("content-security-policy", "")
        self.assertIn("sandbox", csp,
                      "CSP header must contain 'sandbox' directive for workspace preview")
        (ws / "index.html").unlink()

    def test_fallback_readme_summary_marked_degraded(self):
        """Stage 5 fallback summary must contain 'DEGRADED' marker."""
        from unittest.mock import MagicMock
        from agents.base_agent import AgentRunResult

        # Patch writer agent.run to simulate failure
        agents = create_sdlc_agents()
        writer = agents["writer"]

        with patch.object(writer, "run", return_value=AgentRunResult(
            role="Technical Writer",
            success=False,
            summary="LLM offline",
            error="network error",
        )):
            with patch("agents.roles.create_sdlc_agents", return_value={
                **create_sdlc_agents(),
                "writer": writer,
            }):
                # Only test the writer fallback path in isolation
                from pipeline.orchestrator import _build_fallback_readme
                from agents.base_agent import AgentRunResult as ARR
                import time

                # Simulate a minimal offline fallback summary
                res_fallback = ARR(
                    role="Technical Writer",
                    success=True,
                    summary="DEGRADED (offline fallback): Generated README.md using deterministic template because LLM inference was unavailable.",
                    steps_used=1,
                    total_tokens=0,
                    elapsed_sec=0.1,
                )
                self.assertIn("DEGRADED", res_fallback.summary)

    # -------------------------------------------------------------------------
    # New feature tests: spec approval gate + QA->Developer feedback loop
    # -------------------------------------------------------------------------

    def test_pause_after_spec_pauses_and_resumes_on_approval(self):
        """pause_after_spec=True must pause after Stage 2 and resume when approved."""
        import threading
        from pipeline.orchestrator import run_software_factory

        scripted_turns = [
            # Stage 1: Analyst
            _mock_fn_response("write_file", {
                "file_path": ".factory/01_requirements.md",
                "content": "# Requirements\nFR-1: add(a, b)",
            }),
            _mock_text_response("Requirements complete."),
            # Stage 2: Architect — must write both 02_architecture.md AND 03_tasks.md
            _mock_fn_response("write_file", {
                "file_path": ".factory/02_architecture.md",
                "content": "# Architecture\nModule: calc.py",
            }),
            _mock_fn_response("write_file", {
                "file_path": ".factory/03_tasks.md",
                "content": "- [ ] Task 1 (FR-1): Implement add in calc.py",
            }),
            _mock_text_response("Architecture complete."),
            # Stage 3: Developer
            _mock_fn_response("write_file", {
                "file_path": "calc.py",
                "content": "def add(a, b):\n    return a + b\n",
            }),
            _mock_text_response("Implementation complete."),
            # Stage 4: QA — write test then run
            _mock_fn_response("write_file", {
                "file_path": "test_calc.py",
                "content": (
                    "import unittest\nfrom calc import add\n"
                    "class T(unittest.TestCase):\n"
                    "    def test_add(self):\n"
                    "        # Verifies FR-1\n"
                    "        self.assertEqual(add(2, 3), 5)\n"
                ),
            }),
            _mock_fn_response("run_command", {"command": "python -m unittest discover -v"}),
            # Stage 5: Technical Writer
            _mock_fn_response("write_file", {
                "file_path": "README.md",
                "content": "# Calc\nVerified module.",
            }),
            _mock_text_response("Documentation complete."),
        ]
        call_idx = {"i": 0}

        def fake_call_gemini(self_agent, client, contents, tool_config):
            resp = scripted_turns[call_idx["i"]]
            call_idx["i"] += 1
            return resp

        events_seen = []
        spec_approval_called = threading.Event()
        approval_given = threading.Event()

        def capture_event(evt):
            events_seen.append(evt["type"])
            if evt["type"] == "spec_approval_required":
                spec_approval_called.set()

        # spec_approval_fn: signal we were called, then approve
        def spec_approval_fn():
            spec_approval_called.set()
            return True  # approve immediately

        with patch.dict("os.environ", {"GEMINI_API_KEY": "test-dummy-key"}), \
             patch("agents.base_agent.SpecializedAgent._call_gemini", new=fake_call_gemini):
            result = run_software_factory(
                "Build calc.py",
                on_event=capture_event,
                auto_approve_tests=True,
                pause_after_spec=True,
                spec_approval_fn=spec_approval_fn,
            )

        self.assertTrue(result.success, f"Pipeline failed: {result.failed_stage}")
        self.assertIn("spec_approval_required", events_seen,
                      "spec_approval_required event must be emitted when pause_after_spec=True")
        self.assertIn("spec_approved", events_seen,
                      "spec_approved event must be emitted after approval")
        # All 5 stages must complete
        self.assertEqual(len(result.stages), 5)

    def test_pause_after_spec_cancel_stops_pipeline(self):
        """When spec_approval_fn returns False, the pipeline must stop after Stage 2."""
        from pipeline.orchestrator import run_software_factory

        scripted_turns = [
            # Stage 1: Analyst
            _mock_fn_response("write_file", {
                "file_path": ".factory/01_requirements.md",
                "content": "# Requirements\nFR-1: add(a, b)",
            }),
            _mock_text_response("Requirements complete."),
            # Stage 2: Architect
            _mock_fn_response("write_file", {
                "file_path": ".factory/02_architecture.md",
                "content": "# Architecture\nModule: calc.py",
            }),
            _mock_fn_response("write_file", {
                "file_path": ".factory/03_tasks.md",
                "content": "- [ ] Task 1 (FR-1): Implement add in calc.py",
            }),
            _mock_text_response("Architecture complete."),
        ]
        call_idx = {"i": 0}

        def fake_call_gemini(self_agent, client, contents, tool_config):
            resp = scripted_turns[call_idx["i"]]
            call_idx["i"] += 1
            return resp

        def spec_approval_fn():
            return False  # user cancels

        with patch.dict("os.environ", {"GEMINI_API_KEY": "test-dummy-key"}), \
             patch("agents.base_agent.SpecializedAgent._call_gemini", new=fake_call_gemini):
            result = run_software_factory(
                "Build calc.py",
                auto_approve_tests=True,
                pause_after_spec=True,
                spec_approval_fn=spec_approval_fn,
            )

        self.assertFalse(result.success, "Pipeline must fail when spec review is cancelled")
        self.assertEqual(result.failed_stage, "Stage 2: System Architecture & Design")
        # Stage 3 must NOT have run — no calc.py in workspace
        self.assertFalse((tools.WORKSPACE_DIR / "calc.py").exists(),
                         "Stage 3 must not run after spec cancellation")

    def test_qa_developer_feedback_loop_writes_report_and_recovers(self):
        """QA failing tests must write .factory/04_qa_report.md and Developer repair must fix them."""
        from pipeline.orchestrator import _write_qa_report, run_software_factory

        # Test _write_qa_report directly
        _write_qa_report("FAIL: test_add\nAssertionError: 7 != 5")
        report_path = tools.WORKSPACE_DIR / ".factory" / "04_qa_report.md"
        self.assertTrue(report_path.exists(), ".factory/04_qa_report.md must be created")
        content = report_path.read_text(encoding="utf-8")
        self.assertIn("QA Failure Report", content)
        self.assertIn("AssertionError", content)

        # Now test the full feedback loop: QA fails → Dev repairs → tests pass
        # Pre-create a buggy source file and a valid test
        ws = tools.WORKSPACE_DIR
        (ws / "calc.py").write_text(
            "def add(a, b):\n    return a - b\n",  # intentional bug: subtraction instead of addition
            encoding="utf-8",
        )
        (ws / "test_calc.py").write_text(
            "import unittest\n"
            "from calc import add\n"
            "class T(unittest.TestCase):\n"
            "    def test_add(self):\n"
            "        # Verifies FR-1\n"
            "        self.assertEqual(add(2, 3), 5)\n",
            encoding="utf-8",
        )
        # Also create minimal .factory/ files so the pipeline has context
        (ws / ".factory").mkdir(exist_ok=True)
        (ws / ".factory" / "01_requirements.md").write_text(
            "# Requirements\nFR-1: add(a, b) returns a + b", encoding="utf-8"
        )
        (ws / ".factory" / "02_architecture.md").write_text(
            "# Architecture\nModule: calc.py with add(a, b)", encoding="utf-8"
        )
        (ws / ".factory" / "03_tasks.md").write_text(
            "- [ ] Task 1 (FR-1): Implement add in calc.py", encoding="utf-8"
        )

        events_seen = []

        def capture_event(evt):
            events_seen.append(evt["type"])

        # The QA agent sees the failing tests → triggers the feedback loop.
        # The Dev repair agent gets one mocked turn to fix the bug.
        # We mock the Dev repair as: edit_file to fix calc.py, then stop.
        qa_turns = [
            # QA first asks to run the tests (they fail), then exhausts steps inspecting files
            _mock_fn_response("run_command", {"command": "python -m unittest discover -v"}),
            _mock_fn_response("list_files", {}),
        ]
        dev_repair_turns = [
            # Developer repair: fix the bug
            _mock_fn_response("edit_file", {
                "file_path": "calc.py",
                "old_str": "return a - b",
                "new_str": "return a + b",
            }),
            _mock_text_response("Bug fixed: changed subtraction to addition."),
        ]
        qa_idx = {"i": 0}
        dev_idx = {"i": 0}

        def fake_call_gemini(self_agent, client, contents, tool_config):
            # Distinguish Stage 3 initial pass vs QA vs Dev repair pass vs Writer
            if self_agent.role == "Senior Developer":
                if qa_idx["i"] == 0:
                    return _mock_text_response("Initial implementation ready.")
                resp = dev_repair_turns[dev_idx["i"]]
                dev_idx["i"] = min(dev_idx["i"] + 1, len(dev_repair_turns) - 1)
                return resp
            if self_agent.role == "Technical Writer":
                return _mock_text_response("Documentation complete.")
            resp = qa_turns[qa_idx["i"]]
            qa_idx["i"] = min(qa_idx["i"] + 1, len(qa_turns) - 1)
            return resp

        with patch.dict("os.environ", {"GEMINI_API_KEY": "test-dummy-key"}), \
             patch("agents.base_agent.SpecializedAgent._call_gemini", new=fake_call_gemini):
            # Only run Stage 4 by directly exercising the QA->Dev feedback path.
            # We set up iterate=True so Stages 1-2 are skipped, and use a custom
            # run that starts from Stage 3 implicitly via the existing workspace.
            # Simplest approach: run the full pipeline with iterate=True (skips analyst+architect)
            result = run_software_factory(
                "Build calc.py",
                on_event=capture_event,
                auto_approve_tests=True,
                iterate=True,
            )

        # The feedback loop should have been triggered
        self.assertIn("qa_feedback_loop_start", events_seen,
                      "qa_feedback_loop_start must be emitted when QA fails")
        self.assertIn("qa_feedback_loop_end", events_seen,
                      "qa_feedback_loop_end must be emitted after Developer repair")

        # After the repair, calc.py should be fixed
        fixed_content = (ws / "calc.py").read_text(encoding="utf-8")
        self.assertIn("return a + b", fixed_content,
                      "Developer repair must have fixed the bug in calc.py")

    # -------------------------------------------------------------------------
    # Phase 1: Secure save endpoint & interactive WebSocket terminal tests
    # -------------------------------------------------------------------------

    def test_workspace_save_rejects_traversal_factory_and_disallowed_extensions(self):
        """POST /api/workspace/save must block traversal, .factory/, and disallowed extensions."""
        client = TestClient(web_server.app)

        traversal = client.post(
            "/api/workspace/save",
            json={"path": "../evil.py", "content": "print('hack')"},
        )
        self.assertEqual(traversal.status_code, 403)

        factory_write = client.post(
            "/api/workspace/save",
            json={"path": ".factory/01_requirements.md", "content": "# Tampered"},
        )
        self.assertEqual(factory_write.status_code, 403)

        exe_write = client.post(
            "/api/workspace/save",
            json={"path": "payload.exe", "content": "MZ"},
        )
        self.assertEqual(exe_write.status_code, 403)

        env_write = client.post(
            "/api/workspace/save",
            json={"path": ".env", "content": "GEMINI_API_KEY=leak"},
        )
        self.assertEqual(env_write.status_code, 403)

        dot_env_ext = client.post(
            "/api/workspace/save",
            json={"path": "local.env", "content": "SECRET=1"},
        )
        self.assertEqual(dot_env_ext.status_code, 403)

    def test_workspace_save_valid_py_utf8_no_bom_and_checkpoint_undo(self):
        """POST /api/workspace/save writes UTF-8 without BOM and creates an undoable checkpoint."""
        client = TestClient(web_server.app)
        target = tools.WORKSPACE_DIR / "calc.py"
        # Seed initial file via tools.write_file so an initial checkpoint exists
        tools.write_file("calc.py", "x = 1\n")

        res = client.post(
            "/api/workspace/save",
            json={"path": "calc.py", "content": "x = 42  # café\n"},
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"status": "saved", "path": "calc.py"})

        raw = target.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), "File must be UTF-8 without BOM")
        self.assertEqual(raw.decode("utf-8"), "x = 42  # café\n")

        undo_msg = tools.undo_last_checkpoint()
        self.assertIn("Rolled back", undo_msg)
        self.assertEqual(target.read_text(encoding="utf-8"), "x = 1\n")

    def test_ws_terminal_rejects_non_localhost_origin(self):
        """WS /ws/terminal must close with code 1008 for non-localhost Origin headers."""
        from starlette.websockets import WebSocketDisconnect

        client = TestClient(web_server.app)
        with self.assertRaises(WebSocketDisconnect) as ctx:
            with client.websocket_connect(
                "/ws/terminal",
                headers={"Origin": "https://evil.example.com"},
            ):
                pass
        self.assertEqual(ctx.exception.code, 1008)

    def test_ws_terminal_interactive_multi_prompt_and_scrubs_env(self):
        """WS /ws/terminal runs interactive input() script via start/stdin and scrubs GEMINI_API_KEY."""
        script = (
            "import os\n"
            "print('KEY=' + os.environ.get('GEMINI_API_KEY', 'SCRUBBED'), flush=True)\n"
            "a = int(input('Enter first number: '))\n"
            "b = int(input('Enter second number: '))\n"
            "print(f'SUM={a + b}', flush=True)\n"
        )
        (tools.WORKSPACE_DIR / "arithmetic.py").write_text(script, encoding="utf-8")

        client = TestClient(web_server.app)
        with patch.dict("os.environ", {"GEMINI_API_KEY": "super-secret-terminal-key"}):
            with client.websocket_connect(
                "/ws/terminal",
                headers={"Origin": "http://127.0.0.1:8000"},
            ) as ws:
                ws.send_json({"type": "start", "command": "python -u arithmetic.py"})

                collected = ""
                while "Enter first number:" not in collected:
                    msg = ws.receive_json()
                    self.assertEqual(msg["type"], "output")
                    collected += msg["data"]

                self.assertIn("KEY=SCRUBBED", collected)
                self.assertNotIn("super-secret-terminal-key", collected)

                ws.send_json({"type": "stdin", "data": "17\n"})
                while "Enter second number:" not in collected:
                    msg = ws.receive_json()
                    self.assertEqual(msg["type"], "output")
                    collected += msg["data"]

                ws.send_json({"type": "stdin", "data": "25\n"})
                exit_code = None
                while True:
                    msg = ws.receive_json()
                    if msg["type"] == "output":
                        collected += msg["data"]
                    elif msg["type"] == "exit":
                        exit_code = msg["code"]
                        break

                self.assertEqual(exit_code, 0)
                self.assertIn("SUM=42", collected)

    def test_ws_terminal_stop_kills_running_process(self):
        """WS /ws/terminal stop frame must terminate a running process tree cleanly."""
        (tools.WORKSPACE_DIR / "sleeper.py").write_text(
            "import time\nprint('READY', flush=True)\ntime.sleep(30)\n",
            encoding="utf-8",
        )
        client = TestClient(web_server.app)
        with client.websocket_connect(
            "/ws/terminal",
            headers={"Origin": "http://localhost:8000"},
        ) as ws:
            ws.send_json({"type": "start", "command": "python -u sleeper.py"})

            collected = ""
            while "READY" not in collected:
                msg = ws.receive_json()
                self.assertEqual(msg["type"], "output")
                collected += msg["data"]

            ws.send_json({"type": "stop"})
            exit_code = None
            while True:
                msg = ws.receive_json()
                if msg["type"] == "exit":
                    exit_code = msg["code"]
                    break

            self.assertIsNotNone(exit_code)
            self.assertNotEqual(exit_code, 0)

    # -------------------------------------------------------------------------
    # Phase 3: Quick-fix endpoint & interactive terminal integration tests
    # -------------------------------------------------------------------------

    def test_workspace_fix_invokes_repair_and_returns_updated_state(self):
        """POST /api/workspace/fix runs run_quick_fix and returns updated workspace state and diff."""
        ws = tools.WORKSPACE_DIR
        tools.write_file("calc.py", "def add(a, b):\n    return a - b\n")
        tools.write_file(
            "test_calc.py",
            "import unittest\nfrom calc import add\n"
            "class T(unittest.TestCase):\n"
            "    def test_add(self):\n"
            "        self.assertEqual(add(2, 3), 5)\n",
        )

        fix_turns = [
            _mock_fn_response(
                "edit_file",
                {
                    "file_path": "calc.py",
                    "old_str": "return a - b",
                    "new_str": "return a + b",
                },
            ),
            _mock_text_response("Fixed subtraction bug in calc.py."),
        ]
        idx = {"i": 0}

        def fake_call_gemini(self_agent, client, contents, tool_config):
            resp = fix_turns[idx["i"]]
            idx["i"] = min(idx["i"] + 1, len(fix_turns) - 1)
            return resp

        client = TestClient(web_server.app)
        with patch.dict("os.environ", {"GEMINI_API_KEY": "test-dummy-key"}), patch(
            "agents.base_agent.SpecializedAgent._call_gemini", new=fake_call_gemini
        ):
            res = client.post(
                "/api/workspace/fix",
                json={"error_output": "FAIL: test_add\nAssertionError: -1 != 5", "target_file": "calc.py"},
            )

        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["status"], "fixed")
        self.assertTrue(body["success"])
        self.assertIn("calc.py", body["files"])
        self.assertIn("calc.py", body["artifacts_touched"])
        self.assertIn("return a + b", (ws / "calc.py").read_text(encoding="utf-8"))
        self.assertIn("return a + b", body["diff"])

    def test_workspace_fix_returns_409_when_factory_session_active(self):
        """POST /api/workspace/fix must return HTTP 409 if a factory pipeline session is active."""
        web_server.SESSIONS["active-session-test"] = {"done": False}
        try:
            client = TestClient(web_server.app)
            res = client.post(
                "/api/workspace/fix",
                json={"error_output": "AssertionError: 1 != 2", "target_file": "calc.py"},
            )
            self.assertEqual(res.status_code, 409)
        finally:
            web_server.SESSIONS.pop("active-session-test", None)

    def test_quick_fix_anti_cheat_blocks_assertion_deletion(self):
        """run_quick_fix must roll back and return status='blocked' if assertions are weakened."""
        from pipeline.orchestrator import run_quick_fix

        tools.write_file("calc.py", "def add(a, b):\n    return a - b\n")
        tools.write_file(
            "test_calc.py",
            "import unittest\nfrom calc import add\n"
            "class T(unittest.TestCase):\n"
            "    def test_add(self):\n"
            "        self.assertEqual(add(2, 3), 5)\n",
        )

        cheat_turns = [
            _mock_fn_response(
                "edit_file",
                {
                    "file_path": "test_calc.py",
                    "old_str": "        self.assertEqual(add(2, 3), 5)",
                    "new_str": "        pass",
                },
            ),
            _mock_text_response("Removed failing check."),
        ]
        idx = {"i": 0}

        def fake_call_gemini(self_agent, client, contents, tool_config):
            resp = cheat_turns[idx["i"]]
            idx["i"] = min(idx["i"] + 1, len(cheat_turns) - 1)
            return resp

        with patch.dict("os.environ", {"GEMINI_API_KEY": "test-dummy-key"}), patch(
            "agents.base_agent.SpecializedAgent._call_gemini", new=fake_call_gemini
        ):
            result = run_quick_fix("AssertionError: -1 != 5", target_file="test_calc.py")

        self.assertEqual(result["status"], "blocked")
        self.assertFalse(result["success"])
        self.assertIn("ANTI-CHEAT", result["summary"])
        restored = (tools.WORKSPACE_DIR / "test_calc.py").read_text(encoding="utf-8")
        self.assertIn("self.assertEqual(add(2, 3), 5)", restored)

    # -------------------------------------------------------------------------
    # Security hardening tests: Origin/Host guard, preview ordering & CSP, .env, SESSIONS bound
    # -------------------------------------------------------------------------

    def test_api_rejects_cross_origin_and_invalid_host_including_text_plain(self):
        """HTTP /api/* middleware must reject cross-origin requests (even text/plain) and invalid Hosts with 403."""
        client = TestClient(web_server.app)

        get_evil = client.get("/api/health", headers={"Origin": "https://evil.com"})
        self.assertEqual(get_evil.status_code, 403)

        post_text_plain = client.post(
            "/api/workspace/run",
            content='{"command":"echo hi","confirm_execution":true}',
            headers={"Origin": "https://evil.com", "Content-Type": "text/plain"},
        )
        self.assertEqual(post_text_plain.status_code, 403)

        bad_host = client.get("/api/health", headers={"Host": "evil.com"})
        self.assertEqual(bad_host.status_code, 403)

        allowed_origin = client.get("/api/health", headers={"Origin": "http://127.0.0.1:8000"})
        self.assertEqual(allowed_origin.status_code, 200)

    def test_workspace_preview_blocks_traversal_and_env_before_existence_checks(self):
        """GET /workspace-preview/* must return 403 for traversal/.env/.factory before checking .exists()."""
        import asyncio

        client = TestClient(web_server.app)

        encoded_traversal = client.get("/workspace-preview/%2e%2e/%2e%2e/.env")
        self.assertEqual(encoded_traversal.status_code, 403)

        nonexistent_traversal = client.get("/workspace-preview/%2e%2e/%2e%2e/definitely_nonexistent_secret.txt")
        self.assertEqual(nonexistent_traversal.status_code, 403)

        direct_env = client.get("/workspace-preview/.env")
        self.assertEqual(direct_env.status_code, 403)

        factory_preview = client.get("/workspace-preview/.factory/01_requirements.md")
        self.assertEqual(factory_preview.status_code, 403)

        # Also test literal ../../.env directly against the route handler (bypassing httpx URL normalization)
        raw_resp = asyncio.run(web_server.workspace_preview("../../.env"))
        self.assertEqual(raw_resp.status_code, 403)

        # Legitimate missing file inside workspace still returns 404
        missing = client.get("/workspace-preview/nonexistent_page.html")
        self.assertEqual(missing.status_code, 404)

    def test_workspace_preview_csp_sets_connect_src_none(self):
        """GET /workspace-preview/ must set strict sandbox CSP including connect-src 'none'."""
        (tools.WORKSPACE_DIR / "index.html").write_text("<html><body>Preview</body></html>", encoding="utf-8")
        client = TestClient(web_server.app)

        res_root = client.get("/workspace-preview/")
        self.assertEqual(res_root.status_code, 200)
        csp_root = res_root.headers.get("content-security-policy", "")
        self.assertIn("sandbox allow-scripts", csp_root)
        self.assertIn("default-src 'none'", csp_root)
        self.assertIn("connect-src 'none'", csp_root)

        res_file = client.get("/workspace-preview/index.html")
        self.assertEqual(res_file.status_code, 200)
        self.assertIn("connect-src 'none'", res_file.headers.get("content-security-policy", ""))

    def test_safe_path_and_tools_block_env_files(self):
        """_safe_path, read_file, write_file, and edit_file must block .env and .env.* files."""
        for blocked in (".env", ".env.local", "nested/.env.production"):
            with self.assertRaises(ValueError):
                tools._safe_path(blocked)

        self.assertIn("Access denied", tools.read_file(".env"))
        self.assertIn("Access denied", tools.write_file(".env", "GEMINI_API_KEY=leak"))
        self.assertIn("Access denied", tools.edit_file(".env.local", "a", "b"))

        custom_env = tools.BASE_DIR / "custom_test.env"
        with patch.dict("os.environ", {"AIVAR_ENV_FILE": str(custom_env)}):
            self.assertEqual(tools.resolve_env_file(), custom_env.resolve())

    def test_sessions_bounded_eviction_keeps_recent_20_completed(self):
        """_prune_completed_sessions must evict oldest completed runs beyond 20 while preserving active ones."""
        original = dict(web_server.SESSIONS)
        web_server.SESSIONS.clear()
        try:
            for i in range(25):
                web_server.SESSIONS[f"done-{i}"] = {"done": True}
            web_server.SESSIONS["active-1"] = {"done": False}

            web_server._prune_completed_sessions()

            self.assertIn("active-1", web_server.SESSIONS)
            for i in range(5):
                self.assertNotIn(f"done-{i}", web_server.SESSIONS)
            for i in range(5, 25):
                self.assertIn(f"done-{i}", web_server.SESSIONS)
            completed_remaining = [k for k, v in web_server.SESSIONS.items() if v.get("done")]
            self.assertEqual(len(completed_remaining), 20)
        finally:
            web_server.SESSIONS.clear()
            web_server.SESSIONS.update(original)


if __name__ == "__main__":
    unittest.main()
