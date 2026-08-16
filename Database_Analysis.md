# Database Component Analysis

This document describes the current storage implementation in `backend/app/services/storage.py`.

## Architecture

The app uses a simple storage service instead of an ORM.

- Dataset contents are stored as Parquet files.
- Dataset metadata is stored in SQLite.
- Chat history is stored in SQLite.
- Pending chat workspace state is stored in SQLite.
- Temporary derived datasets are tracked in the same `datasets` table as normal datasets.

This design keeps dataframe operations fast while preserving enough metadata for the UI and chat workflow.

## StorageService

`StorageService` is the central class for persistence.

Main methods:

- `initialize()`: creates directories and SQLite tables, applies metadata-column upgrades, and cleans old temporary datasets.
- `save_dataset(...)`: saves a dataframe as Parquet and inserts dataset metadata.
- `load_dataset(dataset_id)`: loads a dataframe from its Parquet file.
- `list_datasets()`: returns dataset metadata for the frontend.
- `delete_dataset(dataset_id)`: deletes the Parquet file, dataset row, and chat history.
- `save_chat_message(dataset_id, role, content)`: appends a chat message.
- `get_chat_history(dataset_id)`: returns chat history for a dataset.
- `clear_chat_history(dataset_id)`: clears chat history and pending workspace state.
- `get_pending_operation(dataset_id)`: returns pending operation state for chat confirmations.
- `set_pending_operation(dataset_id, pending_operation)`: persists or clears pending operation state.
- `mark_dataset_permanent(dataset_id)`: promotes a temporary derived dataset.
- `cleanup_temporary_datasets(older_than_hours=24)`: deletes old temporary datasets.
- `get_dataset_filename(dataset_id)`: returns the stored filename.

## SQLite Schema

### datasets

The `datasets` table stores both original uploads and derived datasets.

Columns:

- `dataset_id TEXT PRIMARY KEY`
- `filename TEXT NOT NULL`
- `upload_date TEXT NOT NULL`
- `rows INTEGER NOT NULL`
- `columns INTEGER NOT NULL`
- `size_mb REAL NOT NULL`
- `description TEXT`
- `file_path TEXT NOT NULL`
- `parent_dataset_id TEXT`
- `is_temporary INTEGER NOT NULL DEFAULT 0`
- `operation_summary TEXT`

Compatibility note: `StorageService.initialize()` adds `parent_dataset_id`, `is_temporary`, and `operation_summary` if an older database does not have them.

### chat_history

The `chat_history` table stores persisted conversation messages.

Columns:

- `id INTEGER PRIMARY KEY AUTOINCREMENT`
- `dataset_id TEXT NOT NULL`
- `role TEXT NOT NULL`
- `content TEXT NOT NULL`
- `timestamp TEXT NOT NULL`

### chat_workspace_state

The `chat_workspace_state` table stores pending operations for chat workflows.

Columns:

- `dataset_id TEXT PRIMARY KEY`
- `pending_operation_json TEXT`
- `updated_at TEXT NOT NULL`

## Temporary Derived Dataset Behavior

When chat creates a new field or modifies a dataframe:

1. The original dataframe is copied.
2. The allowed pandas operation is applied locally.
3. The result is saved as a new temporary dataset.
4. `parent_dataset_id` points to the original dataset.
5. `is_temporary` is set to `1`.
6. `operation_summary` explains how it was created.

Temporary dataset IDs are prefixed with `tmp_`.

The frontend can then:

- Use the derived dataset in chat.
- Download it as CSV.
- Save it permanently.
- Discard it.

## File Storage

Each dataset is saved as:

```text
backend/data/datasets/{dataset_id}.parquet
```

Downloads are generated as CSV from the loaded dataframe, so both original and derived datasets can be downloaded through the same endpoint.

## Chat Memory

There are two layers of chat continuity:

- SQLite `chat_history` persists messages per dataset.
- PandasAI keeps an in-memory Agent cache per dataset while the backend process is alive.

When the backend restarts, PandasAI in-memory Agent state is lost, but the prompt is rebuilt using recent persisted chat history.

## Cleanup

`cleanup_temporary_datasets(older_than_hours=24)` deletes old temporary datasets and their Parquet files.

This cleanup runs during storage initialization, keeping temporary chat-created datasets from growing forever.

## Operational Notes

- The database is file-based and local to the backend container volume/path.
- No ORM migrations are used.
- Schema upgrades are handled in `StorageService.initialize()`.
- For production, back up both `backend/data/app.db` and `backend/data/datasets/`.
