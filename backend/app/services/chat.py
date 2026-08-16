import asyncio
import logging
import re
from typing import Optional

import pandas as pd

from app.config import settings
from app.services.dataframe_analysis import AnalysisResult, DataFrameAnalysisService
from app.services.pandasai_analyst import PandasAIAnalystService
from app.services.storage import StorageService

logger = logging.getLogger(__name__)


class ChatService:
    """Coordinate safe dataframe tools, SQL helper, and local PandasAI analysis."""

    def __init__(self):
        self.analysis_service = DataFrameAnalysisService()
        self.analyst_service = PandasAIAnalystService()

    async def process_query(self, df: pd.DataFrame, query: str, context: Optional[str] = None) -> str:
        """Process a query about the dataframe."""
        try:
            workspace_result = await self.process_query_workspace(
                df=df,
                query=query,
                dataset_id="ad_hoc",
                storage=None,
                context=context
            )
            return workspace_result["response"]
        except Exception as e:
            logger.error("Error processing query: %s", str(e))
            raise

    async def process_query_workspace(
        self,
        df: pd.DataFrame,
        query: str,
        dataset_id: str,
        storage: Optional[StorageService],
        context: Optional[str] = None,
        pending_operation: Optional[dict] = None,
        conversation_history: Optional[list] = None
    ) -> dict:
        """Process a query and return optional workspace metadata."""
        chat_df = self.analysis_service.prepare_dataframe(df)
        dataframe_profile = self.analysis_service.build_profile(chat_df)
        history_context = self._build_history_context(conversation_history or [])
        combined_context = "\n\n".join(
            part for part in [context, history_context] if part
        ) or None

        if self._should_use_safe_dataframe_tool(query, pending_operation):
            analysis_result = self.analysis_service.execute(
                chat_df,
                query,
                pending_operation=pending_operation,
                conversation_history=conversation_history
            )
            if analysis_result:
                workspace_result = await self._respond_with_analysis_result(
                    df=chat_df,
                    query=query,
                    context=combined_context,
                    dataframe_profile=dataframe_profile,
                    analysis_result=analysis_result
                )
                workspace_result["pending_operation"] = analysis_result.pending_operation

                if analysis_result.dataframe is not None and storage is not None:
                    filename = f"derived_{dataset_id}.csv"
                    derived_dataset_id = await storage.save_dataset(
                        analysis_result.dataframe,
                        filename=filename,
                        description=analysis_result.operation_summary,
                        parent_dataset_id=dataset_id,
                        is_temporary=True,
                        operation_summary=analysis_result.operation_summary
                    )
                    workspace_result["derived_dataset"] = {
                        "dataset_id": derived_dataset_id,
                        "filename": filename,
                        "parent_dataset_id": dataset_id,
                        "is_temporary": True,
                        "operation_summary": analysis_result.operation_summary
                    }
                    workspace_result["pending_operation"] = None

                return workspace_result

        if self.analyst_service.is_sql_query(query):
            return await self._run_sql(chat_df, query)

        return await self._run_pandasai_or_fallback(
            df=chat_df,
            query=query,
            dataset_id=dataset_id,
            context=combined_context,
            conversation_history=conversation_history or [],
            dataframe_profile=dataframe_profile
        )

    def _should_use_safe_dataframe_tool(self, query: str, pending_operation: Optional[dict]) -> bool:
        lower_query = query.lower().strip()
        confirmations = (
            "yes", "yep", "yeah", "correct", "exactly", "do it", "proceed",
            "that is what i need", "that's what i need", "go ahead", "please do"
        )
        if pending_operation and any(phrase in lower_query for phrase in confirmations):
            return True

        analytical_phrases = (
            "preview", "first rows", "first 10", "first ten", "head",
            "show rows", "show data", "tabular", "table format",
            "chart", "graph", "plot", "visualization", "visualisation",
            "pie", "bar", "line", "count by", "counts by", "record counts",
            "incidents by", "tickets by", "group by", "how many"
        )
        if any(phrase in lower_query for phrase in analytical_phrases):
            return True
        if re.search(r"\bfirst\s+\d+\s+rows?\b", lower_query):
            return True

        mutation_phrases = (
            "create", "add", "make", "split", "separate", "divide", "break",
            "new column", "new field", "field", "column", "resolution time",
            "duration", "time difference", "date difference", "flag", "sla_missed",
            "sla missed"
        )
        return any(phrase in lower_query for phrase in mutation_phrases)

    async def _run_sql(self, df: pd.DataFrame, query: str) -> dict:
        try:
            result = await asyncio.to_thread(self.analyst_service.run_sql, df, query)
            return {
                "response": result.answer,
                "metrics": {
                    "tool": result.tool,
                    "summary": "Executed read-only SQL against the dataframe.",
                    "data": result.data
                },
                "derived_dataset": None,
                "suggested_actions": None,
                "pending_operation": None
            }
        except Exception as exc:
            logger.warning("SQL helper rejected or failed query: %s", exc)
            return {
                "response": f"I could not run that SQL safely: {exc}",
                "metrics": {
                    "tool": "pandasql_error",
                    "summary": "SQL query was rejected or failed.",
                    "data": {"error": str(exc)}
                },
                "derived_dataset": None,
                "suggested_actions": None,
                "pending_operation": None
            }

    async def _run_pandasai_or_fallback(
        self,
        df: pd.DataFrame,
        query: str,
        dataset_id: str,
        context: Optional[str],
        conversation_history: list,
        dataframe_profile: str
    ) -> dict:
        try:
            result = await asyncio.wait_for(
                asyncio.to_thread(
                    self.analyst_service.analyze,
                    df=df,
                    query=query,
                    dataset_id=dataset_id,
                    conversation_history=conversation_history
                ),
                timeout=settings.pandasai_timeout_seconds
            )
            return {
                "response": result.answer,
                "metrics": {
                    "tool": result.tool,
                    "summary": "PandasAI Agent analyzed the dataframe locally.",
                    "data": result.data
                },
                "derived_dataset": None,
                "suggested_actions": None,
                "pending_operation": None
            }
        except Exception as exc:
            logger.warning("PandasAI analyst failed, returning profile fallback: %s", exc)
            return {
                "response": self._fallback_profile_answer(query, context, dataframe_profile),
                "metrics": {
                    "tool": "profile_fallback",
                    "summary": "Returned deterministic dataframe profile because PandasAI failed.",
                    "data": {"error": str(exc)}
                },
                "derived_dataset": None,
                "suggested_actions": None,
                "pending_operation": None
            }

    def _build_history_context(self, conversation_history: list, max_messages: int = 8) -> Optional[str]:
        if not conversation_history:
            return None
        lines = ["Recent chat history for continuity:"]
        for message in conversation_history[-max_messages:]:
            role = message.get("role", "unknown")
            content = str(message.get("content", "")).replace("\n", " ").strip()
            if content:
                lines.append(f"{role}: {content[:900]}")
        return "\n".join(lines)

    async def _respond_with_analysis_result(
        self,
        df: pd.DataFrame,
        query: str,
        context: Optional[str],
        dataframe_profile: str,
        analysis_result: AnalysisResult
    ) -> dict:
        """Return a deterministic explanation for verified pandas results."""
        metrics = {
            "tool": analysis_result.tool,
            "summary": analysis_result.summary,
            "data": analysis_result.data
        }
        return {
            "response": self._format_analysis_answer(analysis_result),
            "metrics": metrics,
            "derived_dataset": None,
            "suggested_actions": analysis_result.suggested_actions
        }

    def _format_analysis_answer(self, analysis_result: AnalysisResult) -> str:
        data = analysis_result.data or {}
        lines = [analysis_result.summary]

        records = data.get("records") or data.get("sample")
        if records:
            if data.get("visualization"):
                lines.append("I displayed the result below as a chart.")
            else:
                lines.append("I displayed the result below in a dataframe table.")

        if "new_column" in data:
            lines.append(f"\nNew column: `{data['new_column']}`")
        if "new_columns" in data:
            lines.append("\nNew columns: " + ", ".join(f"`{column}`" for column in data["new_columns"]))
        if "rule" in data:
            lines.append(f"\nRule: {data['rule']}")
        if "true_count" in data:
            lines.append(f"\nTrue rows: {data['true_count']:,}; false rows: {data.get('false_count', 0):,}.")
        if analysis_result.dataframe is not None:
            lines.append("\nI created a temporary derived dataset. You can use it in chat, download it, save it, or discard it.")

        return "\n".join(lines)

    def _fallback_profile_answer(self, query: str, context: Optional[str], dataframe_profile: str) -> str:
        return (
            "I could not run the local analyst engine for this question, so I am returning the verified "
            "dataframe profile instead.\n\n"
            f"{dataframe_profile[:6000]}"
        )
