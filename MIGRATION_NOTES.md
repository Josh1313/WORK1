# Azure OpenAI to Google Vertex AI Migration Notes

## 1. Repository map

The project is split into a FastAPI backend, a Streamlit frontend, and Docker Compose orchestration:

- `backend/app/main.py` starts the FastAPI API and registers route modules.
- `backend/app/api/routes/chat.py` exposes dataframe chat endpoints.
- `backend/app/api/routes/files.py` exposes file upload, preview, download, delete, and clustering endpoints.
- `backend/app/services/chat.py` owns LangChain dataframe-agent chat behavior.
- `backend/app/services/clustering.py` owns embedding generation, KMeans clustering, and LLM-generated cluster summaries.
- `backend/app/services/storage.py` stores datasets as Parquet and metadata/chat history in SQLite.
- `frontend/` is a Streamlit UI that talks to the backend API.
- `docker-compose.yml` runs backend and frontend containers.

## 2. Backend Python file inventory

| File | Purpose | Important libraries |
| --- | --- | --- |
| `backend/app/config.py` | Pydantic settings and data directory setup | `pydantic_settings`, `pathlib` |
| `backend/app/main.py` | FastAPI application factory/startup | `fastapi`, `uvicorn` |
| `backend/app/api/routes/chat.py` | Chat query/history API | `fastapi`, backend schemas/services |
| `backend/app/api/routes/files.py` | File upload/preview/download/clustering API | `fastapi`, `pandas`, `chardet` |
| `backend/app/api/routes/health.py` | Health/root endpoints | `fastapi` |
| `backend/app/services/chat.py` | LangChain dataframe agent | `langchain_google_vertexai`, `langchain_experimental`, `pandas` |
| `backend/app/services/clustering.py` | Embeddings, clustering, summaries | `vertexai`, `pandas`, `numpy`, `sklearn` |
| `backend/app/services/storage.py` | SQLite/Parquet persistence | `aiosqlite`, `pandas`, `pyarrow` |
| `backend/app/schema/chat.py` | Chat Pydantic models | `pydantic` |
| `backend/app/schema/file.py` | File/clustering Pydantic models | `pydantic` |

## 3. Azure/OpenAI usage before migration

Legacy Azure/OpenAI integration appeared in:

1. `backend/app/config.py`
   - `azure_openai_api_key`
   - `azure_openai_endpoint`
   - `azure_openai_deployment`
   - `azure_openai_api_version`
   - `azure_openai_embedding_deployment`
   - `azure_openai_embedding_api_version`

2. `backend/app/services/chat.py`
   - `from langchain_openai import AzureChatOpenAI`
   - `AzureChatOpenAI(...)`

3. `backend/app/services/clustering.py`
   - `from openai import AsyncAzureOpenAI`
   - `self.client.chat.completions.create(...)`
   - `self.client.embeddings.create(...)`
   - `tiktoken.encoding_for_model("text-embedding-3-large")`

4. `backend/requirements1.txt`
   - `azure-core`
   - `azure-identity`
   - `langchain-openai`
   - `openai`
   - `tiktoken`

## 4. Vertex AI replacement map

| Old Azure/OpenAI concept | New Vertex/GCP concept |
| --- | --- |
| `azure_openai_api_key` | Application Default Credentials or mounted service account JSON |
| `azure_openai_endpoint` | Vertex SDK project/location initialization |
| `azure_openai_deployment` | `VERTEX_MODEL_NAME` / `settings.vertex_model_name` |
| `azure_openai_embedding_deployment` | `VERTEX_EMBEDDING_MODEL_NAME` / `settings.vertex_embedding_model_name` |
| `AzureChatOpenAI` | `ChatVertexAI` from `langchain-google-vertexai` |
| `AsyncAzureOpenAI.chat.completions.create` | `GenerativeModel.generate_content` |
| `AsyncAzureOpenAI.embeddings.create` | `TextEmbeddingModel.get_embeddings` |
| OpenAI `tiktoken` batch counting | Conservative Vertex-compatible character/token approximation |

## 5. Preserved function/class signatures and return shapes

The migration keeps the existing public names and signatures used by the backend:

- `ChatService`
- `ChatService.process_query(self, df, query, context=None) -> str`
- `ClusteringService`
- `ClusteringService.embed_batch(self, texts, model="text-embedding-3-small", retries=2)` returns `List[List[float]]`
- `ClusteringService.categorize_and_explain_cluster(self, records)` returns `str`
- `ClusteringService.process_clustering(...)`
- Existing FastAPI route paths and request/response schemas

## 6. Runtime configuration

Backend `.env` should use these GCP variables:

```env
VERTEX_PROJECT_ID=your-gcp-project-id
VERTEX_LOCATION=us-central1
VERTEX_MODEL_NAME=gemini-1.5-pro
VERTEX_EMBEDDING_MODEL_NAME=text-embedding-005
VERTEX_EMBEDDING_MAX_TOKENS=8000
GOOGLE_APPLICATION_CREDENTIALS=/app/credentials/gcp-service-account.json
```

The code also supports VM-attached service-account Application Default Credentials. In that mode, `GOOGLE_APPLICATION_CREDENTIALS` can be omitted if the runtime environment already has ADC.

## 7. Frontend to backend to LLM flow

1. Streamlit frontend sends chat/file requests through `frontend/api_client.py`.
2. FastAPI route receives the request.
3. `StorageService` loads or saves dataframe data.
4. Chat requests call `ChatService.process_query(...)`, which creates a pandas dataframe agent backed by Vertex AI Gemini through LangChain.
5. Clustering requests call `ClusteringService.process_clustering(...)`, which:
   - cleans descriptions,
   - batches descriptions,
   - generates Vertex embeddings,
   - clusters with KMeans,
   - asks Gemini for cluster title/explanation text,
   - saves the final clustered dataframe.

## 8. GCP deployment checklist

- [ ] Create or select a GCP project.
- [ ] Enable Vertex AI API.
- [ ] Create a service account for this application.
- [ ] Grant the service account Vertex AI User permissions.
- [ ] Create a GCP VM or use an existing one.
- [ ] Install Docker and Docker Compose on the VM.
- [ ] Clone or copy this repository to the VM.
- [ ] Choose authentication mode:
  - [ ] Preferred on GCP: attach the service account to the VM and use ADC.
  - [ ] Alternative: place service-account JSON in `credentials/gcp-service-account.json`.
- [ ] Create `backend/.env` from `backend/.env.example`.
- [ ] Set `VERTEX_PROJECT_ID`, `VERTEX_LOCATION`, `VERTEX_MODEL_NAME`, and `VERTEX_EMBEDDING_MODEL_NAME`.
- [ ] Build containers with `docker compose build`.
- [ ] Start containers with `docker compose up -d`.
- [ ] Confirm backend health at `http://<vm-ip>:8000/api/health` or through your reverse proxy.
- [ ] Confirm frontend at `http://<vm-ip>:8501` or through your reverse proxy.
- [ ] Upload a small CSV.
- [ ] Run a dataframe chat query.
- [ ] Run clustering on a small dataset.
- [ ] Review backend logs with `docker compose logs -f backend` if Vertex auth/model calls fail.

## 9. Notes and limitations

- Live Vertex calls require GCP credentials and enabled Vertex AI APIs.
- Gemini responses are not byte-for-byte identical to Azure OpenAI responses, but method signatures and return shapes are preserved.
- The LangChain dataframe agent still executes Python over the dataframe because the previous behavior used `allow_dangerous_code=True`.
