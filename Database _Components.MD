# Database Component Diagrams

The storage system is a hybrid of SQLite metadata and Parquet dataframe files. It is implemented in `backend/app/services/storage.py`.

## Storage Architecture

```mermaid
graph TD
    frontend["Streamlit Frontend"]
    routes["FastAPI Routes"]
    storage["StorageService"]
    chat["ChatService"]
    clustering["ClusteringService"]
    sqlite["SQLite: backend/data/app.db"]
    parquet["Parquet Files: backend/data/datasets/"]
    temp["Temporary Folder: backend/data/temp/"]

    frontend --> routes
    routes --> storage
    routes --> chat
    routes --> clustering
    chat --> storage
    clustering --> storage
    storage --> sqlite
    storage --> parquet
    storage --> temp
```

## SQLite Tables

```mermaid
erDiagram
    DATASETS {
        string dataset_id PK
        string filename
        string upload_date
        int rows
        int columns
        float size_mb
        string description
        string file_path
        string parent_dataset_id
        int is_temporary
        string operation_summary
    }

    CHAT_HISTORY {
        int id PK
        string dataset_id FK
        string role
        string content
        string timestamp
    }

    CHAT_WORKSPACE_STATE {
        string dataset_id PK
        string pending_operation_json
        string updated_at
    }

    DATASETS ||--o{ CHAT_HISTORY : "has messages"
    DATASETS ||--o| CHAT_WORKSPACE_STATE : "has pending operation"
    DATASETS ||--o{ DATASETS : "parent of derived datasets"
```

## Dataset Save And Chat Flow

```mermaid
sequenceDiagram
    participant U as User
    participant F as Frontend
    participant API as FastAPI
    participant S as StorageService
    participant C as ChatService
    participant DB as SQLite
    participant FS as Parquet Files

    U->>F: Upload dataset
    F->>API: POST /api/files/upload
    API->>S: save_dataset()
    S->>FS: Write dataframe parquet
    S->>DB: Insert dataset metadata
    S-->>API: dataset_id
    API-->>F: Upload response

    U->>F: Ask dataset question
    F->>API: POST /api/chat/query
    API->>S: load_dataset()
    S->>DB: Read file path
    S->>FS: Load parquet
    API->>S: get_chat_history()
    API->>C: process_query_workspace()
    C-->>API: answer, metrics, optional derived dataset
    API->>S: save_chat_message()
    API-->>F: Chat response
```

## Temporary Derived Dataset Flow

```mermaid
sequenceDiagram
    participant U as User
    participant F as Frontend
    participant API as FastAPI
    participant C as ChatService
    participant T as DataFrameAnalysisService
    participant S as StorageService

    U->>F: Ask to create/split/calculate a column
    F->>API: POST /api/chat/query
    API->>C: process_query_workspace()
    C->>T: Execute allowed pandas operation
    T-->>C: Modified dataframe
    C->>S: save_dataset(is_temporary=true)
    S-->>C: tmp dataset_id
    C-->>API: answer plus derived_dataset metadata
    API-->>F: Show derived dataset actions
    F-->>U: Use in chat, download, save, or discard
```

## Design Notes

- Original uploaded datasets are not modified by chat transformations.
- Temporary derived datasets use `is_temporary = 1`.
- Saved derived datasets are promoted by setting `is_temporary = 0`.
- Old temporary datasets are cleaned during storage initialization.
- Downloads are generated as CSV from the stored Parquet dataframe.
