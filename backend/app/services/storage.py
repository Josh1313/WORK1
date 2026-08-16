import os
import json
import aiosqlite
import pandas as pd
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Optional
import asyncio
import logging

from app.config import settings
from app.schema.file import FileInfo

logger = logging.getLogger(__name__)

class StorageService:
    """Handle all storage operations using SQLite"""
    
    def __init__(self):
        self.db_path = settings.data_dir / "app.db"
        self.datasets_dir = settings.data_dir / "datasets"
        
    async def initialize(self):
        """Initialize the storage system"""
        # Create directories
        self.datasets_dir.mkdir(exist_ok=True)
        
        # Initialize database
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("""
                CREATE TABLE IF NOT EXISTS datasets (
                    dataset_id TEXT PRIMARY KEY,
                    filename TEXT NOT NULL,
                    upload_date TEXT NOT NULL,
                    rows INTEGER NOT NULL,
                    columns INTEGER NOT NULL,
                    size_mb REAL NOT NULL,
                    description TEXT,
                    file_path TEXT NOT NULL
                )
            """)

            await self._ensure_dataset_metadata_columns(db)
            
            await db.execute("""
                CREATE TABLE IF NOT EXISTS chat_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    dataset_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    FOREIGN KEY (dataset_id) REFERENCES datasets (dataset_id)
                )
            """)

            await db.execute("""
                CREATE TABLE IF NOT EXISTS chat_workspace_state (
                    dataset_id TEXT PRIMARY KEY,
                    pending_operation_json TEXT,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (dataset_id) REFERENCES datasets (dataset_id)
                )
            """)
            
            await db.commit()
            
        logger.info("Storage system initialized")
        await self.cleanup_temporary_datasets()

    async def _ensure_dataset_metadata_columns(self, db: aiosqlite.Connection):
        cursor = await db.execute("PRAGMA table_info(datasets)")
        existing_columns = {row[1] for row in await cursor.fetchall()}
        migrations = {
            "parent_dataset_id": "ALTER TABLE datasets ADD COLUMN parent_dataset_id TEXT",
            "is_temporary": "ALTER TABLE datasets ADD COLUMN is_temporary INTEGER NOT NULL DEFAULT 0",
            "operation_summary": "ALTER TABLE datasets ADD COLUMN operation_summary TEXT",
        }
        for column, statement in migrations.items():
            if column not in existing_columns:
                await db.execute(statement)
    
    async def save_dataset(
        self,
        df: pd.DataFrame,
        filename: str,
        description: Optional[str] = None,
        parent_dataset_id: Optional[str] = None,
        is_temporary: bool = False,
        operation_summary: Optional[str] = None
    ) -> str:
        """Save dataset to storage"""
        df = df.copy()
        df.columns = df.columns.map(str)

        # Generate unique ID
        safe_filename = filename.replace(".", "_").replace("/", "_").replace("\\", "_").replace(" ", "_")
        prefix = "tmp_" if is_temporary else ""
        dataset_id = f"{prefix}{datetime.now().strftime('%Y%m%d_%H%M%S')}_{safe_filename}"
        file_path = self.datasets_dir / f"{dataset_id}.parquet"
        
        # Save DataFrame
        df.to_parquet(file_path, engine='pyarrow', index=False)
        
        # Save metadata
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("""
                INSERT INTO datasets (
                    dataset_id, filename, upload_date, rows, columns, size_mb, description, file_path,
                    parent_dataset_id, is_temporary, operation_summary
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                dataset_id,
                filename,
                datetime.now().isoformat(),
                len(df),
                len(df.columns),
                file_path.stat().st_size / (1024 * 1024),
                description,
                str(file_path),
                parent_dataset_id,
                1 if is_temporary else 0,
                operation_summary
            ))
            await db.commit()
        
        logger.info(f"Dataset saved: {dataset_id}")
        return dataset_id
    
    async def load_dataset(self, dataset_id: str) -> Optional[pd.DataFrame]:
        """Load dataset from storage"""
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "SELECT file_path FROM datasets WHERE dataset_id = ?",
                (dataset_id,)
            )
            row = await cursor.fetchone()
            
            if row:
                file_path = Path(row[0])
                if file_path.exists():
                    df = pd.read_parquet(file_path)
                    df.columns = df.columns.map(str)
                    return df
        
        return None
    
    async def list_datasets(self) -> List[FileInfo]:
        """List all datasets"""
        datasets = []
        
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute("""
                SELECT dataset_id, filename, upload_date, rows, columns, size_mb, description,
                       parent_dataset_id, is_temporary, operation_summary
                FROM datasets
                ORDER BY upload_date DESC
            """)
            
            async for row in cursor:
                datasets.append(FileInfo(
                    dataset_id=row[0],
                    filename=row[1],
                    upload_date=datetime.fromisoformat(row[2]),
                    rows=row[3],
                    columns=row[4],
                    size_mb=row[5],
                    description=row[6],
                    parent_dataset_id=row[7],
                    is_temporary=bool(row[8]),
                    operation_summary=row[9]
                ))
        
        return datasets
    
    async def delete_dataset(self, dataset_id: str) -> bool:
        """Delete dataset from storage"""
        async with aiosqlite.connect(self.db_path) as db:
            # Get file path
            cursor = await db.execute(
                "SELECT file_path FROM datasets WHERE dataset_id = ?",
                (dataset_id,)
            )
            row = await cursor.fetchone()
            
            if row:
                # Delete file
                file_path = Path(row[0])
                if file_path.exists():
                    file_path.unlink()
                
                # Delete from database
                await db.execute("DELETE FROM datasets WHERE dataset_id = ?", (dataset_id,))
                await db.execute("DELETE FROM chat_history WHERE dataset_id = ?", (dataset_id,))
                await db.commit()
                
                logger.info(f"Dataset deleted: {dataset_id}")
                return True
        
        return False
    
    async def save_chat_message(self, dataset_id: str, role: str, content: str):
        """Save chat message to history"""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("""
                INSERT INTO chat_history (dataset_id, role, content, timestamp)
                VALUES (?, ?, ?, ?)
            """, (dataset_id, role, content, datetime.now().isoformat()))
            await db.commit()
    
    async def get_chat_history(self, dataset_id: str) -> List[dict]:
        """Get chat history for a dataset"""
        messages = []
        
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute("""
                SELECT role, content, timestamp
                FROM chat_history
                WHERE dataset_id = ?
                ORDER BY timestamp
            """, (dataset_id,))
            
            async for row in cursor:
                messages.append({
                    "role": row[0],
                    "content": row[1],
                    "timestamp": row[2]
                })
        
        return messages
    
    async def clear_chat_history(self, dataset_id: str):
        """Clear chat history for a dataset"""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("DELETE FROM chat_history WHERE dataset_id = ?", (dataset_id,))
            await db.execute("DELETE FROM chat_workspace_state WHERE dataset_id = ?", (dataset_id,))
            await db.commit()

    async def get_pending_operation(self, dataset_id: str) -> Optional[dict]:
        """Get the pending chat operation for a dataset, if any."""
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "SELECT pending_operation_json FROM chat_workspace_state WHERE dataset_id = ?",
                (dataset_id,)
            )
            row = await cursor.fetchone()
            if not row or not row[0]:
                return None
            try:
                return json.loads(row[0])
            except json.JSONDecodeError:
                logger.warning("Invalid pending operation JSON for dataset %s", dataset_id)
                return None

    async def set_pending_operation(self, dataset_id: str, pending_operation: Optional[dict]):
        """Persist or clear the pending chat operation for a dataset."""
        async with aiosqlite.connect(self.db_path) as db:
            if not pending_operation:
                await db.execute(
                    "DELETE FROM chat_workspace_state WHERE dataset_id = ?",
                    (dataset_id,)
                )
            else:
                await db.execute("""
                    INSERT INTO chat_workspace_state (dataset_id, pending_operation_json, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(dataset_id) DO UPDATE SET
                        pending_operation_json = excluded.pending_operation_json,
                        updated_at = excluded.updated_at
                """, (
                    dataset_id,
                    json.dumps(pending_operation, ensure_ascii=False),
                    datetime.now().isoformat()
                ))
            await db.commit()

    async def mark_dataset_permanent(self, dataset_id: str) -> bool:
        """Promote a temporary derived dataset to a permanent dataset."""
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "SELECT dataset_id FROM datasets WHERE dataset_id = ?",
                (dataset_id,)
            )
            row = await cursor.fetchone()
            if not row:
                return False

            await db.execute(
                "UPDATE datasets SET is_temporary = 0 WHERE dataset_id = ?",
                (dataset_id,)
            )
            await db.commit()
            logger.info(f"Dataset marked permanent: {dataset_id}")
            return True

    async def cleanup_temporary_datasets(self, older_than_hours: int = 24):
        """Delete temporary derived datasets older than the configured TTL."""
        cutoff = datetime.now() - timedelta(hours=older_than_hours)
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "SELECT dataset_id FROM datasets WHERE is_temporary = 1 AND upload_date < ?",
                (cutoff.isoformat(),)
            )
            rows = await cursor.fetchall()

        for row in rows:
            await self.delete_dataset(row[0])
    
    async def cleanup(self):
        """Cleanup resources"""
        logger.info("Storage cleanup completed")
        
    

    async def get_dataset_filename(self, dataset_id: str) -> Optional[str]:
        """Get original filename for a dataset"""
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "SELECT filename FROM datasets WHERE dataset_id = ?",
                (dataset_id,)
            )
            row = await cursor.fetchone()
            return row[0] if row else None    
