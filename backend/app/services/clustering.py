import pandas as pd
import numpy as np
import re
import random
import asyncio
import logging
import warnings
from typing import Optional, Dict, Any
from datetime import datetime
import vertexai
from vertexai.generative_models import GenerativeModel, GenerationConfig
from vertexai.language_models import TextEmbeddingModel
from sklearn.cluster import KMeans
from sklearn.preprocessing import normalize
from sklearn.metrics import silhouette_score
from sklearn.utils import resample
from sklearn.exceptions import ConvergenceWarning
from tqdm import tqdm

from app.config import settings
from app.services.storage import StorageService

logger = logging.getLogger(__name__)

class ClusteringService:
    def __init__(self):
        self.storage = StorageService()
        self.tasks: Dict[str, Dict[str, Any]] = {}
        self.MAX_TOKENS = settings.vertex_embedding_max_tokens
        self.MAX_BATCH_TEXTS = 250
        self.MAX_BATCH_TOKENS = max(1, min(self.MAX_TOKENS, 20000))
        self.MAX_TEXT_TOKENS = max(1, min(1800, int(self.MAX_BATCH_TOKENS * 0.9)))
        self.DEFAULT_EMBEDDING_DIM = 768
        self.client = None
        self.embedding_client = None

    def _ensure_vertex_clients(self):
        """Initialize Vertex clients only when clustering actually needs them."""
        if self.client and self.embedding_client:
            return

        vertexai.init(
            project=settings.vertex_project_id or None,
            location=settings.vertex_location
        )
        self.client = GenerativeModel(settings.vertex_model_name)
        self.embedding_client = TextEmbeddingModel.from_pretrained(
            settings.vertex_embedding_model_name
        )
        
    
    async def create_task(self, task_id: str, dataset_id: str) -> Dict[str, Any]:
        """Create and register a new clustering task"""
        task_info = {
            "task_id": task_id,
            "status": "pending",
            "progress": 0,
            "message": "Task created, preparing to start clustering...",
            "result": None,
            "timestamp": datetime.now().isoformat(),
            "dataset_id": dataset_id
        }
        
        # Register task immediately
        self.tasks[task_id] = task_info
        logger.info(f"Task {task_id} registered successfully")
        return task_info    
    
    
    async def get_task_status(self, task_id: str) -> Optional[Dict[str, Any]]:
        """Get status of a clustering task"""
        task = self.tasks.get(task_id)
        if task:
            logger.debug(f"Task {task_id} found - status: {task['status']}")
        else:
            logger.warning(f"Task {task_id} NOT FOUND. Available tasks: {list(self.tasks.keys())}")
        return task
    
    async def update_task_status(self, task_id: str, status: str, progress: int, 
                                message: str, result: Optional[str] = None):
        """Update task status"""
        self.tasks[task_id] = {
            "task_id": task_id,
            "status": status,
            "progress": progress,
            "message": message,
            "result": result,
            "timestamp": datetime.now().isoformat()
        }
    
    def clean_description(self, text: str) -> str:
        """Clean text description"""
        text = str(text).lower()
        # Remove URLs
        text = re.sub(r'https?://\S+', '', text)
        # Remove line breaks / tabs
        text = re.sub(r'[\r\n\t]', ' ', text)
        # Remove words with digits (e.g. device codes)
        text = re.sub(r'\b\w*\d\w*\b', ' ', text)
        # Remove all remaining non-alphanumerics
        text = re.sub(r'[^a-z ]+', ' ', text)
        # Collapse multiple spaces
        text = re.sub(r'\s+', ' ', text).strip()
        return text
    
    def _estimate_token_count(self, text: str) -> int:
        """Conservative local token estimate used before embedding requests."""
        text = "" if text is None else str(text)
        if not text.strip():
            return 1

        words = text.split()
        char_estimate = len(text) // 4 + 1
        word_estimate = int(len(words) * 1.3) + 1
        return max(1, char_estimate, word_estimate)

    def count_tokens(self, texts):
        """Estimate tokens in text for Vertex AI embedding batching.

        Vertex embedding tokenization differs from OpenAI/tiktoken. This
        conservative approximation keeps batching stable without adding a
        remote token-count call for every row.
        """
        if isinstance(texts, str):
            return self._estimate_token_count(texts)

        return sum(self._estimate_token_count(t) for t in texts)

    def chunk_text_by_tokens(self, text: str, max_tokens: Optional[int] = None):
        """Split one large field into safe embedding chunks."""
        text = "" if text is None else str(text)
        max_tokens = max_tokens or self.MAX_TEXT_TOKENS

        if self.count_tokens(text) <= max_tokens:
            return [text]

        chunks = []
        current_words = []
        current_tokens = 0

        for word in text.split():
            word_tokens = self.count_tokens(word)
            if current_words and current_tokens + word_tokens > max_tokens:
                chunks.append(" ".join(current_words))
                current_words = [word]
                current_tokens = word_tokens
            else:
                current_words.append(word)
                current_tokens += word_tokens

        if current_words:
            chunks.append(" ".join(current_words))

        return chunks or [text[: max_tokens * 4]]

    def prepare_embedding_batches(self, texts):
        """Create embedding batches that respect text count and token limits."""
        batches = []
        current_batch = []
        current_tokens = 0
        chunk_count = 0

        for row_index, text in enumerate(texts):
            for chunk_index, chunk in enumerate(self.chunk_text_by_tokens(text)):
                chunk_tokens = self.count_tokens(chunk)
                item = {
                    "row_index": row_index,
                    "chunk_index": chunk_index,
                    "text": chunk,
                    "tokens": chunk_tokens
                }

                batch_is_full = len(current_batch) >= self.MAX_BATCH_TEXTS
                token_limit_hit = current_batch and current_tokens + chunk_tokens > self.MAX_BATCH_TOKENS

                if batch_is_full or token_limit_hit:
                    batches.append(current_batch)
                    current_batch = []
                    current_tokens = 0

                current_batch.append(item)
                current_tokens += chunk_tokens
                chunk_count += 1

        if current_batch:
            batches.append(current_batch)

        logger.info(
            "Prepared %s embedding chunks from %s rows into %s batches "
            "(max_text_tokens=%s, max_batch_tokens=%s, max_batch_texts=%s)",
            chunk_count,
            len(texts),
            len(batches),
            self.MAX_TEXT_TOKENS,
            self.MAX_BATCH_TOKENS,
            self.MAX_BATCH_TEXTS
        )
        return batches

    def _average_embeddings(self, embeddings):
        """Average chunk vectors into one row vector."""
        valid_embeddings = [emb for emb in embeddings if emb]
        if not valid_embeddings:
            return None

        return np.asarray(valid_embeddings, dtype=float).mean(axis=0).tolist()
    
    async def calculate_optimal_batch_size(self, texts):
        """Calculate optimal batch size based on token analysis"""
        if not texts:
            return 1

        # Sample texts to estimate average tokens
        sample_size = min(100, len(texts))
        sample_texts = texts[:sample_size]
        
        # Calculate average estimated tokens per text using the Vertex-compatible
        # approximation from count_tokens().
        total_tokens = self.count_tokens(sample_texts)
        avg_tokens_per_text = total_tokens / len(sample_texts)
        
        # Calculate safe batch size (leave 10% buffer)
        safe_batch_size = int((self.MAX_BATCH_TOKENS * 0.9) / avg_tokens_per_text)
        
        # Ensure reasonable bounds
        batch_size = max(1, min(safe_batch_size, self.MAX_BATCH_TEXTS))
        
        logger.info(f"Calculated optimal batch size: {batch_size} (avg tokens per text: {avg_tokens_per_text:.1f})")
        return batch_size
    
    async def embed_batch(self, texts, model="text-embedding-3-small", retries=2):
        """Embed a batch of texts"""
        # filter empty
        texts = [t if t is not None else "" for t in texts]
        if not texts:
            return []

        embedding_batches = self.prepare_embedding_batches(texts)
        row_embeddings = [[] for _ in texts]

        for batch in embedding_batches:
            batch_texts = [item["text"] for item in batch]
            batch_embeddings = await self._embed_batch_request(batch_texts, retries=retries)
            for item, embedding in zip(batch, batch_embeddings):
                row_embeddings[item["row_index"]].append(embedding)

        averaged = [self._average_embeddings(embeddings) for embeddings in row_embeddings]
        first_embedding = next((embedding for embedding in averaged if embedding), None)
        fallback_dim = len(first_embedding) if first_embedding else self.DEFAULT_EMBEDDING_DIM
        return [embedding or [0.0] * fallback_dim for embedding in averaged]

    async def _embed_batch_request(self, texts, retries=2):
        """Send one already-planned batch to Vertex embeddings."""
        # try embedding
        for attempt in range(retries + 1):
            try:
                self._ensure_vertex_clients()
                # Add small delay to respect rate limits
                if attempt > 0:
                    await asyncio.sleep(0.5)
                
                # Use Vertex AI embeddings and keep the old return shape:
                # List[List[float]].
                response = await asyncio.to_thread(
                    self.embedding_client.get_embeddings,
                    texts
                )
                return [embedding.values for embedding in response]
            except Exception as e:
                if attempt < retries and len(texts) > 1:
                    try:
                        mid = len(texts) // 2
                        emb1 = await self._embed_batch_request(texts[:mid], retries)
                        emb2 = await self._embed_batch_request(texts[mid:], retries)
                        return emb1 + emb2
                    except Exception:
                        pass
                wait = 2 ** attempt
                logger.warning(f"[Attempt {attempt+1}] Error: {e}. Retrying in {wait}s...")
                if attempt < retries:
                    await asyncio.sleep(wait)
        
        raise RuntimeError(f"Batch embedding failed for {len(texts)} texts after {retries + 1} attempts")
    
    async def categorize_and_explain_cluster(self, records):
        """Generate cluster title and explanation using LLM"""
        sample_size = min(40, len(records))
        random_sample = random.sample(records, sample_size)
        text_sample = "\n".join(f"ID {r['number']}: {r['clean_desc']}" for r in random_sample)
        total_records = len(records)
        
        system_prompt = (
            "You are **ClusterNameBot**, an Business Consulting Assistant for ServiceNow.\n\n"  
            "Your job is to look at a batch of ticket descriptions all belonging to the same cluster and give that cluster.\n\n"
            "Please do the following:\n"
            "1. Assign a **short, descriptive title** for this cluster (2-5 words max).\n"
            "2. Do not use markdown just simple text.\n"
            "3. Give a brief explanation of **why** you chose this title, highlighting any recurring themes, language or keywords.\n\n"
            "Avoid generic names like 'Cluster 1' or 'Miscellaneous'. Make the title informative.\n\n"
            "Avoid duplicates titles names. Make the title informative.\n\n"
            "Format your output as:\n"
            "Title: <your title>\n"
            "Explanation: <your reasoning>\n"
            "Detailed Analysis: <common pain points and relationships>\n"
            "Five Top Issues: <reason with context given by the examples>"
        )

        user_prompt = (
            f"Total records received: {total_records}.\n\n"
            "Here are sample Records (Incident ID and description) from a single cluster:\n\n"
            f"{text_sample}\n\n"
            "Where possible, include in your explanation references to the incident IDs to indicate the source of your insights."
        )

        # Use Vertex AI Gemini and keep the old return shape as a plain string.
        self._ensure_vertex_clients()
        prompt = (
            f"System instructions:\n{system_prompt}\n\n"
            f"User request:\n{user_prompt}"
        )
        response = await asyncio.to_thread(
            self.client.generate_content,
            prompt,
            generation_config=GenerationConfig(temperature=0.3)
        )

        return response.text
    
    async def process_clustering(self, task_id: str, dataset_id: str, df: pd.DataFrame,
                               description_column: str, number_column: Optional[str],
                               n_clusters: int = 5):
        """Main clustering process"""
        parquet_path = None  # Track intermediate file for cleanup
        
        try:
            # Step 1: Clean descriptions
            await self.update_task_status(task_id, "processing", 10, "Starting clustering analysis......")
            logger.info(f"Task {task_id}: Starting clustering for dataset {dataset_id}")
            
            df['clean_desc'] = df[description_column].apply(self.clean_description)
            df_clean = df.drop(columns=[description_column])
            
            # Drop empty descriptions
            mask = df_clean['clean_desc'].astype(str).str.strip() != ""
            df_clean = df_clean.loc[mask].reset_index(drop=True)
            if df_clean.empty:
                raise ValueError("No valid text found in the selected description column after cleaning.")
            
            # Step 2: Generate embeddings
            await self.update_task_status(task_id, "processing", 10, "Generating embeddings...")
            texts = df_clean['clean_desc'].tolist()
            # FIX: Calculate optimal batch size based on actual token counts
            batch_size = await self.calculate_optimal_batch_size(texts)
            all_embeddings = []
            
            total_batches = (len(texts) + batch_size - 1) // batch_size
            processed_batches = 0
            
            for start in range(0, len(texts), batch_size):
                batch = texts[start: start + batch_size]
                try:
                    embs = await self.embed_batch(batch)
                    all_embeddings.extend(embs)
                    logger.info(f"Successfully processed batch {processed_batches + 1}/{total_batches} with {len(batch)} texts")
                except Exception as e:
                    logger.error(f"Batch embedding failed: {e}")
                    # Use zero vectors as fallback
                    dim = len(all_embeddings[0]) if all_embeddings else 1536
                    all_embeddings.extend([[0.0] * dim for _ in batch])
                
                processed_batches += 1
                progress = 30 + int((processed_batches / total_batches) * 40)
                await self.update_task_status(
                    task_id, "processing", progress,
                    f"Generating embeddings... {processed_batches}/{total_batches} batches"
                )
            
            df_clean['embedding'] = all_embeddings
            
            # Step 3: Clustering
            await self.update_task_status(task_id, "processing", 65, "Performing clustering...")
            X = np.vstack(df_clean['embedding'].values)
            X_norm = normalize(X, norm='l2')
            distinct_points = len(np.unique(X_norm, axis=0))
            max_possible_clusters = max(1, min(len(X_norm), distinct_points))
            
            # Find optimal clusters using silhouette score
            if n_clusters == 0:  # Auto-detect
                await self.update_task_status(task_id, "processing", 70, "Finding optimal clusters...")
                sil_scores = []
                sample_size = min(5000, len(X_norm))

                if max_possible_clusters < 2:
                    n_clusters = 1
                else:
                    for k in range(2, min(10, max_possible_clusters) + 1):
                        with warnings.catch_warnings():
                            warnings.simplefilter("ignore", ConvergenceWarning)
                            km = KMeans(n_clusters=k, random_state=42, n_init=10)
                            labels = km.fit_predict(X_norm)

                        if len(set(labels)) < 2:
                            continue

                        X_sample, labels_sample = resample(X_norm, labels, n_samples=sample_size, random_state=42)
                        score = silhouette_score(X_sample, labels_sample)
                        sil_scores.append((k, score))

                    # Choose k with highest silhouette score, or fall back safely.
                    n_clusters = max(sil_scores, key=lambda x: x[1])[0] if sil_scores else max_possible_clusters
                logger.info(f"Auto-detected optimal clusters: {n_clusters}")
            else:
                requested_clusters = n_clusters
                n_clusters = max(1, min(n_clusters, max_possible_clusters))
                if n_clusters != requested_clusters:
                    logger.info(
                        "Adjusted requested clusters from %s to %s because only %s distinct embedding points exist",
                        requested_clusters,
                        n_clusters,
                        max_possible_clusters
                    )
            
            # Perform final clustering
            if n_clusters == 1:
                labels = np.zeros(len(X_norm), dtype=int)
            else:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", ConvergenceWarning)
                    kmeans = KMeans(n_clusters=n_clusters, random_state=42, n_init=10)
                    labels = kmeans.fit_predict(X_norm)
            df_clean['cluster'] = labels
            
            ## Step 4: Save intermediate clustering data as parquet to preserve data types
            await self.update_task_status(task_id, "processing", 75, "Saving intermediate clustering data...")
            
            # Generate intermediate parquet filename
            original_filename = await self.storage.get_dataset_filename(dataset_id)
            intermediate_filename = f"clustering_intermediate_{original_filename.replace('.csv', '.parquet')}"
            
            # Save as parquet to preserve embeddings and cluster data
            parquet_path = f"data/{intermediate_filename}"
            df_clean.to_parquet(parquet_path, index=False)
            logger.info(f"Saved intermediate clustering data to {parquet_path}")
            
            # Step 5: Generate cluster explanations
            await self.update_task_status(task_id, "processing", 80, "Generating cluster insights...")
            
            # Use number_column if provided, otherwise use index
            if number_column and number_column in df_clean.columns:
                id_column = number_column
            else:
                df_clean['number'] = df_clean.index
                id_column = 'number'
            
            cluster_summaries = {}
            total_clusters = len(df_clean['cluster'].unique())
            processed_clusters = 0
            
            for cluster_label in sorted(df_clean['cluster'].unique()):
                records = df_clean[df_clean['cluster'] == cluster_label][[id_column, 'clean_desc']].to_dict('records')
                summary_text = await self.categorize_and_explain_cluster(records)
                
                # Parse response
                title_match = re.search(r'Title:\s*(.*?)\n', summary_text)
                explanation_match = re.search(r'Explanation:\s*(.*?)(?=\n(?:Detailed Analysis:|Five Top Issues:|$))', 
                                            summary_text, re.DOTALL)
                detailed_match = re.search(r'Detailed Analysis:\s*(.*?)(?=\n(?:Five Top Issues:|$))', 
                                         summary_text, re.DOTALL)
                issues_match = re.search(r'Five Top Issues:\s*(.*)', summary_text, re.DOTALL)
                
                cluster_summaries[cluster_label] = {
                    'title': title_match.group(1).strip() if title_match else f'Cluster {cluster_label}',
                    'explanation': explanation_match.group(1).strip() if explanation_match else 'N/A',
                    'detailed_analysis': detailed_match.group(1).strip() if detailed_match else 'N/A',
                    'Five_Top_Issues': issues_match.group(1).strip() if issues_match else 'N/A'
                }
                
                processed_clusters += 1
                progress = 80 + int((processed_clusters / total_clusters) * 15)
                await self.update_task_status(
                    task_id, "processing", progress,
                    f"Analyzing clusters... {processed_clusters}/{total_clusters}"
                )
            
            # Map summaries back to dataframe
            df_clean['cluster_title'] = df_clean['cluster'].map(lambda x: cluster_summaries[x]['title'])
            df_clean['cluster_explanation'] = df_clean['cluster'].map(lambda x: cluster_summaries[x]['explanation'])
            df_clean['detailed_analysis'] = df_clean['cluster'].map(lambda x: cluster_summaries[x]['detailed_analysis'])
            df_clean['Five_Top_Issues'] = df_clean['cluster'].map(lambda x: cluster_summaries[x]['Five_Top_Issues'])
            
            # Step 6: Prepare final dataset by removing embeddings column for CSV export
            await self.update_task_status(task_id, "processing", 95, "Preparing final results...")
            
            # Remove embedding column for final CSV (keep all other cluster data)
            df_final = df_clean.drop(columns=['embedding'])
            
            # Generate filename
            #original_filename = await self.storage.get_dataset_filename(dataset_id)
            result_filename = f"clustered_{original_filename}"
            result_dataset_id = await self.storage.save_dataset(
                df_final, 
                result_filename,
                f"Clustered analysis of {original_filename} with {n_clusters} clusters"
            )
            
            # Step 7: Clean up intermediate parquet file
            if parquet_path:
                try:
                    import os
                    os.remove(parquet_path)
                    logger.info(f"Successfully cleaned up intermediate file: {parquet_path}")
                except Exception as cleanup_error:
                    logger.warning(f"Failed to cleanup intermediate file {parquet_path}: {cleanup_error}")
            
            # Complete
            await self.update_task_status(
                task_id, "completed", 100,
                f"Clustering completed! Found {n_clusters} clusters.",
                result_dataset_id
            )
            
            logger.info(f"Task {task_id}: Clustering completed successfully")
            
        except Exception as e:
            logger.error(f"Task {task_id}: Clustering failed - {str(e)}")
            await self.update_task_status(
                task_id, "failed", 0,
                f"Clustering failed: {str(e)}"
            )
            
            # Clean up intermediate file even on failure
            if parquet_path:
                try:
                    import os
                    os.remove(parquet_path)
                    logger.info(f"Cleaned up intermediate file after failure: {parquet_path}")
                except Exception as cleanup_error:
                    logger.warning(f"Failed to cleanup intermediate file after failure: {cleanup_error}")
            
            await self.update_task_status(
                task_id, "failed", 0,
                f"Clustering failed: {str(e)}"
            )
