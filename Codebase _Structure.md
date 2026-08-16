# Codebase Structure Report

This report gives a current high-level view of the FastAPI backend, Streamlit frontend, storage layer, and Docker Compose orchestration.

## Backend

The backend service lives in `backend/`. It owns APIs, dataframe analysis, clustering, and storage.

### Main Files

| Path | Purpose |
| --- | --- |
| `backend/app/main.py` | FastAPI application startup and route registration. |
| `backend/app/config.py` | Environment settings, data directories, Vertex AI settings, PandasAI timeout/model settings, CORS, and upload limits. |
| `backend/app/api/routes/health.py` | Health and root endpoints. |
| `backend/app/api/routes/files.py` | Upload, list, preview, download, save, delete, and clustering endpoints. |
| `backend/app/api/routes/chat.py` | Chat query and chat history endpoints. |
| `backend/app/schema/chat.py` | Chat request/response models, including metrics and optional derived dataset metadata. |
| `backend/app/schema/file.py` | Dataset, upload, and clustering response models, including temporary dataset flags. |
| `backend/app/services/chat.py` | Chat coordinator for safe pandas tools, read-only pandasql, PandasAI Agent, and fallback profile responses. |
| `backend/app/services/pandasai_analyst.py` | Local PandasAI analyst engine, LiteLLM Vertex configuration, SQL helper, numeric normalization, chart artifact capture. |
| `backend/app/services/dataframe_analysis.py` | Deterministic dataframe tools for previews, grouping, charts, split columns, flags, date differences, and derived datasets. |
| `backend/app/services/clustering.py` | Vertex embeddings, KMeans clustering, and Gemini cluster summaries. |
| `backend/app/services/storage.py` | SQLite metadata/chat history plus Parquet dataset persistence. |
| `backend/app/utils/logging.py` | Logging setup. |
| `backend/requirements1.txt` | Backend direct Python dependencies. |
| `backend/dockerfile` | Backend container image build. |

### Backend Responsibilities

- Accept CSV/XLSX uploads.
- Store datasets as Parquet.
- Store dataset metadata and chat history in SQLite.
- Run local dataframe analysis through PandasAI and pandas.
- Run read-only SQL-style queries with pandasql.
- Create temporary derived datasets for dataframe-changing chat actions.
- Generate embeddings and clusters through Vertex AI plus scikit-learn.
- Return tables, metrics, chart artifacts, and derived dataset metadata to the frontend.

## Frontend

The frontend service lives in `frontend/`. It owns the Streamlit user interface.

### Main Files

| Path | Purpose |
| --- | --- |
| `frontend/main.py` | Streamlit app entry point and page router. |
| `frontend/api_client.py` | HTTP client for backend API calls. |
| `frontend/config.py` | Frontend configuration, including backend URL. |
| `frontend/app_pages/home.py` | Home page. |
| `frontend/app_pages/files.py` | Dataset upload, list, preview, download, delete, save, and clustering actions. |
| `frontend/app_pages/chat.py` | Chat page, history display, table rendering, chart rendering, and derived dataset actions. |
| `frontend/app_pages/cag.py` | Additional application page. |
| `frontend/utils/steamlit_style.py` | Streamlit styling helpers. |
| `frontend/requirements1.txt` | Frontend direct Python dependencies. |
| `frontend/dockerfile` | Frontend container image build. |

### Frontend Responsibilities

- Let users upload and manage datasets.
- Let users run clustering.
- Let users chat with a selected dataset.
- Render dataframe tables from backend metrics.
- Render deterministic chart data.
- Render PandasAI Matplotlib chart artifacts with Streamlit.
- Show temporary derived dataset actions:
  - Use in chat
  - Download CSV
  - Save dataset
  - Discard

## Docker Compose

`docker-compose.yml` orchestrates the multi-container app.

Services:

- `backend`: FastAPI API at `http://127.0.0.1:8000`
- `frontend`: Streamlit UI at `http://127.0.0.1:8501`

Recommended startup command:

```powershell
docker compose up -d --build
```

## Data And Persistence

Runtime data is stored under `backend/data/`.

Important locations:

- `backend/data/app.db`: SQLite database.
- `backend/data/datasets/`: Parquet dataset files.
- `backend/data/temp/`: temporary local data directory.

SQLite tables:

- `datasets`
- `chat_history`
- `chat_workspace_state`

## Current Analysis Flow

1. User selects a dataset in Streamlit.
2. Frontend sends chat query to `POST /api/chat/query`.
3. Backend loads the dataset from storage.
4. Backend loads recent chat history and pending operation state.
5. `ChatService` prepares a vector-free dataframe.
6. If the query is a safe deterministic or dataframe-changing request, `DataFrameAnalysisService` handles it.
7. If the query is explicit read-only SQL, `PandasAIAnalystService.run_sql()` handles it through pandasql.
8. Otherwise, `PandasAIAnalystService.analyze()` uses PandasAI Agent with local dataframe execution.
9. Backend returns text, metrics, optional chart/table artifacts, and optional derived dataset metadata.
10. Frontend renders the answer and any table/chart/result actions.

## Current Clustering Flow

1. User starts clustering from the files page.
2. Backend loads the selected dataset.
3. `ClusteringService` cleans the selected text column.
4. Text is chunked/batched for Vertex embedding limits.
5. Vertex embeddings are generated.
6. KMeans and silhouette scoring choose clusters.
7. Gemini produces cluster titles and explanations.
8. Final clustered dataset is saved.
9. Chat analysis later drops vector columns before sending data to PandasAI.
