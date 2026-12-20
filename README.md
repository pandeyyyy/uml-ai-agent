# UML Chat

Create and update software diagrams from natural-language descriptions.

**Live app:** [uml-chat.onrender.com](https://uml-chat.onrender.com)

See [SETUP_AND_RUN.md](SETUP_AND_RUN.md) for local setup and deployment details.

## Architecture generation and ART

Architecture generation runs through a LangGraph workflow: generate the JSON architecture, validate its schema (up to two retries), review semantic coverage, and make at most one coverage-driven revision. The selected diagram types add only their matching rules from `backend/skills/uml_diagrams.md`; the shared JSON schema and selected-section behavior are unchanged. A change to this skill file changes the generation cache fingerprint.

The semantic review returns five 0–2 rubric scores per selected diagram type (syntax, consistency, coverage, UML correctness, readability), a per-diagram `quality = total / 10`, and the aggregate quality. Syntax scores use the actual render/parser result. Scores are stored on versions, returned in the existing `review` SSE event, and included in ART export metadata.

Gemini remains the default provider:

```text
MODEL_PROVIDER=gemini
```

ART cannot train Gemini itself. ART training requires a trainable open-weights policy; `art_local` sends requests to an OpenAI-compatible local endpoint such as vLLM:

```text
MODEL_PROVIDER=art_local
ART_BASE_URL=http://127.0.0.1:8001/v1
ART_MODEL_NAME=Qwen/Qwen2.5-7B-Instruct
ART_API_KEY=not-needed
```

`openpipe-art` is optional, so the app starts normally without it when using Gemini. Install it only for `art_local` or training:

```powershell
cd backend
.\.venv\Scripts\activate
python -m pip install "openpipe-art[backend,langgraph]>=0.5.9"
```

Each completed generation version is stored as one ART-shaped system/user/assistant trajectory. Feedback updates its numeric reward and persisted breakdown. Reward components are configurable with `ART_REWARD_SYNTAX_REPAIR_PENALTY` (default `0.25`), `ART_REWARD_VALID_JSON_WEIGHT` (`0.25`), `ART_REWARD_DIAGRAMS_VALID_WEIGHT` (`0.5`), `ART_REWARD_SEMANTIC_COVERAGE_WEIGHT` (`0.5`), and `RUBRIC_REWARD_WEIGHT` (`0.2`).

The skill file documents 14 UML types, including existing PlantUML aliases. `profile` and `communication` are guidance-only and remain unsupported by the API, which continues to return its existing unsupported-type error.

Export and train manually; training is never triggered by the app:

```powershell
cd backend
.\.venv\Scripts\activate
python export_art.py > trajectories.jsonl
cd ..
python scripts\train_art.py backend\trajectories.jsonl --base-model Qwen/Qwen2.5-7B-Instruct
```

The training script removes duplicate/conflicting examples, writes a deterministic held-out set beside the input, then invokes ART's local training backend. ART local training requires an appropriately configured machine with supported GPU/software; it is not part of normal app startup.

ART's grouped policy optimization needs at least two distinct completions for a training prompt. Single-trajectory prompts are excluded; training stops with a clear error if no eligible groups remain.

To compare the configured model with a candidate on the fixed prompt set, run `python -m eval.run_eval` from `backend`. Set `EVAL_CANDIDATE_PROVIDER`, `EVAL_CANDIDATE_MODEL`, and optionally `EVAL_CANDIDATE_BASE_URL` to select the candidate. The report includes diagram validity, semantic coverage, p50/p95 latency and a `PROMOTE` or `REJECT` gate result. Gate tolerances are configurable with `EVAL_VALIDITY_DROP`, `EVAL_COVERAGE_DROP`, and `EVAL_P95_REGRESSION`.

Focused tests: from `backend`, run `python -m unittest discover -s tests -v`.

The expanded architecture and feedback/learning diagrams are in [backend/SOLUTION.md](backend/SOLUTION.md).
