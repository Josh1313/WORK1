# Deployment And Manual Run Guide

This guide shows how to run the app locally in VS Code with Docker Compose, verify the backend/frontend, and configure Google Vertex AI credentials.

The app has two containers:

- Backend: FastAPI API on port `8000`
- Frontend: Streamlit app on port `8501`

Use `127.0.0.1` for local Windows testing. In some Windows/Docker setups, `localhost` can try IPv6 first and fail.

## 1. Open The Project In VS Code

Open this folder:

```powershell
C:\Users\JOSUE\Downloads\WORK1
```

Then open a VS Code terminal:

```powershell
cd C:\Users\JOSUE\Downloads\WORK1
```

## 2. Start Everything With Docker Compose

Start Docker Desktop first. Wait until Docker Desktop says it is running.

```powershell
docker compose up -d --build
```

Legacy Docker Compose command:

```powershell
docker-compose up -d --build
```

## 3. Open And Verify The App

Frontend:

```text
http://127.0.0.1:8501
```

Backend health:

```text
http://127.0.0.1:8000/api/health
```

Backend API docs:

```text
http://127.0.0.1:8000/docs
```

Terminal health check:

```powershell
curl.exe http://127.0.0.1:8000/api/health
```

Expected response:

```json
{
  "status": "healthy",
  "version": "1.0.0",
  "message": "Backend is working properly!"
}
```

## 4. Check Containers And Logs

```powershell
docker ps
```

Expected containers:

- `backend`
- `frontend`

Expected ports:

- `backend`: `0.0.0.0:8000->8000/tcp`
- `frontend`: `0.0.0.0:8501->8501/tcp`

Backend logs:

```powershell
docker logs backend
```

Frontend logs:

```powershell
docker logs frontend
```
```

Follow live logs:

```powershell
docker logs -f backend
```

```powershell
docker logs -f frontend
```

## 5. Stop Or Restart

Stop:

```powershell
docker compose down
```

Restart without rebuild:

```powershell
docker compose up -d
```

Rebuild after code or dependency changes:

```powershell
docker compose up -d --build
```

## 6. Google Vertex AI Credentials

The backend uses Google Vertex AI / Gemini for:

- PandasAI analyst prompts through LiteLLM
- Cluster title/explanation generation
- Text embeddings for clustering

The app does not use Gemini remote code execution. PandasAI executes dataframe analysis locally inside the backend container.

The local Docker setup expects this file:

```text
C:\Users\JOSUE\Downloads\WORK1\credentials\gcp-service-account.json
```

Inside Docker, that file is mounted as:

```text
/app/credentials/gcp-service-account.json
```

### Create Or Download The Credential File

In Google Cloud:

1. Open Google Cloud Console.
2. Select your project.
3. Enable the Vertex AI API.
4. Go to IAM & Admin.
5. Go to Service Accounts.
6. Create or select a service account.
7. Grant permissions for Vertex AI.
8. Create a JSON key.
9. Download the JSON file.
10. Rename it to `gcp-service-account.json`.
11. Put it in `C:\Users\JOSUE\Downloads\WORK1\credentials\gcp-service-account.json`.

Do not commit this credential file.

### Backend Environment

Edit:

```text
C:\Users\JOSUE\Downloads\WORK1\backend\.env
```

Recommended local configuration:

```env
API_HOST=0.0.0.0
API_PORT=8000
API_RELOAD=true
VERTEX_PROJECT_ID=your-real-google-cloud-project-id
VERTEX_LOCATION=us-central1
VERTEX_MODEL_NAME=gemini-1.5-pro
VERTEX_EMBEDDING_MODEL_NAME=text-embedding-004
VERTEX_EMBEDDING_MAX_TOKENS=8000
PANDASAI_LITELLM_MODEL=vertex_ai/gemini-1.5-pro
PANDASAI_TIMEOUT_SECONDS=90
GOOGLE_APPLICATION_CREDENTIALS=/app/credentials/gcp-service-account.json
SECRET_KEY=change-this-secret
CORS_ORIGINS=["http://127.0.0.1:8501","http://localhost:8501","http://frontend:8501"]
```

Notes:

- `PANDASAI_LITELLM_MODEL` is optional. If it is not set, the backend uses `vertex_ai/${VERTEX_MODEL_NAME}`.
- Keep `GOOGLE_APPLICATION_CREDENTIALS=/app/credentials/gcp-service-account.json` when running with Docker and a mounted JSON key.
- On a Google Cloud VM with an attached service account, you can use Application Default Credentials instead of a JSON file.

After changing credentials or `.env`, rebuild:

```powershell
docker compose up -d --build
```

## 7. Manual Run Without Docker

Docker Compose is recommended. Use manual run only for debugging.

### Manual Backend

```powershell
cd C:\Users\JOSUE\Downloads\WORK1\backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements1.txt
python -m app.main
```

Backend URL:

```text
http://127.0.0.1:8000/api/health
```

### Manual Frontend

```powershell
cd C:\Users\JOSUE\Downloads\WORK1\frontend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements1.txt
$env:BACKEND_URL="http://127.0.0.1:8000"
streamlit run main.py
```

Frontend URL:

```text
http://127.0.0.1:8501
```

## 8. Chat And Dataset Smoke Tests

After startup:

1. Open `http://127.0.0.1:8501`.
2. Upload or select a dataset.
3. Open the chat page.
4. Try these prompts:

```text
Tell me the basic information of this dataset.
```

```text
Show me the first 10 rows.
```

```text
Count incidents by priority.
```

```text
Create a pie chart of incidents by cluster.
```

```text
SELECT priority, COUNT(*) as count FROM df GROUP BY priority
```

```text
Split the cmdb_ci field into two columns.
```

Expected behavior:

- Normal analysis uses the local PandasAI Agent.
- Explicit `SELECT` or `WITH` queries use read-only `pandasql`.
- Dataset-changing requests use controlled backend pandas tools.
- Temporary derived datasets can be used in chat, downloaded, saved, or discarded.
- Vector columns such as `embedding` are dropped before chat analysis.
- Matplotlib/PandasAI charts are captured by the backend and rendered in Streamlit.

## 9. Google Cloud VM Notes

Use the same Docker Compose flow on a Google Cloud VM.

Main cloud changes:

- Install Docker and Docker Compose.
- Copy this project to the VM.
- Use a VM-attached service account or place the JSON key in `credentials/gcp-service-account.json`.
- Set `VERTEX_PROJECT_ID`, `VERTEX_LOCATION`, and model names in `backend/.env`.
- Open firewall port `8501` if users access Streamlit directly.
- Avoid exposing port `8000` publicly unless needed.
- For production, put Nginx, a reverse proxy, or a load balancer with HTTPS in front of the app.

Cloud run command:

```bash
docker compose up -d --build
```

Cloud health check from inside the VM:

```bash
curl http://127.0.0.1:8000/api/health
```

Cloud frontend:

```text
http://YOUR_VM_EXTERNAL_IP:8501
```

## 10. Common Problems

### Docker daemon is not running

Start Docker Desktop and wait until it is fully running.

```powershell
docker compose up -d --build
```

### Backend health fails with localhost

Use:

```text
http://127.0.0.1:8000/api/health
```

### Vertex or PandasAI fails

Check the credential file:

```powershell
Test-Path C:\Users\JOSUE\Downloads\WORK1\credentials\gcp-service-account.json
```

Check backend environment:

```powershell
Get-Content C:\Users\JOSUE\Downloads\WORK1\backend\.env
```

Then rebuild:

```powershell
docker compose up -d --build
```

### SQL query is rejected

Only read-only SQL is allowed. Use `SELECT` or `WITH` queries against dataframe name `df`.

Unsafe statements such as `DROP`, `UPDATE`, `INSERT`, `DELETE`, `ALTER`, and `CREATE` are blocked.

### Chart does not render

Check backend logs first:

```powershell
docker logs backend
```

The backend forces Matplotlib to use the non-GUI `Agg` backend, captures PandasAI chart output as a PNG artifact, and sends it to Streamlit for display.

### Full backend error

```powershell
docker logs backend
```

### Full frontend error

```powershell
docker logs frontend
