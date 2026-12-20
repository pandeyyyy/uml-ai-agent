# UML Chat solution document

## System architecture

The browser sends a prompt to the FastAPI backend. A LangGraph agent generates a shared architecture IR, validates it with the existing schema and limits, reviews semantic coverage, and can revise it once. The existing Mermaid/PlantUML renderers, persistent Mermaid validator, SQLite version/cache/feedback/metrics stores, and SSE event stream remain downstream of that IR. File extraction remains a separate existing request flow.

```mermaid
flowchart LR
    U[Browser] --> API[FastAPI]
    API --> AG[LangGraph architecture agent]
    AG --> G[Generate architecture]
    G --> V[Validate schema - retry at most 2 times]
    V --> R[Semantic review]
    R -->|Coverage below threshold| A[One revision]
    A --> G
    R -->|Accepted or revision used| IR[Validated architecture IR]
    IR --> M[Mermaid renderer and parser]
    IR --> P[PlantUML renderer]
    API <--> DB[(SQLite: cache, versions, feedback, trajectories, metrics)]
    M --> U
    P --> U
```

Gemini remains the default provider. When `MODEL_PROVIDER=art_local`, LangChain's ART integration (`init_chat_model`) calls the configured OpenAI-compatible open-weights endpoint. Gemini itself is a hosted API and cannot be trained by ART; the trainable policy must be an open-weights model.

## Question 1 — Diagram generation

The selected diagram types control both the existing IR section selection and which skill guides are added to the architecture-generation prompt. The shared skill file supplies core consistency and safety rules, then the specific type rubrics for the requested diagrams. The JSON schema and type-specific section selection remain unchanged. The skill file's content hash is part of the cache key, so edits to generation guidance do not reuse stale architecture results.

After parsing and normalizing the shared IR, the semantic reviewer uses the universal rubric and selected type guides. It returns requirement coverage plus per-type scores for syntax, consistency, coverage, UML correctness and readability. Syntax is grounded in the actual renderer/parser outcome; a per-diagram score is `total / 10`. Unsupported types such as profile and communication continue to be rejected by the existing API type check.

## Feedback and learning loop — Figure 3

**Figure 3.** A generation version is saved as one system/user/assistant ART trajectory. User ratings and syntax repair counts update its persisted reward breakdown; automatic parts score JSON validity, parser validity, semantic coverage and the optional rubric quality. Rubric scores are also stored with the version and exported as trajectory metadata. Export and training are explicit offline operations.

```mermaid
flowchart TD
    GEN[Generate one architecture version] --> SAVE[Save one ART-shaped trajectory]
    SAVE --> USE[Render and show diagrams]
    USE --> FB[User rates output and may edit it]
    FB --> RW[Calculate rating - repair penalty + automatic reward parts]
    RW --> DB[(Persist reward and breakdown in SQLite)]
    DB --> EX[Admin exports JSONL trajectories]
    EX --> CLEAN[Remove duplicates/conflicting ratings]
    CLEAN --> SPLIT[Deterministic train / held-out split]
    SPLIT --> TRAIN[Manual ART training on open weights]
    TRAIN --> EVAL[Compare candidate to current model]
    EVAL --> GATE{PROMOTE or REJECT}
```

## Sequence diagram

```mermaid
sequenceDiagram
    actor User
    participant UI as Browser
    participant API as FastAPI pipeline
    participant Agent as LangGraph agent
    participant DB as SQLite
    participant Parser as Mermaid / PlantUML validators

    User->>UI: Submit prompt and diagram types
    UI->>API: POST /generate/stream
    API->>DB: Check model/provider-aware cache
    alt Cache miss
        API->>Agent: Generate architecture
        Agent->>Agent: Validate schema (up to 2 retries)
    else Cache hit
        DB-->>API: Cached IR and review
    end
    API-->>UI: start, diagram events
    API->>Parser: Validate rendered diagrams
    API-->>UI: changes
    opt Fresh architecture
        API->>Agent: Semantic review
        Agent-->>API: Coverage and missing requirements
        API-->>UI: review
        opt Coverage below SEMANTIC_MIN
            API->>Agent: Revise once, validate, review
            API-->>UI: revised diagram, changes, review, version
        end
    end
    API->>DB: Save version, metrics and one trajectory
    UI-->>API: POST /feedback
    API->>DB: Persist feedback and recompute trajectory reward
    API-->>UI: done / feedback saved
```

## Flow diagram

```mermaid
flowchart TD
    Start([Start request]) --> Cache{Cache hit?}
    Cache -->|Yes| Load[Load cached IR and review]
    Cache -->|No| Generate[Generate architecture]
    Generate --> Validate{Schema valid?}
    Validate -->|No, retries left| Generate
    Validate -->|No retries left| Error[Return generation error]
    Validate -->|Yes| Render[Render requested diagrams]
    Load --> Render
    Render --> Review{Fresh result?}
    Review -->|No| Save[Save metrics and trajectory]
    Review -->|Yes| Semantic[Review semantic coverage]
    Semantic -->|Below threshold and missing items| Revise[Revise once]
    Revise --> Validate2{Revised schema valid?}
    Validate2 -->|No, retries left| Revise
    Validate2 -->|No retries left| Error
    Validate2 -->|Yes| RenderAgain[Render revised diagrams and review]
    RenderAgain --> Save
    Semantic -->|No revision needed| Save
    Save --> Done([Complete SSE response])
```

## Question 4 — Feedback and learning

The application separates inference, feedback collection, reward calculation, export and training. A completed generation version creates one ART-compatible trajectory. Ratings are aggregated for that run; reward breakdowns include the user rating, syntax repair penalty, JSON validity, all-diagram parser validity, semantic coverage and rubric quality weighted by `RUBRIC_REWARD_WEIGHT` (default `0.2`). Per-version rubric scores are preserved in SQLite and exported with trajectory metadata. The offline training script removes duplicate/conflicting trajectories and keeps prompt-level held-out data before starting ART. A separate fixed-prompt evaluation gate compares candidate validity, coverage and latency with the current model before promotion.

## Limitations

- ART cannot update Gemini weights. `art_local` must target an open-weights policy served through an OpenAI-compatible endpoint.
- Installing ART is optional for normal Gemini operation, but local training requires ART's training extras and supported GPU/software. The training script is never run by the web app.
- Reward quality depends on the amount and consistency of user feedback. Ratings are averaged per generation run, while syntax repairs are summed across its feedback items.
- Parser validity is limited to the configured Mermaid and PlantUML validators; semantic coverage remains an LLM review score, not a proof of architectural correctness.
- Evaluation uses the checked-in fixed prompt set and configurable non-inferiority tolerances. It does not guarantee production quality or automatically deploy/promote a model.
- SQLite persistence and deployment durability continue to depend on the configured database path and hosting storage.
