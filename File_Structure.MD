# Project Structure Diagram

This file shows the current project layout and the purpose of the key folders/files.

```plaintext
WORK1/
|-- backend/
|   |-- app/
|   |   |-- api/
|   |   |   `-- routes/
|   |   |       |-- chat.py              # Chat query/history endpoints
|   |   |       |-- files.py             # Upload, list, preview, download, save, delete, clustering
|   |   |       `-- health.py            # Health endpoints
|   |   |-- schema/
|   |   |   |-- chat.py                  # Chat request/response models
|   |   |   `-- file.py                  # File and clustering response models
|   |   |-- services/
|   |   |   |-- chat.py                  # Chat routing coordinator
|   |   |   |-- pandasai_analyst.py      # PandasAI Agent, pandasql, numeric cleanup, chart capture
|   |   |   |-- dataframe_analysis.py    # Safe deterministic dataframe tools
|   |   |   |-- clustering.py            # Vertex embeddings, KMeans, Gemini summaries
|   |   |   `-- storage.py               # SQLite metadata plus Parquet persistence
|   |   |-- utils/
|   |   |   `-- logging.py               # Logging setup
|   |   |-- config.py                    # Environment and runtime settings
|   |   `-- main.py                      # FastAPI application entrypoint
|   |-- data/
|   |   |-- app.db                       # SQLite database
|   |   |-- datasets/                    # Persisted Parquet datasets
|   |   `-- temp/                        # Temporary runtime files
|   |-- dockerfile                       # Backend image
|   `-- requirements1.txt                # Backend direct dependencies
|
|-- frontend/
|   |-- app_pages/
|   |   |-- home.py                      # Home page
|   |   |-- files.py                     # Dataset management and clustering UI
|   |   |-- chat.py                      # Chat UI, table/chart rendering, derived dataset actions
|   |   `-- cag.py                       # Additional app page
|   |-- utils/
|   |   `-- steamlit_style.py            # Streamlit styling helpers
|   |-- api_client.py                    # Backend HTTP client
|   |-- config.py                        # Frontend settings
|   |-- main.py                          # Streamlit entrypoint
|   |-- dockerfile                       # Frontend image
|   `-- requirements1.txt                # Frontend direct dependencies
|
|-- credentials/
|   `-- gcp-service-account.json         # Local Google service account key, not for Git
|
|-- docker-compose.yml                   # Backend/frontend orchestration
|-- README_DEPLOYMENT.md                 # Local and cloud runbook
|-- MIGRATION_NOTES.md                   # Current migration architecture notes
|-- Codebase _Structure.md               # Detailed structure report
|-- Database_Analysis.md                 # Storage implementation details
|-- Database_HL_Analysis.md              # High-level storage overview
|-- Database _Components.MD              # Storage component diagrams
|-- File_Structure.MD                    # This file
`-- README.MD                            # Architecture diagram
```

## Key Flow

1. Streamlit sends requests through `frontend/api_client.py`.
2. FastAPI routes receive file, chat, health, and clustering requests.
3. `StorageService` loads or saves datasets.
4. `ChatService` routes analysis to deterministic pandas tools, read-only pandasql, or PandasAI.
5. `ClusteringService` uses Vertex embeddings and Gemini summaries.
6. Frontend renders returned answers, dataframes, charts, and derived dataset actions.
