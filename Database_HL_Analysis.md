# Database High-Level Analysis

The database and storage component is managed by `backend/app/services/storage.py`. It combines SQLite metadata with Parquet dataset files.

## Responsibilities

Storage is responsible for:

- Saving uploaded datasets.
- Loading datasets by `dataset_id`.
- Listing datasets and metadata.
- Deleting datasets and related chat history.
- Saving and retrieving chat history per dataset.
- Persisting pending chat operations.
- Creating temporary derived datasets.
- Promoting temporary datasets to permanent datasets.
- Cleaning temporary datasets older than the configured TTL.

## Storage Technologies

- SQLite stores metadata and chat state.
- `aiosqlite` provides async database access.
- pandas and pyarrow store dataframe contents as Parquet files.
- No SQLAlchemy ORM is used.

## Main Runtime Files

- `backend/data/app.db`: SQLite database.
- `backend/data/datasets/*.parquet`: persisted datasets.
- `backend/data/temp/`: temporary runtime folder.

## Main Tables

### datasets

Stores dataset metadata and lineage.

Important columns:

- `dataset_id`
- `filename`
- `upload_date`
- `rows`
- `columns`
- `size_mb`
- `description`
- `file_path`
- `parent_dataset_id`
- `is_temporary`
- `operation_summary`

Temporary derived datasets use `is_temporary = 1` and normally have a `parent_dataset_id`.

### chat_history

Stores chat messages linked to a dataset.

Important columns:

- `id`
- `dataset_id`
- `role`
- `content`
- `timestamp`

This gives the chat page persistent context after refresh/reload.

### chat_workspace_state

Stores a pending chat operation for a dataset.

Important columns:

- `dataset_id`
- `pending_operation_json`
- `updated_at`

This lets the assistant ask for confirmation before applying certain dataframe-changing actions.

## Dataset Lifecycle

1. User uploads a CSV or Excel file.
2. Backend saves the dataframe as Parquet.
3. Backend inserts metadata into `datasets`.
4. User can preview, chat, cluster, download, or delete the dataset.
5. If chat creates or modifies fields, backend saves a temporary derived dataset instead of changing the original.
6. User can use the derived dataset in chat, download it, save it permanently, or discard it.
7. Cleanup removes old temporary datasets.

## Chat And Storage Interaction

Chat endpoints use storage for:

- Loading the active dataframe.
- Reading recent chat history.
- Saving user and assistant messages.
- Reading and updating pending operation state.
- Saving temporary derived datasets for dataframe-changing chat actions.

Original uploaded datasets remain immutable during chat-created transformations.
