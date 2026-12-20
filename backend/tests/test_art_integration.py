import asyncio
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from architecture_agent import build_architecture_graph
from art_integration import calculate_reward
from export_art import build
from scripts.train_art import deduplicate_and_remove_conflicts, split_holdout
import db
import semantic
import skills
from settings import Settings, effective_model_name, get_settings


def valid_review(coverage, missing=None):
    return {
        "coverage": coverage,
        "missing": missing or [],
        "total": 1,
        "rubric_score": {"sequence": {
            "syntax": 2, "consistency": 2, "coverage": 2,
            "uml_correctness": 2, "readability": 2,
        }},
        "quality": 1.0,
    }


def graph_state():
    return {
        "client": None,
        "key": "",
        "model": "test-model",
        "prompt": "A small test architecture",
        "types": ["sequence"],
        "prev": None,
        "extra": "",
        "phase": "initial",
        "attempt_retries": 0,
        "total_retries": 0,
        "revision_count": 0,
    }


class AgentTests(unittest.TestCase):
    def test_graph_happy_path(self):
        async def generate(*args):
            return '{"title":"Demo"}'

        async def review(*args):
            return {"coverage": 1.0, "missing": [], "total": 1}

        result = asyncio.run(build_architecture_graph(generate, review).ainvoke(graph_state()))
        self.assertEqual(result["ir"].title, "Demo")
        self.assertEqual(result["total_retries"], 0)
        self.assertEqual(result["warnings"], [])

    def test_graph_retries_invalid_schema_once(self):
        replies = iter(["not json", '{"title":"Recovered"}'])

        async def generate(*args):
            return next(replies)

        async def review(*args):
            return {"coverage": 1.0, "missing": [], "total": 1}

        result = asyncio.run(build_architecture_graph(generate, review).ainvoke(graph_state()))
        self.assertEqual(result["ir"].title, "Recovered")
        self.assertEqual(result["total_retries"], 1)

    def test_graph_revises_once_after_low_coverage(self):
        from ir import IR

        replies = iter(['{"title":"Revised"}'])
        reviews = iter([valid_review(0.2, ["requirement"]), valid_review(1.0)])

        async def generate(*args):
            return next(replies)

        async def review(*args):
            return next(reviews)

        state = {
            **graph_state(),
            "phase": "review",
            "ir": IR(title="Initial"),
            "gen_user": "initial user prompt",
            "semantic_min": 0.8,
            "auto_revise": True,
        }

        async def collect():
            return [next(iter(update)) async for update in
                    build_architecture_graph(generate, review).astream(state, stream_mode="updates")]

        nodes = asyncio.run(collect())
        self.assertEqual(nodes, [
            "semantic_review",
            "revise_once_if_coverage_below_SEMANTIC_MIN",
            "generate_architecture",
            "validate_schema",
            "semantic_review",
        ])


class RewardTests(unittest.TestCase):
    def test_reward_breakdown_includes_all_configured_parts(self):
        settings = Settings(
            model_provider="gemini", art_base_url="", art_model_name="", art_api_key="",
            semantic_min=0.8, auto_revise=True, syntax_repair_penalty=0.25,
            valid_json_weight=0.25, diagrams_valid_weight=0.5, semantic_coverage_weight=0.5,
            rubric_reward_weight=0.2,
        )
        reward, parts = calculate_reward(1, 2, True, False, 0.8, settings, rubric_quality=0.5)
        self.assertEqual(reward, 1.25)
        self.assertEqual(parts, {
            "user_rating": 1.0,
            "syntax_repairs": -0.5,
            "valid_json": 0.25,
            "all_diagrams_valid": 0.0,
            "semantic_coverage": 0.4,
            "rubric_quality": 0.1,
        })

    def test_parser_syntax_score_uses_real_validation(self):
        review = {"rubric_score": {"sequence": {
            "syntax": 0, "consistency": 2, "coverage": 2,
            "uml_correctness": 2, "readability": 2,
        }}}
        result = semantic.apply_parser_syntax(review, ["sequence"], [
            {"diagram_type": "sequence", "valid": True, "repairs": 0},
        ])
        self.assertEqual(result["rubric_score"]["sequence"]["syntax"], 2)
        self.assertEqual(result["quality"], 1.0)


class SkillsTests(unittest.TestCase):
    TYPES = [
        "sequence", "class", "component", "activity", "state", "usecase",
        "deployment", "object", "package", "timing", "composite_structure",
        "interaction_overview", "profile", "communication",
    ]

    def test_loader_parses_all_fourteen_types_and_selected_context(self):
        guide = skills.type_guide(self.TYPES)
        for diagram_type in self.TYPES:
            self.assertIn(f"[{diagram_type}]", guide)
        context = skills.build_generation_context(["sequence"])
        self.assertIn("[sequence]", context)
        self.assertNotIn("[class]", context)

    def test_unknown_type_raises(self):
        with self.assertRaisesRegex(ValueError, "Unsupported diagram type"):
            skills.type_guide(["not_a_real_type"])

    def test_existing_plantuml_type_names_resolve_to_guides(self):
        context = skills.build_generation_context(["composite", "interaction"])
        self.assertIn("[composite_structure]", context)
        self.assertIn("[interaction_overview]", context)

    def test_ir_generation_prompt_includes_only_selected_diagram_guide(self):
        from ir import ir_system

        prompt = ir_system(["sequence"])
        self.assertIn("DIAGRAM SKILL CONTEXT", prompt)
        self.assertIn("[sequence]", prompt)
        self.assertNotIn("[class]", prompt)

    def test_api_still_rejects_unsupported_skill_types(self):
        import main

        with self.assertRaises(HTTPException) as raised:
            main.check_types(["profile"])
        self.assertEqual(raised.exception.status_code, 400)
        self.assertIn("Unsupported diagram types", raised.exception.detail)

    def test_skill_file_change_invalidates_cache_key(self):
        original_path = skills.SKILL_PATH
        skills._parse.cache_clear()
        try:
            with tempfile.TemporaryDirectory() as directory:
                skill_file = Path(directory) / "uml_diagrams.md"
                skill_file.write_text(original_path.read_text(encoding="utf-8"), encoding="utf-8")
                skills.SKILL_PATH = skill_file
                first = db.ckey("model", "ir:sequence", "prompt", "", skills.skill_hash())
                skill_file.write_text(skill_file.read_text(encoding="utf-8") + "\n# cache change\n",
                                      encoding="utf-8")
                second = db.ckey("model", "ir:sequence", "prompt", "", skills.skill_hash())
            self.assertNotEqual(first, second)
        finally:
            skills.SKILL_PATH = original_path
            skills._parse.cache_clear()


class SemanticReviewTests(unittest.TestCase):
    def test_review_includes_per_diagram_rubric_fields(self):
        from ir import IR

        model_response = {
            "requirements": [{"text": "users authenticate", "covered": True, "note": "login flow"}],
            "inconsistencies": [],
            "rubric_score": {"sequence": {
                "syntax": 2, "consistency": 2, "coverage": 1,
                "uml_correctness": 2, "readability": 2, "total": 9, "quality": 0.9,
            }},
        }
        gemini_mock = AsyncMock(return_value=json.dumps(model_response))
        with patch.object(semantic, "gemini", new=gemini_mock):
            result = asyncio.run(semantic.judge(
                None, "", "test-model", "users login", IR(title="Auth"), ["sequence"]
            ))
        system_prompt = gemini_mock.await_args.args[3]
        self.assertIn("DIAGRAM REVIEW CONTEXT", system_prompt)
        self.assertIn("[sequence]", system_prompt)
        self.assertNotIn("[class]", system_prompt)
        self.assertEqual(result["rubric_score"]["sequence"]["coverage"], 1)
        self.assertEqual(result["quality"], 0.9)
        self.assertEqual(result["requirements"][0]["text"], "users authenticate")


class ExportTests(unittest.TestCase):
    def test_export_uses_art_trajectory_schema(self):
        row = {
            "user_id": "u1", "ir_version": 2, "system_message": "sys",
            "user_message": "prompt", "assistant_message": '{"title":"Demo"}',
            "reward": 0.75, "metadata": {
                "user_id": "u1", "diagram_type": ["sequence"], "ir_version": 2,
                "model": "Qwen/test", "had_human_edit": True,
            },
            "reward_breakdown": {"user_rating": 1.0},
        }
        trajectory = next(build([row]))
        self.assertEqual([message["role"] for message in trajectory["messages_and_choices"]],
                         ["system", "user", "assistant"])
        self.assertIsInstance(trajectory["reward"], float)
        self.assertEqual(trajectory["metadata"]["user"], "u1")
        self.assertEqual(trajectory["metadata"]["version"], 2)
        self.assertEqual(trajectory["metadata"]["reward_breakdown"], {"user_rating": 1.0})

    def test_export_preserves_legacy_feedback_as_one_run(self):
        import db

        with tempfile.TemporaryDirectory() as directory:
            old_path = db.DB_PATH
            db.DB_PATH = str(Path(directory) / "legacy.sqlite")
            try:
                db.init()
                version = db.ir_add(
                    "legacy_user", "prompt", {"title": "Old"}, ["sequence"], None, "system description",
                    "initial", None,
                )
                for rating in (1, -1):
                    db.feedback_add({
                        "user_id": "legacy_user", "model": None, "diagram_type": "sequence",
                        "prompt": "prompt", "output": "diagram", "reward": rating,
                        "syntax_repairs": 0, "ir_version": version,
                    })
                rows = list(build())
                self.assertEqual(len(rows), 1)
                self.assertTrue(rows[0]["metadata"]["legacy"])
                self.assertEqual(rows[0]["metadata"]["model"], "unknown")
                self.assertEqual(rows[0]["metadata"]["feedback_count"], 2)
            finally:
                db.DB_PATH = old_path


class TrainingDataTests(unittest.TestCase):
    def test_duplicates_conflicts_and_prompt_level_holdout(self):
        def row(prompt, answer, reward):
            return {
                "messages_and_choices": [
                    {"role": "system", "content": "sys"},
                    {"role": "user", "content": prompt},
                    {"role": "assistant", "content": answer},
                ],
                "reward": reward,
                "metadata": {},
            }

        rows = [row("one", "same", 1), row("one", "same", 1),
                row("two", "conflict", 1), row("two", "conflict", -1),
                row("three", "other", -1)]
        clean, conflicts = deduplicate_and_remove_conflicts(rows)
        train, heldout = split_holdout(clean, 0.5)
        self.assertEqual(len(clean), 2)
        self.assertEqual(conflicts, 2)
        self.assertEqual(len(train), 1)
        self.assertEqual(len(heldout), 1)
        self.assertNotEqual(
            train[0]["messages_and_choices"][:2],
            heldout[0]["messages_and_choices"][:2],
        )


class SettingsTests(unittest.TestCase):
    def test_provider_switches_effective_model(self):
        with patch.dict(os.environ, {"MODEL_PROVIDER": "gemini"}, clear=False):
            self.assertEqual(get_settings().model_provider, "gemini")
            self.assertEqual(effective_model_name("gemini-3.5-flash-lite"), "gemini-3.5-flash-lite")
        with patch.dict(os.environ, {
            "MODEL_PROVIDER": "art_local",
            "ART_MODEL_NAME": "Qwen/test",
            "ART_BASE_URL": "http://localhost:8001/v1/",
        }, clear=False):
            settings = get_settings()
            self.assertEqual(settings.art_base_url, "http://localhost:8001/v1")
            self.assertEqual(effective_model_name("ignored-browser-model"), "Qwen/test")

    def test_llm_routes_to_art_local(self):
        import llm

        with patch.dict(os.environ, {"MODEL_PROVIDER": "art_local"}, clear=False), \
                patch.object(llm, "art_local", new=AsyncMock(return_value='{"title":"Local"}')) as local:
            result = asyncio.run(llm.gemini(None, "", "ignored", "system", "user", json_mode=True))
        self.assertEqual(result, '{"title":"Local"}')
        local.assert_awaited_once()

    def test_art_local_without_optional_package_returns_clear_error(self):
        import llm

        with patch.dict(os.environ, {"MODEL_PROVIDER": "art_local"}, clear=False), \
                patch.dict(sys.modules, {"art": None, "art.langgraph": None}):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(llm.gemini(None, "", "ignored", "system", "user", json_mode=True))
        self.assertEqual(raised.exception.status_code, 503)
        self.assertIn("openpipe-art", raised.exception.detail)


class StartupAndMigrationTests(unittest.TestCase):
    def test_old_database_migrates_model_columns(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = str(Path(directory) / "old.sqlite")
            connection = sqlite3.connect(db_path)
            connection.executescript("""
                CREATE TABLE feedback(
                  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, user_id TEXT,
                  diagram_type TEXT, prompt TEXT, previous_prompt TEXT, output TEXT,
                  corrected_output TEXT, syntax_repairs INTEGER, reward INTEGER, comment TEXT);
                CREATE TABLE ir_versions(
                  user_id TEXT, version INTEGER, prompt TEXT, ir TEXT, types TEXT, parent INTEGER,
                  gen_user TEXT, note TEXT, created_at REAL, PRIMARY KEY(user_id, version));
            """)
            connection.close()
            old_path = db.DB_PATH
            try:
                db.DB_PATH = db_path
                db.init()
                with db.conn() as connection:
                    feedback_columns = {row["name"] for row in connection.execute("PRAGMA table_info(feedback)")}
                    version_columns = {row["name"] for row in connection.execute("PRAGMA table_info(ir_versions)")}
                self.assertIn("model", feedback_columns)
                self.assertIn("model", version_columns)
                self.assertIn("rubric_score", version_columns)
                self.assertIn("quality", version_columns)
                self.assertIn("reward_breakdown", feedback_columns)
            finally:
                db.DB_PATH = old_path

    def test_app_starts_without_art_installed(self):
        from fastapi.testclient import TestClient
        import db
        import main

        with tempfile.TemporaryDirectory() as directory:
            old_path = db.DB_PATH
            db.DB_PATH = str(Path(directory) / "startup.sqlite")
            try:
                with patch.dict(sys.modules, {"art": None, "art.langgraph": None}), \
                        patch.dict(os.environ, {"MODEL_PROVIDER": "gemini"}, clear=False), \
                        patch.object(main.validator, "start", new=AsyncMock()), \
                        patch.object(main.validator, "stop", new=AsyncMock()):
                    with TestClient(main.app) as client:
                        response = client.get("/health")
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.json()["ok"])
            finally:
                db.DB_PATH = old_path

    def test_pipeline_preserves_events_and_persists_feedback_reward(self):
        import db
        import main
        from ir import IR

        with tempfile.TemporaryDirectory() as directory:
            old_path = db.DB_PATH
            db.DB_PATH = str(Path(directory) / "pipeline.sqlite")
            db.init()
            initial = IR(title="Initial")
            revised = IR(title="Revised")

            async def review_stream(state):
                yield {"semantic_review": {"review": valid_review(0.2, ["requirement"])}}
                yield {"revise_once_if_coverage_below_SEMANTIC_MIN": {"revision_count": 1}}
                yield {"generate_architecture": {"gen_user": "revised user"}}
                yield {"validate_schema": {
                    "ir": revised, "gen_user": "revised user", "warnings": [], "total_retries": 0,
                }}
                yield {"semantic_review": {"review": valid_review(0.75)}}

            async def run_pipeline():
                request = main.GenReq(
                    user_id="integration_test",
                    prompt="Generate a small sequence architecture",
                    diagram_types=["sequence"],
                )
                with patch.dict(os.environ, {
                    "MODEL_PROVIDER": "gemini",
                    "ART_REWARD_SYNTAX_REPAIR_PENALTY": "0.25",
                    "ART_REWARD_VALID_JSON_WEIGHT": "0.25",
                    "ART_REWARD_DIAGRAMS_VALID_WEIGHT": "0.5",
                    "ART_REWARD_SEMANTIC_COVERAGE_WEIGHT": "0.5",
                    "RUBRIC_REWARD_WEIGHT": "0.2",
                }, clear=False), \
                        patch.object(main, "generate_initial", new=AsyncMock(return_value={
                            "ir": initial, "gen_user": "original user", "warnings": [],
                            "total_retries": 0,
                        })), \
                        patch.object(main, "review_updates", new=review_stream), \
                        patch.object(main.validator, "check", new=AsyncMock(return_value=None)):
                    return [event async for event in main.pipeline(request, "", "gemini-test", use_cache=False)]

            try:
                events = asyncio.run(run_pipeline())
                names = [event["event"] for event in events]
                self.assertEqual(names, [
                    "start", "diagram", "changes", "review", "diagram",
                    "changes", "review", "version", "done",
                ])
                reviews = [event for event in events if event["event"] == "review"]
                self.assertEqual(reviews[0]["quality"], 1.0)
                self.assertEqual(reviews[0]["rubric_score"]["sequence"]["syntax"], 2)
                current = db.ir_current("integration_test")
                self.assertEqual(current["model"], "gemini-test")
                self.assertEqual(current["quality"], 1.0)
                self.assertEqual(current["rubric_score"]["sequence"]["total"], 10)
                feedback = {
                    "user_id": "integration_test", "model": current["model"],
                    "diagram_type": "sequence", "prompt": current["prompt"],
                    "previous_prompt": None, "output": "sequenceDiagram", "corrected_output": "edited",
                    "syntax_repairs": 1, "reward": 1, "comment": "good",
                    "ir_version": current["version"],
                }
                db.feedback_add(feedback)
                scored = db.art_trajectory_feedback("integration_test", current["version"])
                self.assertEqual(scored["reward"], 2.075)
                self.assertEqual(db.feedback_all()[0]["model"], "gemini-test")
                trajectory = next(build())
                self.assertEqual(trajectory["metadata"]["model"], "gemini-test")
                self.assertTrue(trajectory["metadata"]["had_human_edit"])
                self.assertEqual(trajectory["metadata"]["quality"], 1.0)
                self.assertEqual(trajectory["metadata"]["rubric_score"]["sequence"]["quality"], 1.0)
                self.assertEqual(trajectory["metadata"]["reward_breakdown"]["syntax_repairs_total"], 1)
            finally:
                db.DB_PATH = old_path


if __name__ == "__main__":
    unittest.main()
