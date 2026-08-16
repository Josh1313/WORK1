# Migration Notes: Vertex AI, PandasAI, And Local Dataframe Analysis

This file records the current migration state. The app has moved away from Azure/OpenAI and the old LangChain dataframe agent. Chat analysis now uses a local dataframe analyst architecture backed by PandasAI, read-only pandasql, and controlled pandas tools.

## 1. Current Repository Map

The project is split into a FastAPI backend, a Streamlit frontend, and Docker Compose orchestration.

- `backend/app/main.py`: starts FastAPI and registers routes.
- `backend/app/api/routes/chat.py`: exposes dataframe chat endpoints.
- `backend/app/api/routes/files.py`: exposes upload, preview, download, save, delete, and clustering endpoints.
- `backend/app/services/chat.py`: routes chat requests to safe pandas tools, pandasql, or PandasAI.
- `backend/app/services/pandasai_analyst.py`: local PandasAI Agent service, read-only pandasql helper, chart capture, and numeric normalization.
- `backend/app/services/dataframe_analysis.py`: deterministic pandas tools for previews, grouping, charts, and dataset-changing actions.
- `backend/app/services/clustering.py`: Vertex embeddings, KMeans clustering, and Gemini-generated cluster summaries.
- `backend/app/services/storage.py`: Parquet datasets, SQLite metadata, chat history, pending operation state, and temporary dataset cleanup.
- `frontend/app_pages/chat.py`: Streamlit chat UI, table/chart artifact rendering, and derived dataset actions.
- `docker-compose.yml`: runs backend and frontend containers.

## 2. Chat Architecture

Public API shape is preserved:

- `POST /api/chat/query`
- `GET /api/chat/history/{dataset_id}`
- `DELETE /api/chat/history/{dataset_id}`

`ChatService.process_query()` and `ChatService.process_query_workspace()` still exist. Their internals now coordinate three paths:

1. Controlled dataframe tools for safe deterministic operations.
2. Read-only `pandasql` for explicit SQL-style questions.
3. PandasAI Agent for open-ended analysis.

Routing order:

1. Dataset-changing requests or deterministic requests such as previews, charts, group counts, split columns, flags, and datetime differences use `DataFrameAnalysisService`.
2. Explicit SQL starting with `SELECT`, `WITH`, or `run sql:` uses `pandasql`.
3. Open-ended analysis uses `PandasAIAnalystService`.
4. If PandasAI fails or times out, the backend returns a deterministic dataframe profile instead of a 500.

## 3. PandasAI Local Analyst

`PandasAIAnalystService` is the primary analyst brain for open-ended chat questions.

Main behavior:

- Configures PandasAI with `pandasai-litellm`.
- Uses Vertex/Gemini through LiteLLM, normally as `vertex_ai/${VERTEX_MODEL_NAME}`.
- Executes dataframe code locally inside the backend container.
- Keeps an in-memory per-dataset Agent cache for follow-up continuity.
- Includes recent SQLite chat history in prompts for persistent context after reloads.
- Drops vector columns such as `embedding`, `embeddings`, `vector`, and `vectors` before analysis.
- Forces Matplotlib to use the non-GUI `Agg` backend.
- Captures PandasAI chart responses as PNG base64 artifacts for Streamlit rendering.

Gemini remote code execution is not used in this version.

## 4. Numeric And Financial Data Handling

Before PandasAI or pandasql runs, `PandasAIAnalystService.prepare_dataframe()` normalizes dataframe columns:

- Converts column names to strings.
- Drops vector-like columns.
- Detects reliable numeric text columns.
- Parses values such as `1,000.50`, `1.234,56`, `USD 1,000.50`, `EUR 4.000,00`, `(250.25)`, and percentages.
- Avoids converting identifier-like columns such as ticket numbers, incident numbers, postal codes, serials, and CMDB/CI codes.
- Builds numeric metadata for prompts and response metrics.

The PandasAI prompt includes strict rules:

- Use backend-normalized numeric dtypes and numeric schema.
- Do not reinterpret commas, decimals, or currency symbols manually.
- Treat financial values as base currency units unless the column name explicitly says thousands or millions.
- Preserve decimal precision.
- Treat negative financial values as losses, credits, refunds, or reversals.
- For plain profit, revenue, or sales questions, use positive values only and mention excluded negative rows.
- For net, overall, refund, return, loss, or including-negative questions, include signed negative values.
- Counts must count rows, not sum identifier-like numeric fields.

## 5. Controlled Dataframe Tools

`DataFrameAnalysisService` remains the guardrail layer for operations that need exact behavior or can create a modified dataset.

Examples:

- Dataset profile
- Preview rows
- Value counts
- Group-by counts
- Group-by aggregations
- Filtering
- Numeric summaries
- Percentage metrics
- Date/time difference columns
- Binary flag columns
- Split columns
- Cluster summaries
- Simple deterministic chart data

If the operation modifies the dataframe, the original dataset is not changed. The backend saves a temporary derived dataset instead.

## 6. Temporary Derived Datasets

Temporary derived datasets support chat-created fields and transformations without mutating the original upload.

Storage metadata includes:

- `parent_dataset_id`
- `is_temporary`
- `operation_summary`

Temporary dataset IDs are prefixed with `tmp_`.

Frontend actions:

- Use in chat
- Download CSV
- Save dataset
- Discard

Backend support:

- `POST /api/files/{dataset_id}/save` promotes a temporary dataset to permanent.
- `GET /api/files/{dataset_id}/download` downloads original or derived datasets as CSV.
- `DELETE /api/files/{dataset_id}` deletes temporary or permanent datasets.
- Temporary datasets older than the cleanup TTL are removed during storage initialization.

## 7. Database And Storage

The app uses SQLite through `aiosqlite` and Parquet files through pandas/pyarrow.

Tables:

- `datasets`: dataset metadata, file paths, temporary/permanent flags, parent lineage, operation summary.
- `chat_history`: persisted user and assistant messages per dataset.
- `chat_workspace_state`: pending chat operations, for example when the assistant asks the user to confirm a proposed dataset modification.

The app does not use SQLAlchemy or an ORM.

## 8. Clustering

Clustering still uses Google Vertex AI and local scikit-learn:

- `TextEmbeddingModel` creates embeddings with `VERTEX_EMBEDDING_MODEL_NAME`.
- Embedding requests are batched and chunked to respect token/context limits.
- KMeans and silhouette score choose clusters.
- Gemini generates cluster titles, explanations, detailed analysis, and top issues.
- The final clustered dataset is saved through `StorageService`.
- Embedding/vector columns are dropped before chat analysis.

## 9. Dependency State

Backend direct dependencies are intentionally focused on:

- FastAPI and Uvicorn
- Pydantic settings
- aiosqlite
- pandas, numpy, pyarrow, openpyxl, chardet
- google-cloud-aiplatform
- scikit-learn and tqdm
- pandasai and pandasai-litellm
- pandasql

Frontend direct dependencies are intentionally focused on:

- Streamlit
- streamlit-option-menu
- requests
- pandas
- matplotlib
- python-dotenv

Removed or no longer used in chat:

- LangChain dataframe agent
- Gemini remote code execution
- Azure OpenAI dependencies
- SQLAlchemy ORM pattern

## 10. Runtime Configuration

Backend `.env` should include:

```env
VERTEX_PROJECT_ID=your-gcp-project-id
VERTEX_LOCATION=us-central1
VERTEX_MODEL_NAME=gemini-1.5-pro
VERTEX_EMBEDDING_MODEL_NAME=text-embedding-004
VERTEX_EMBEDDING_MAX_TOKENS=8000
PANDASAI_LITELLM_MODEL=vertex_ai/gemini-1.5-pro
PANDASAI_TIMEOUT_SECONDS=90
GOOGLE_APPLICATION_CREDENTIALS=/app/credentials/gcp-service-account.json
```

`PANDASAI_LITELLM_MODEL` is optional. If omitted, the backend uses `vertex_ai/${VERTEX_MODEL_NAME}`.

## 11. Validation Checklist

- [ ] `docker compose up -d --build` completes.
- [ ] Backend health returns `200`.
- [ ] Frontend opens at `http://127.0.0.1:8501`.
- [ ] Upload or select a dataset.
- [ ] Ask: `Tell me the basic information of this dataset.`
- [ ] Ask: `Show me the first 10 rows.`
- [ ] Ask: `Count incidents by priority.`
- [ ] Ask: `Create a pie chart of incidents by cluster.`
- [ ] Run: `SELECT priority, COUNT(*) as count FROM df GROUP BY priority`.
- [ ] Confirm unsafe SQL such as `DROP TABLE df` is rejected.
- [ ] Ask: `Split the cmdb_ci field into two columns.`
- [ ] Confirm a temporary derived dataset is created.
- [ ] Confirm original dataset is unchanged.
- [ ] Confirm derived dataset can be used in chat, downloaded, saved, and discarded.
- [ ] Confirm clustered dataset chat ignores `embedding` vector columns.
