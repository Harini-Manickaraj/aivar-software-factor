import json
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from google.genai import types

from agents.roles import create_sdlc_agents
from pipeline.orchestrator import STAGE_ORDER, run_software_factory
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
            _mock_text_response("All tests passed."),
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


if __name__ == "__main__":
    unittest.main()
