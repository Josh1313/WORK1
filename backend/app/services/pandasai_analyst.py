import logging
import os
import re
import base64
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

os.environ.setdefault("MPLBACKEND", "Agg")

import matplotlib

matplotlib.use("Agg", force=True)

import numpy as np
import pandas as pd
import pandasai as pai
from pandasai import Agent
from pandasai.core.response import ChartResponse
from pandasql import sqldf

try:
    from pandasai_litellm.litellm import LiteLLM
except ImportError:  # pragma: no cover - depends on pandasai-litellm package layout
    from pandasai_litellm import LiteLLM

from app.config import settings

logger = logging.getLogger(__name__)


@dataclass
class AnalystResult:
    answer: str
    tool: str
    data: Dict[str, Any]


class PandasAIAnalystService:
    """Local dataframe analyst using PandasAI Agent and pandasql."""

    VECTOR_COLUMN_NAMES = {"embedding", "embeddings", "vector", "vectors"}
    FINANCIAL_COLUMN_HINTS = (
        "amount", "profit", "revenue", "sales", "cost", "price", "expense",
        "budget", "spend", "charge", "fee", "payment",
        "currency", "value", "total"
    )
    NUMERIC_COLUMN_HINTS = (
        "amount", "profit", "revenue", "sales", "cost", "price", "expense",
        "budget", "spend", "charge", "fee", "payment", "margin",
        "currency", "value", "total", "qty", "quantity", "count", "score",
        "rate", "percent", "percentage", "hours", "days", "minutes"
    )
    NUMERIC_COLUMN_DENY_HINTS = (
        "id", "number", "ticket", "incident", "case", "phone", "zip", "postal",
        "code", "cmdb", "ci", "account", "serial"
    )
    _configured = False
    _agent_cache: Dict[str, Dict[str, Any]] = {}

    def __init__(self):
        self._configure_pandasai()

    def analyze(
        self,
        df: pd.DataFrame,
        query: str,
        dataset_id: str,
        conversation_history: Optional[List[Dict[str, Any]]] = None
    ) -> AnalystResult:
        clean_df, numeric_metadata = self.prepare_dataframe(df, return_metadata=True)
        enhanced_query = self._build_analyst_prompt(clean_df, query, conversation_history or [], numeric_metadata)
        agent = self._get_agent(dataset_id, clean_df)
        is_follow_up = bool(conversation_history)

        try:
            response = agent.follow_up(enhanced_query) if is_follow_up else agent.chat(enhanced_query)
        except AttributeError:
            response = agent.chat(enhanced_query)

        answer, response_data = self._response_to_answer_and_data(response)
        return AnalystResult(
            answer=answer,
            tool="pandasai_agent",
            data={
                "rows": len(clean_df),
                "columns": len(clean_df.columns),
                "agent_memory": "follow_up" if is_follow_up else "chat",
                "numeric_schema": numeric_metadata,
                **response_data
            }
        )

    def run_sql(self, df: pd.DataFrame, query: str) -> AnalystResult:
        sql = self._extract_sql(query)
        self._validate_read_only_sql(sql)
        clean_df, numeric_metadata = self.prepare_dataframe(df, return_metadata=True)
        result_df = sqldf(sql, {"df": clean_df})

        return AnalystResult(
            answer=self._format_sql_result(result_df),
            tool="pandasql",
            data={
                "sql": sql,
                "records": self._records(result_df),
                "rows": len(result_df),
                "columns": list(result_df.columns),
                "numeric_schema": numeric_metadata
            }
        )

    def is_sql_query(self, query: str) -> bool:
        stripped = query.strip()
        lower = stripped.lower()
        if lower.startswith(("select ", "with ", "run sql:")):
            return True

        sql_patterns = (
            r"^insert\s+into\b",
            r"^update\s+[a-zA-Z_][a-zA-Z0-9_]*\b",
            r"^delete\s+from\b",
            r"^drop\s+table\b",
            r"^alter\s+table\b",
            r"^create\s+table\b",
            r"^replace\s+into\b",
            r"^truncate\s+table\b",
            r"^pragma\b",
        )
        return any(re.search(pattern, lower) for pattern in sql_patterns)

    def prepare_dataframe(self, df: pd.DataFrame, return_metadata: bool = False):
        clean_df = df.copy()
        clean_df.columns = clean_df.columns.map(str)
        vector_columns = [
            column for column in clean_df.columns
            if self._is_vector_column(clean_df[column])
        ]
        if vector_columns:
            logger.debug("Dropping vector columns before local analyst execution: %s", vector_columns)
            clean_df = clean_df.drop(columns=vector_columns)

        clean_df, numeric_metadata = self._normalize_numeric_columns(clean_df)
        if return_metadata:
            return clean_df, numeric_metadata
        return clean_df

    def _configure_pandasai(self):
        if PandasAIAnalystService._configured:
            return

        if settings.vertex_project_id:
            os.environ.setdefault("VERTEXAI_PROJECT", settings.vertex_project_id)
        if settings.vertex_location:
            os.environ.setdefault("VERTEXAI_LOCATION", settings.vertex_location)
        if settings.google_application_credentials:
            os.environ.setdefault("GOOGLE_APPLICATION_CREDENTIALS", settings.google_application_credentials)
        os.environ.setdefault("SCARF_NO_ANALYTICS", "true")

        model_name = settings.pandasai_litellm_model or f"vertex_ai/{settings.vertex_model_name}"
        llm = LiteLLM(model=model_name)
        pai.config.set({
            "llm": llm,
            "verbose": False,
            "save_logs": False,
            "max_retries": 2
        })
        logging.getLogger("pandasai").setLevel(logging.WARNING)
        logging.getLogger("pandasai.helpers.logger").setLevel(logging.WARNING)
        logging.getLogger("LiteLLM").setLevel(logging.WARNING)
        logging.getLogger("litellm").setLevel(logging.WARNING)
        logging.getLogger("matplotlib").setLevel(logging.WARNING)
        PandasAIAnalystService._configured = True
        logger.info("PandasAI configured with LiteLLM model: %s", model_name)

    def _get_agent(self, dataset_id: str, df: pd.DataFrame):
        fingerprint = self._dataframe_fingerprint(df)
        cached = PandasAIAnalystService._agent_cache.get(dataset_id)
        if cached and cached.get("fingerprint") == fingerprint:
            return cached["agent"]

        agent_df = self._to_pandasai_dataframe(df)
        agent = Agent([agent_df])
        PandasAIAnalystService._agent_cache[dataset_id] = {
            "fingerprint": fingerprint,
            "agent": agent
        }
        return agent

    def _to_pandasai_dataframe(self, df: pd.DataFrame):
        try:
            return pai.DataFrame(df)
        except Exception:
            logger.debug("Falling back to raw pandas DataFrame for PandasAI Agent", exc_info=True)
            return df

    def _dataframe_fingerprint(self, df: pd.DataFrame) -> str:
        return "|".join([
            str(len(df)),
            str(len(df.columns)),
            ",".join(map(str, df.columns)),
            ",".join(map(str, df.dtypes))
        ])

    def _build_analyst_prompt(
        self,
        df: pd.DataFrame,
        query: str,
        conversation_history: List[Dict[str, Any]],
        numeric_metadata: List[Dict[str, Any]]
    ) -> str:
        history_lines = []
        for message in conversation_history[-8:]:
            role = message.get("role", "unknown")
            content = str(message.get("content", "")).replace("\n", " ").strip()
            if content:
                history_lines.append(f"{role}: {content[:900]}")

        return (
            "You are a senior ITSM and ServiceNow data analyst with more than 20 years of experience. "
            "The user does not know Python or SQL. Answer in the user's language. "
            "Inspect the dataframe structure first, execute the needed dataframe analysis locally, "
            "and base the final answer only on computed results. "
            "Do not invent columns or numbers. Format numbers over 1,000 with commas. "
            "Strict numeric rules: use the dataframe dtypes and numeric schema below; do not manually reinterpret "
            "commas, decimals, or currency symbols after the backend has normalized them. "
            "For financial columns, values are base currency units, not thousands or millions, unless a column name "
            "explicitly says thousands/millions. Preserve decimal precision. "
            "Negative financial values mean losses, credits, refunds, or reversals. For plain profit, revenue, "
            "or sales questions, use positive values only and mention if negative rows were excluded. For net profit, "
            "net revenue, total impact, overall, including losses, refund, return, loss, or negative questions, include "
            "the signed negative values. Counts must count rows, not sum numeric identifier-like fields. "
            "If the question needs a downloadable modified dataset, explain the result clearly but do not claim it was saved. "
            f"\n\nDataframe profile:\n{self._profile(df)}"
            f"\n\nNumeric and financial schema:\n{self._numeric_schema_text(numeric_metadata)}"
            f"\n\nRecent chat history:\n{chr(10).join(history_lines) if history_lines else 'None'}"
            f"\n\nUser question:\n{query}"
        )

    def _profile(self, df: pd.DataFrame) -> str:
        lines = [f"Rows: {len(df)}", f"Columns: {len(df.columns)}", "Column profile:"]
        for column in df.columns:
            series = df[column]
            profile = (
                f"- {column}: dtype={series.dtype}, non_null={int(series.notna().sum())}, "
                f"nulls={int(series.isna().sum())}, unique={int(series.nunique(dropna=True))}"
            )
            if pd.api.types.is_numeric_dtype(series):
                numeric = pd.to_numeric(series, errors="coerce")
                profile += (
                    f", min={self._format_profile_number(numeric.min())}, "
                    f"max={self._format_profile_number(numeric.max())}, "
                    f"sum={self._format_profile_number(numeric.sum())}"
                )
            lines.append(profile)
        return "\n".join(lines)

    def _normalize_numeric_columns(self, df: pd.DataFrame) -> tuple[pd.DataFrame, List[Dict[str, Any]]]:
        normalized_df = df.copy()
        metadata: List[Dict[str, Any]] = []

        for column in list(normalized_df.columns):
            series = normalized_df[column]
            column_text = str(column).lower()
            is_financial = self._has_any_hint(column_text, self.FINANCIAL_COLUMN_HINTS)

            if pd.api.types.is_numeric_dtype(series):
                numeric = pd.to_numeric(series, errors="coerce")
                metadata.append(self._numeric_column_metadata(column, numeric, "existing_numeric", is_financial, 1.0))
                continue

            if self._should_skip_numeric_cast(column):
                continue

            non_null = series.dropna()
            if non_null.empty:
                continue

            parsed = series.map(lambda value: self._parse_numeric_text(value, column))
            original_non_null = int(series.notna().sum())
            parsed_non_null = int(parsed.notna().sum())
            parse_ratio = parsed_non_null / original_non_null if original_non_null else 0.0
            threshold = 0.65 if self._has_any_hint(column_text, self.NUMERIC_COLUMN_HINTS) else 0.9

            if parsed_non_null and parse_ratio >= threshold:
                normalized_df[column] = parsed.astype("float64")
                metadata.append(
                    self._numeric_column_metadata(column, normalized_df[column], "parsed_numeric_text", is_financial, parse_ratio)
                )

        return normalized_df, metadata

    def _numeric_column_metadata(
        self,
        column: str,
        series: pd.Series,
        source: str,
        is_financial: bool,
        parse_ratio: float
    ) -> Dict[str, Any]:
        numeric = pd.to_numeric(series, errors="coerce")
        non_null = numeric.dropna()
        negative_count = int((non_null < 0).sum()) if not non_null.empty else 0
        positive_count = int((non_null > 0).sum()) if not non_null.empty else 0
        zero_count = int((non_null == 0).sum()) if not non_null.empty else 0
        return {
            "column": str(column),
            "dtype": str(numeric.dtype),
            "source": source,
            "financial_metric": bool(is_financial),
            "parse_ratio": round(float(parse_ratio), 3),
            "non_null": int(non_null.count()),
            "positive_rows": positive_count,
            "negative_rows": negative_count,
            "zero_rows": zero_count,
            "min": self._json_safe(non_null.min()) if not non_null.empty else None,
            "max": self._json_safe(non_null.max()) if not non_null.empty else None,
            "sum_signed": self._json_safe(non_null.sum()) if not non_null.empty else None,
            "sum_positive_only": self._json_safe(non_null[non_null > 0].sum()) if not non_null.empty else None,
            "sum_negative_only": self._json_safe(non_null[non_null < 0].sum()) if not non_null.empty else None
        }

    def _numeric_schema_text(self, metadata: List[Dict[str, Any]]) -> str:
        if not metadata:
            return "No reliable numeric columns detected."

        lines = []
        for item in metadata:
            metric_type = "financial/currency-like" if item.get("financial_metric") else "numeric"
            lines.append(
                "- {column}: {metric_type}, dtype={dtype}, source={source}, parse_ratio={parse_ratio}, "
                "non_null={non_null}, positives={positive_rows}, negatives={negative_rows}, zeros={zero_rows}, "
                "min={min}, max={max}, signed_sum={sum_signed}, positive_sum={sum_positive_only}, "
                "negative_sum={sum_negative_only}".format(metric_type=metric_type, **item)
            )
        return "\n".join(lines)

    def _format_profile_number(self, value: Any) -> str:
        if pd.isna(value):
            return "null"
        try:
            return f"{float(value):,.4f}".rstrip("0").rstrip(".")
        except (TypeError, ValueError):
            return str(value)

    def _should_skip_numeric_cast(self, column: str) -> bool:
        column_text = str(column).lower()
        if self._has_any_hint(column_text, self.NUMERIC_COLUMN_DENY_HINTS):
            return not self._has_any_hint(column_text, self.NUMERIC_COLUMN_HINTS)
        return False

    def _has_any_hint(self, text: str, hints: tuple[str, ...]) -> bool:
        normalized = re.sub(r"[^a-z0-9]+", "_", text.lower())
        return any(hint in normalized for hint in hints)

    def _parse_numeric_text(self, value: Any, column: str) -> Optional[float]:
        if value is None:
            return np.nan
        if isinstance(value, (int, float, np.integer, np.floating)) and not isinstance(value, bool):
            return float(value)
        try:
            if pd.isna(value):
                return np.nan
        except (TypeError, ValueError):
            pass

        text = str(value).strip()
        if not text:
            return np.nan

        lower_column = str(column).lower()
        ratio_like = self._has_any_hint(lower_column, ("percent", "percentage", "rate", "ratio", "margin"))
        negative = False

        text = text.replace("\u00a0", " ").replace("\u2212", "-").strip()
        if re.match(r"^\(.*\)$", text):
            negative = True
            text = text[1:-1].strip()
        if text.startswith("-"):
            negative = True
            text = text[1:].strip()

        text = re.sub(r"\b(?:usd|eur|gbp|mxn|cad|aud|jpy)\b", "", text, flags=re.IGNORECASE)
        text = re.sub(r"[$€£¥]", "", text)
        text = text.replace("%", "")
        text = re.sub(r"\s+", "", text)
        text = re.sub(r"[^0-9,.'-]", "", text).replace("'", "")
        if not text or not re.search(r"\d", text):
            return np.nan

        normalized = self._normalize_numeric_separators(text, ratio_like)
        try:
            parsed = float(normalized)
        except ValueError:
            return np.nan
        return -parsed if negative else parsed

    def _normalize_numeric_separators(self, text: str, ratio_like: bool) -> str:
        has_comma = "," in text
        has_dot = "." in text

        if has_comma and has_dot:
            last_comma = text.rfind(",")
            last_dot = text.rfind(".")
            if last_comma > last_dot:
                return text.replace(".", "").replace(",", ".")
            return text.replace(",", "")

        if has_comma:
            parts = text.split(",")
            if len(parts) > 2:
                return "".join(parts)
            decimals = len(parts[-1])
            if decimals == 3 and not ratio_like:
                return "".join(parts)
            return ".".join(parts)

        if has_dot:
            parts = text.split(".")
            if len(parts) > 2:
                return "".join(parts)
            decimals = len(parts[-1])
            if decimals == 3 and not ratio_like and len(parts[0]) <= 3:
                return "".join(parts)

        return text

    def _response_to_text(self, response: Any) -> str:
        answer, _ = self._response_to_answer_and_data(response)
        return answer

    def _response_to_answer_and_data(self, response: Any) -> tuple[str, Dict[str, Any]]:
        if response is None:
            return "I could not produce an answer for that question.", {}
        if isinstance(response, ChartResponse) or getattr(response, "type", None) == "chart":
            return self._chart_response_to_answer_and_data(response)
        if hasattr(response, "value"):
            response = response.value
        if isinstance(response, pd.DataFrame):
            return "Here is the table result.", {
                "records": self._records(response),
                "result_rows": len(response),
                "result_columns": list(response.columns)
            }
        if isinstance(response, (list, tuple, dict)):
            return str(response), {}
        return str(response), {}

    def _chart_response_to_answer_and_data(self, response: Any) -> tuple[str, Dict[str, Any]]:
        chart_base64 = self._extract_chart_base64(response)
        chart_value = getattr(response, "value", None)
        chart_data = {
            "artifact": {
                "type": "matplotlib_chart",
                "format": "png",
                "image_base64": chart_base64,
                "source": "pandasai"
            },
            "chart_value": chart_value,
            "last_code_executed": getattr(response, "last_code_executed", None)
        }
        return "I created the chart and displayed it below.", chart_data

    def _extract_chart_base64(self, response: Any) -> str:
        if hasattr(response, "get_base64_image"):
            return response.get_base64_image()

        value = getattr(response, "value", response)
        if isinstance(value, str) and value.startswith("data:image"):
            return value.split(",", 1)[1]
        if isinstance(value, str) and os.path.exists(value):
            with open(value, "rb") as image_file:
                return base64.b64encode(image_file.read()).decode("utf-8")
        raise ValueError("PandasAI returned a chart, but no image artifact could be captured.")

    def _extract_sql(self, query: str) -> str:
        stripped = query.strip()
        if stripped.lower().startswith("run sql:"):
            return stripped.split(":", 1)[1].strip().rstrip(";")
        return stripped.rstrip(";")

    def _validate_read_only_sql(self, sql: str):
        compact = re.sub(r"\s+", " ", sql.strip().lower())
        if not (compact.startswith("select ") or compact.startswith("with ")):
            raise ValueError("Only read-only SELECT/WITH SQL queries are allowed.")

        blocked = (
            "insert", "update", "delete", "drop", "alter", "create", "replace",
            "truncate", "attach", "detach", "pragma", "vacuum"
        )
        for keyword in blocked:
            if re.search(rf"\b{keyword}\b", compact):
                raise ValueError("Only read-only SELECT/WITH SQL queries are allowed.")

    def _format_sql_result(self, result_df: pd.DataFrame) -> str:
        if result_df.empty:
            return "The SQL query ran successfully, but it returned no rows."
        return f"The SQL query returned {len(result_df):,} rows. I displayed the result below as a table."

    def _records(self, df: pd.DataFrame, limit: int = 50) -> List[Dict[str, Any]]:
        preview = df.head(limit).replace({np.nan: None})
        return [
            {str(key): self._json_safe(value) for key, value in row.items()}
            for row in preview.to_dict(orient="records")
        ]

    def _json_safe(self, value: Any) -> Any:
        if isinstance(value, np.generic):
            return value.item()
        try:
            if pd.isna(value):
                return None
        except (TypeError, ValueError):
            pass
        return value

    def _is_vector_column(self, series: pd.Series) -> bool:
        if str(series.name).lower() in self.VECTOR_COLUMN_NAMES:
            return True
        sample = series.dropna().head(5)
        return any(isinstance(value, (list, tuple, np.ndarray)) for value in sample)
