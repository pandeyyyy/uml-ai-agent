@echo off
REM Starts PlantUML (8080), the backend (8000) and the frontend (5500) in 3 windows.
cd /d "%~dp0"
set ADMIN_PW=admin123
start "PlantUML" cmd /k "java -Djava.awt.headless=true -jar plantuml.jar -picoweb:8080:127.0.0.1"
start "Backend" cmd /k "cd backend && call .venv\Scripts\activate && set ADMIN_TOKEN=%ADMIN_PW%&& set PLANTUML_URL=http://127.0.0.1:8080&& set ALLOWED_ORIGINS=http://localhost:5500,http://127.0.0.1:5500&& uvicorn main:app --port 8000"
start "Frontend" cmd /k "cd frontend && python -m http.server 5500"
timeout /t 6 >nul
start http://localhost:5500
echo All three windows started. Admin token is %ADMIN_PW% (change it in this file).
