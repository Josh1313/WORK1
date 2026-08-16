# System Architecture Diagram

```mermaid
graph TD
    user["User"]

    subgraph frontend["Frontend: Streamlit"]
        ui["Pages: Home, Files, Chat"]
        api_client["Backend API Client"]
        table_renderer["Table And Chart Rendering"]
        derived_actions["Derived Dataset Actions"]
        ui --> api_client
        ui --> table_renderer
        ui --> derived_actions
    end

    subgraph backend["Backend: FastAPI"]
        routes["API Routes"]
        chat["ChatService"]
        safe_tools["DataFrameAnalysisService"]
        analyst["PandasAIAnalystService"]
        clustering["ClusteringService"]
        storage["StorageService"]
        routes --> chat
        routes --> clustering
        routes --> storage
        chat --> safe_tools
        chat --> analyst
        chat --> storage
        clustering --> storage
    end

    subgraph local_exec["Local Backend Execution"]
        pandas["pandas / numpy"]
        pandasql["read-only pandasql"]
        matplotlib["Matplotlib Agg Chart Capture"]
    end

    subgraph persistence["Persistence"]
        sqlite["SQLite app.db"]
        parquet["Parquet Datasets"]
    end

    subgraph google["Google Cloud Vertex AI"]
        gemini["Gemini via LiteLLM"]
        embeddings["Text Embeddings"]
    end

    user --> ui
    api_client --> routes
    safe_tools --> pandas
    analyst --> pandas
    analyst --> pandasql
    analyst --> matplotlib
    analyst --> gemini
    clustering --> embeddings
    clustering --> gemini
    storage --> sqlite
    storage --> parquet
```

## Current Architecture Summary

The application is a Dockerized data analysis workspace for non-technical ITSM and ServiceNow users.

- Streamlit provides the user interface.
- FastAPI provides dataset, chat, health, and clustering APIs.
- Chat uses local dataframe execution through PandasAI, pandas, and pandasql.
- Dataset-changing actions use controlled backend pandas tools and create temporary derived datasets.
- Google Vertex AI provides Gemini model calls and text embeddings.
- SQLite stores metadata, chat history, and pending operation state.
- Parquet stores uploaded and derived datasets.

Gemini remote code execution and the old LangChain dataframe agent are not part of the current chat path.
