# UML Chat: setup and run (Windows, no Docker)

## Requirements (install once)
Open PowerShell and run:
    winget install Python.Python.3.12
    winget install OpenJS.NodeJS.LTS
    winget install EclipseAdoptium.Temurin.17.JRE
    winget install Graphviz.Graphviz
Close and reopen VS Code afterwards. Check:  python --version, node --version, java -version, dot -V

## Setup (once)
Double-click setup.bat (creates backend/.venv, installs Python and Node packages).

## Run
Double-click run_all.bat. It opens 3 windows (PlantUML, Backend, Frontend) and the browser at http://localhost:5500.
Stop everything by closing the 3 windows.

## Deploy to Render (free native runtime, no Docker)
This deployment serves the frontend and API from one Render web service. Users open the Render URL, enter their own Gemini API key, and do not need to configure a backend URL. The key stays in that browser tab's session storage and is sent to the backend in request headers; it is not written to SQLite.

1. Publish the project to a Git repository. The root `.gitignore` excludes the local SQLite database, Python virtual environment, Node dependencies, and `.env` files. Do not force-add `backend/uml.db` or any API key.
2. Create a Render Blueprint from the repository and select the root `render.yaml`.
3. This Blueprint uses Render's free native Python web service, installs the Node validator, generates a server-side `ADMIN_TOKEN`, and stores SQLite at `/tmp/uml.db` on ephemeral storage. **This is a no-cost setup, but user versions, feedback, cache, and metrics can be lost whenever the service restarts, redeploys, or its temporary filesystem is recycled. Do not rely on it for durable history.**
4. After deployment, open the service URL over HTTPS. Only Mermaid diagram types are available. PlantUML requires a Java PlantUML service, which is not included in this native-runtime deployment.

The existing local `backend/uml.db` is intentionally not uploaded or imported. The hosted database starts fresh and is temporary. The generated admin token is only needed for the hidden admin controls/API; normal diagram generation only needs a Gemini key.

## Use
1. Paste your Gemini API key in the sidebar (get one at https://aistudio.google.com/apikey).
2. Pick a User ID, diagram types, type a prompt, click Generate.
3. Same User ID + changed prompt = existing user, diagrams are updated (see the "Changes" line).
4. Use thumbs, comment, or edit the source then Send feedback.
5. Admin token (default admin123, set in run_all.bat) enables "Download trainer data" and "Metrics".

## Check it works
http://localhost:8000/health  ->  validation_engine "mermaid-node", plantuml true
http://localhost:8000/docs    ->  API docs

## Folder layout
uml-chat/
  setup.bat, run_all.bat, plantuml.jar, SETUP_AND_RUN.md, VSCODE_AGENT_PROMPT.txt
  backend/   main.py db.py ir.py architecture_agent.py art_integration.py settings.py
             renderers.py semantic.py plantuml.py llm.py security.py
             export_art.py prompts.py validate.py requirements.txt
             validator/ (Node Mermaid parser)   eval/ (run_eval.py, prompts.json)
             tests/ (focused backend tests)   SOLUTION.md
  scripts/   train_art.py (manual ART training only)
  frontend/  index.html style.css app.js

## Environment variables (set in run_all.bat)
ADMIN_TOKEN, PLANTUML_URL, ALLOWED_ORIGINS, RATE_LIMIT_PER_MIN (20), SEMANTIC_MIN (0.8),
AUTO_REVISE (1), GEMINI_THINKING_OFF (1), DB_PATH (uml.db), MODEL_PROVIDER (gemini),
ART_BASE_URL, ART_MODEL_NAME, ART_API_KEY, ART_REWARD_SYNTAX_REPAIR_PENALTY,
ART_REWARD_VALID_JSON_WEIGHT, ART_REWARD_DIAGRAMS_VALID_WEIGHT, ART_REWARD_SEMANTIC_COVERAGE_WEIGHT,
RUBRIC_REWARD_WEIGHT (0.2)

## Trainer data and evaluation
Trainer data:  backend\.venv\Scripts\activate  then  python export_art.py > trajectories.jsonl
Training (manual): from the project root, run `python scripts\train_art.py backend\trajectories.jsonl --base-model Qwen/Qwen2.5-7B-Instruct`
Evaluation:    set GEMINI_API_KEY=your-key  then  python -m eval.run_eval   (run inside backend)
Optional ART:  `python -m pip install "openpipe-art[backend,langgraph]>=0.5.9"` inside backend\.venv
Note: ART cannot train Gemini itself; use an open-weights model for ART training. Training requires separate ART/GPU setup and never runs automatically.

## Troubleshooting
'python' / 'node' / 'java' not recognized -> reopen VS Code or restart the PC after installing.
/health says validation_engine heuristic  -> run setup.bat again (npm install failed or Node missing).
/health says plantuml false               -> start the backend through run_all.bat.
Object/package card says Graphviz missing -> install Graphviz, restart run_all.bat.
Port already in use                       -> close old windows, or change the port in run_all.bat.
"Backend not reachable"                   -> check the Backend window for errors; URL must be http://127.0.0.1:8000.
CORS error in browser console             -> open the app at http://localhost:5500 (not file://).
HTTP 429                                  -> rate limit (20/min); wait a minute.
Gemini 400 "API key not valid"            -> wrong key. Gemini 429 -> quota; wait or pick another model.
