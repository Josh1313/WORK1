import logging
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)


@dataclass
class AnalysisResult:
    tool: str
    summary: str
    data: Dict[str, Any]
    dataframe: Optional[pd.DataFrame] = None
    operation_summary: Optional[str] = None
    suggested_actions: Optional[List[str]] = None
    pending_operation: Optional[Dict[str, Any]] = None


class DataFrameAnalysisService:
    """Safe, allowlisted pandas tools for chat-driven analysis."""

    MAX_RECORDS = 25
    MAX_TEXT_LENGTH = 180
    VECTOR_COLUMN_NAMES = {"embedding", "embeddings", "vector", "vectors"}
    CHART_WORDS = ("chart", "graph", "plot", "visualization", "visualisation", "pie", "bar", "line")

    def prepare_dataframe(self, df: pd.DataFrame) -> pd.DataFrame:
        clean_df = df.copy()
        clean_df.columns = clean_df.columns.map(str)

        vector_columns = [
            column for column in clean_df.columns
            if self._is_vector_column(clean_df[column])
        ]
        if vector_columns:
            logger.debug("Dropping vector columns from analysis dataframe: %s", vector_columns)
            clean_df = clean_df.drop(columns=vector_columns)

        return clean_df

    def execute(
        self,
        df: pd.DataFrame,
        query: str,
        pending_operation: Optional[Dict[str, Any]] = None,
        conversation_history: Optional[List[Dict[str, Any]]] = None
    ) -> Optional[AnalysisResult]:
        query_text = query.strip()
        lower_query = query_text.lower()

        if self._is_confirmation(lower_query):
            operation = pending_operation or self._infer_pending_operation_from_history(df, conversation_history or [])
            if operation:
                return self.execute_pending_operation(df, operation)

        if self._asks_for_preview(lower_query):
            return self._preview_rows(df, query_text)
        if self._asks_for_split_column(df, lower_query):
            result = self._split_column(df, query_text)
            if result:
                return result
        if "percentage" in lower_query or "percent" in lower_query or "%" in lower_query:
            result = self._percentage_metric(df, query_text)
            if result:
                return result
        if self._asks_for_group_aggregation(lower_query):
            result = self._group_by_aggregation(df, query_text)
            if result:
                return result
        if self._asks_for_group_count(lower_query):
            result = self._group_by_count(df, query_text)
            if result:
                return result
        if self._asks_for_binary_flag(lower_query):
            return self._create_binary_flag_column(df, query_text)
        if self._asks_for_datetime_diff(lower_query):
            return self._create_datetime_diff_column(df, query_text)
        if (
            "cluster" in lower_query
            and not any(word in lower_query for word in self.CHART_WORDS)
            and any(column.startswith("cluster") for column in df.columns)
        ):
            return self._cluster_summary(df)
        if "missing" in lower_query or "null" in lower_query:
            return self._missing_summary(df)
        if self._asks_for_columns(lower_query):
            return self._list_columns(df)
        if self._asks_for_row_count(lower_query):
            return self._row_count(df)
        if "describe" in lower_query or "summary statistics" in lower_query:
            return self._numeric_summary(df, query_text)
        if "top" in lower_query or "most common" in lower_query or "value count" in lower_query:
            result = self._value_counts(df, query_text)
            if result:
                return result

        return None

    def execute_pending_operation(self, df: pd.DataFrame, operation: Dict[str, Any]) -> AnalysisResult:
        operation_type = operation.get("type")
        if operation_type == "split_column":
            return self._split_column_from_operation(df, operation)
        return AnalysisResult(
            tool="pending_operation",
            summary="I found a pending operation, but it is not supported anymore.",
            data={"pending_operation": operation}
        )

    def build_profile(self, df: pd.DataFrame) -> str:
        lines = [
            f"Rows: {len(df)}",
            f"Columns: {len(df.columns)}",
            "",
            "Column profile:"
        ]
        for column in df.columns:
            series = df[column]
            lines.append(
                f"- {column}: dtype={series.dtype}, non_null={int(series.notna().sum())}, "
                f"nulls={int(series.isna().sum())}, unique={int(series.nunique(dropna=True))}"
            )

        numeric_df = df.select_dtypes(include=[np.number])
        if not numeric_df.empty:
            lines.extend(["", "Numeric summary:", numeric_df.describe().round(3).to_string()])

        sample = df.head(8).copy()
        for column in sample.columns:
            sample[column] = sample[column].map(self._truncate)
        lines.extend(["", "Sample rows:", sample.to_csv(index=False)])
        return "\n".join(lines)

    def _is_vector_column(self, series: pd.Series) -> bool:
        if str(series.name).lower() in self.VECTOR_COLUMN_NAMES:
            return True
        sample = series.dropna().head(5)
        return any(isinstance(value, (list, tuple, np.ndarray)) for value in sample)

    def _json_safe(self, value: Any) -> Any:
        if isinstance(value, np.ndarray):
            return value.tolist()
        if isinstance(value, (list, tuple)):
            return [self._json_safe(item) for item in value]
        if isinstance(value, np.generic):
            return value.item()
        if value is None:
            return None
        try:
            if pd.isna(value):
                return None
        except (TypeError, ValueError):
            pass
        if isinstance(value, str):
            return self._truncate(value)
        return value

    def _records(self, df: pd.DataFrame, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        rows = df.head(limit or self.MAX_RECORDS).replace({np.nan: None})
        return [
            {str(key): self._json_safe(value) for key, value in row.items()}
            for row in rows.to_dict(orient="records")
        ]

    def _truncate(self, value: Any, limit: Optional[int] = None) -> str:
        text = "" if value is None else str(value)
        text = text.replace("\n", " ").replace("\r", " ").strip()
        max_len = limit or self.MAX_TEXT_LENGTH
        return text[:max_len] + "..." if len(text) > max_len else text

    def _normalize(self, text: str) -> str:
        return re.sub(r"[^a-z0-9]+", "", text.lower())

    def _find_column(self, df: pd.DataFrame, text: str, preferred: Optional[List[str]] = None) -> Optional[str]:
        normalized_text = self._normalize(text)
        columns = sorted(list(df.columns), key=len, reverse=True)
        for column in columns:
            pattern = rf"(?<![A-Za-z0-9_]){re.escape(column.lower())}(?![A-Za-z0-9_])"
            if re.search(pattern, text.lower()):
                return column
        for column in columns:
            if self._normalize(column) in normalized_text:
                return column
        if preferred:
            for token in preferred:
                token_norm = self._normalize(token)
                for column in columns:
                    if token_norm in self._normalize(column):
                        return column
        return None

    def _find_preferred_column(self, df: pd.DataFrame, preferred: List[str]) -> Optional[str]:
        for token in preferred:
            token_norm = self._normalize(token)
            for column in df.columns:
                if token_norm in self._normalize(column):
                    return column
        return None

    def _find_columns_after_by(self, df: pd.DataFrame, query: str) -> Optional[str]:
        match = re.search(r"\bby\s+([a-zA-Z0-9_ -]+)", query, re.IGNORECASE)
        if match:
            return self._find_column(df, match.group(1))
        return None

    def _asks_for_datetime_diff(self, lower_query: str) -> bool:
        words = ("resolution time", "duration", "time difference", "date difference", "hours", "days")
        verbs = ("create", "add", "calculate", "make", "field", "column")
        return any(word in lower_query for word in words) and any(verb in lower_query for verb in verbs)

    def _asks_for_binary_flag(self, lower_query: str) -> bool:
        creation_words = ("create", "add", "make", "calculate", "field", "column")
        flag_words = ("flag", "is_", "backlog", "sla missed", "sla_missed")
        return any(word in lower_query for word in creation_words) and any(word in lower_query for word in flag_words)

    def _asks_for_columns(self, lower_query: str) -> bool:
        return "columns" in lower_query or "fields" in lower_query

    def _asks_for_row_count(self, lower_query: str) -> bool:
        return any(phrase in lower_query for phrase in ("how many rows", "row count", "number of rows", "total rows"))

    def _asks_for_group_count(self, lower_query: str) -> bool:
        return (" by " in lower_query) and any(
            word in lower_query
            for word in ("count", "how many", "records", "incidents", "tickets", *self.CHART_WORDS)
        )

    def _asks_for_group_aggregation(self, lower_query: str) -> bool:
        return (" by " in lower_query) and any(word in lower_query for word in ("average", "avg", "mean", "sum", "min", "max"))

    def _asks_for_preview(self, lower_query: str) -> bool:
        preview_phrases = (
            "preview", "first rows", "first 10", "first ten", "head",
            "show rows", "show data", "tabular", "table format"
        )
        if any(word in lower_query for word in self.CHART_WORDS):
            return False
        return any(phrase in lower_query for phrase in preview_phrases) or bool(
            re.search(r"\bfirst\s+\d+\s+rows?\b", lower_query)
        )

    def _is_confirmation(self, lower_query: str) -> bool:
        confirmations = (
            "yes", "yep", "yeah", "correct", "exactly", "do it", "proceed",
            "that is what i need", "that's what i need", "go ahead", "please do"
        )
        cleaned = lower_query.strip(" .,!¡¿?\"'")
        return any(phrase in cleaned for phrase in confirmations) and len(cleaned.split()) <= 12

    def _asks_for_split_column(self, df: pd.DataFrame, lower_query: str) -> bool:
        split_words = ("split", "separate", "divide", "break")
        if not any(word in lower_query for word in split_words):
            return False
        if "column" not in lower_query and "field" not in lower_query:
            return False
        return self._find_column(df, lower_query) is not None

    def _infer_pending_operation_from_history(
        self,
        df: pd.DataFrame,
        conversation_history: List[Dict[str, Any]]
    ) -> Optional[Dict[str, Any]]:
        for message in reversed(conversation_history[-8:]):
            content = str(message.get("content", ""))
            lower_content = content.lower()
            if "split" not in lower_content:
                continue
            column = self._find_column(df, content)
            if not column:
                continue
            delimiter = self._infer_split_delimiter(df[column], lower_content)
            output_columns = self._default_split_columns(column, max_parts=2)
            return {
                "type": "split_column",
                "source_column": column,
                "delimiter": delimiter,
                "output_columns": output_columns,
                "max_parts": 2
            }
        return None

    def _row_count(self, df: pd.DataFrame) -> AnalysisResult:
        return AnalysisResult(
            tool="row_count",
            summary=f"The dataset has {len(df):,} rows.",
            data={"rows": len(df), "columns": len(df.columns)}
        )

    def _preview_rows(self, df: pd.DataFrame, query: str) -> AnalysisResult:
        match = re.search(r"\b(?:first\s+)?(\d+)\s+rows?\b", query.lower())
        row_count = int(match.group(1)) if match else 10
        row_count = max(1, min(row_count, 50))
        filtered_df, filters = self._apply_simple_filters(df, query)
        preview = filtered_df.head(row_count)
        filter_text = ""
        if filters:
            filter_text = " after filtering " + ", ".join(
                f"{item['column']} = {item['value']}" for item in filters
            )
        return AnalysisResult(
            tool="preview_rows",
            summary=f"Here are the first {len(preview):,} rows{filter_text} as a table.",
            data={
                "records": self._records(preview, limit=row_count),
                "rows": len(preview),
                "total_matching_rows": len(filtered_df),
                "columns": list(preview.columns),
                "filters": filters
            }
        )

    def _list_columns(self, df: pd.DataFrame) -> AnalysisResult:
        columns = [{"column": column, "dtype": str(df[column].dtype)} for column in df.columns]
        return AnalysisResult(
            tool="list_columns",
            summary=f"The dataset has {len(columns)} columns.",
            data={"columns": columns}
        )

    def _missing_summary(self, df: pd.DataFrame) -> AnalysisResult:
        result = pd.DataFrame({
            "column": df.columns,
            "missing": [int(df[column].isna().sum()) for column in df.columns],
            "missing_percent": [round(float(df[column].isna().mean() * 100), 2) for column in df.columns]
        })
        return AnalysisResult(
            tool="missing_summary",
            summary="Computed missing-value summary for all columns.",
            data={"records": self._records(result)}
        )

    def _value_counts(self, df: pd.DataFrame, query: str) -> Optional[AnalysisResult]:
        column = self._find_column(df, query)
        if not column:
            return None
        counts = df[column].astype(str).value_counts(dropna=False).head(self.MAX_RECORDS).reset_index()
        counts.columns = [column, "count"]
        return AnalysisResult(
            tool="value_counts",
            summary=f"Computed top values for {column}.",
            data={"column": column, "records": self._records(counts)}
        )

    def _group_by_count(self, df: pd.DataFrame, query: str) -> Optional[AnalysisResult]:
        group_column = self._find_columns_after_by(df, query) or self._find_column(df, query)
        if not group_column:
            return None
        grouped = df.groupby(group_column, dropna=False).size().reset_index(name="count")
        grouped = grouped.sort_values("count", ascending=False).head(self.MAX_RECORDS)
        data = {"group_column": group_column, "records": self._records(grouped)}
        visualization = self._visualization_request(query, group_column, "count")
        if visualization:
            data["visualization"] = visualization
        return AnalysisResult(
            tool="group_by_count",
            summary=f"Computed record counts by {group_column}.",
            data=data
        )

    def _group_by_aggregation(self, df: pd.DataFrame, query: str) -> Optional[AnalysisResult]:
        lower_query = query.lower()
        agg = "mean"
        if "sum" in lower_query:
            agg = "sum"
        elif "min" in lower_query:
            agg = "min"
        elif "max" in lower_query:
            agg = "max"
        elif "count" in lower_query:
            agg = "count"

        group_column = self._find_columns_after_by(df, query)
        numeric_columns = list(df.select_dtypes(include=[np.number]).columns)
        metric_column = None
        for column in numeric_columns:
            if column != group_column and column.lower() in lower_query:
                metric_column = column
                break
        if not metric_column and numeric_columns:
            metric_column = next((column for column in numeric_columns if column != group_column), None)
        if not group_column or not metric_column:
            return None

        grouped = getattr(df.groupby(group_column, dropna=False)[metric_column], agg)().reset_index()
        grouped = grouped.sort_values(metric_column, ascending=False).head(self.MAX_RECORDS)
        data = {
            "group_column": group_column,
            "metric_column": metric_column,
            "aggregation": agg,
            "records": self._records(grouped)
        }
        visualization = self._visualization_request(query, group_column, metric_column)
        if visualization:
            data["visualization"] = visualization
        return AnalysisResult(
            tool="group_by_aggregation",
            summary=f"Computed {agg} of {metric_column} by {group_column}.",
            data=data
        )

    def _numeric_summary(self, df: pd.DataFrame, query: str) -> AnalysisResult:
        numeric_df = df.select_dtypes(include=[np.number])
        if numeric_df.empty:
            return AnalysisResult(
                tool="numeric_summary",
                summary="No numeric columns were found.",
                data={"records": []}
            )
        summary = numeric_df.describe().round(3).reset_index().rename(columns={"index": "metric"})
        return AnalysisResult(
            tool="numeric_summary",
            summary="Computed numeric summary statistics.",
            data={"records": self._records(summary)}
        )

    def _cluster_summary(self, df: pd.DataFrame) -> AnalysisResult:
        if "cluster_title" in df.columns:
            group_column = "cluster_title"
        elif "cluster" in df.columns:
            group_column = "cluster"
        else:
            group_column = next(column for column in df.columns if column.startswith("cluster"))
        grouped = df.groupby(group_column, dropna=False).size().reset_index(name="count")
        grouped = grouped.sort_values("count", ascending=False).head(self.MAX_RECORDS)
        return AnalysisResult(
            tool="cluster_summary",
            summary=f"Computed cluster summary by {group_column}.",
            data={"group_column": group_column, "records": self._records(grouped)}
        )

    def _apply_simple_filters(self, df: pd.DataFrame, query: str) -> tuple[pd.DataFrame, List[Dict[str, Any]]]:
        filtered = df
        filters: List[Dict[str, Any]] = []
        lower_query = query.lower()

        for column in df.columns:
            column_pattern = re.escape(str(column).lower())
            patterns = [
                rf"\b(?:where|for|with|filter(?:ed)?\s+by)\s+{column_pattern}\s*(?:number|#|=|is|equals|equal\s+to)?\s*['\"]?([A-Za-z0-9_. -]+?)['\"]?(?:\b|$)",
                rf"\b{column_pattern}\s*(?:number|#|=|is|equals|equal\s+to)\s*['\"]?([A-Za-z0-9_. -]+?)['\"]?(?:\b|$)",
            ]
            for pattern in patterns:
                match = re.search(pattern, lower_query, re.IGNORECASE)
                if not match:
                    continue
                raw_value = match.group(1).strip(" .,!?:;\"'")
                raw_value = re.split(
                    r"\s+(?:first|rows?|records?|incidents?|tickets?|and|then|show|display|give)\b",
                    raw_value,
                    maxsplit=1,
                    flags=re.IGNORECASE
                )[0].strip(" .,!?:;\"'")
                if not raw_value:
                    continue

                series = filtered[column]
                numeric_value = pd.to_numeric(pd.Series([raw_value]), errors="coerce").iloc[0]
                if pd.notna(numeric_value):
                    numeric_series = pd.to_numeric(series, errors="coerce")
                    mask = numeric_series == float(numeric_value)
                    display_value: Any = int(numeric_value) if float(numeric_value).is_integer() else float(numeric_value)
                else:
                    mask = series.astype(str).str.strip().str.lower() == raw_value.lower()
                    display_value = raw_value

                filtered = filtered[mask.fillna(False)]
                filters.append({"column": str(column), "value": self._json_safe(display_value)})
                break

        return filtered, filters

    def _visualization_request(self, query: str, x_column: str, y_column: str) -> Optional[Dict[str, str]]:
        lower_query = query.lower()
        if not any(word in lower_query for word in self.CHART_WORDS):
            return None

        chart_type = "bar"
        if "pie" in lower_query:
            chart_type = "pie"
        elif "line" in lower_query:
            chart_type = "line"

        return {
            "type": chart_type,
            "x": x_column,
            "y": y_column,
            "title": f"{y_column.replace('_', ' ').title()} by {x_column.replace('_', ' ').title()}"
        }

    def _split_column(self, df: pd.DataFrame, query: str) -> Optional[AnalysisResult]:
        source_column = self._find_column(df, query)
        if not source_column:
            return None

        delimiter = self._extract_delimiter(query) or self._infer_split_delimiter(df[source_column], query.lower())
        max_parts = self._extract_split_part_count(query) or 2
        output_columns = self._extract_split_output_columns(query, source_column, max_parts)
        operation = {
            "type": "split_column",
            "source_column": source_column,
            "delimiter": delimiter,
            "output_columns": output_columns,
            "max_parts": max_parts
        }
        return self._split_column_from_operation(df, operation)

    def _split_column_from_operation(self, df: pd.DataFrame, operation: Dict[str, Any]) -> AnalysisResult:
        source_column = operation.get("source_column")
        if source_column not in df.columns:
            return AnalysisResult(
                tool="split_column",
                summary=f"I could not find column {source_column}.",
                data={"available_columns": list(df.columns)}
            )

        delimiter = operation.get("delimiter") or self._infer_split_delimiter(df[source_column], "")
        max_parts = int(operation.get("max_parts") or 2)
        output_columns = operation.get("output_columns") or self._default_split_columns(source_column, max_parts)
        output_columns = self._dedupe_columns(df, output_columns)

        new_df = df.copy()
        split_values = (
            new_df[source_column]
            .fillna("")
            .astype(str)
            .str.split(delimiter, n=max_parts - 1, expand=True, regex=False)
        )
        for index, column in enumerate(output_columns):
            if index in split_values.columns:
                new_df[column] = split_values[index].astype(str).str.strip().replace({"": np.nan})
            else:
                new_df[column] = np.nan

        sample_columns = [source_column] + output_columns
        summary = f"Created {', '.join(output_columns)} by splitting {source_column} on '{delimiter}'."
        return AnalysisResult(
            tool="split_column",
            summary=summary,
            data={
                "source_column": source_column,
                "delimiter": delimiter,
                "new_columns": output_columns,
                "sample": self._records(new_df[sample_columns].head(self.MAX_RECORDS))
            },
            dataframe=new_df,
            operation_summary=summary,
            suggested_actions=["use_result_in_chat", "download_csv", "save_dataset", "discard"]
        )

    def _extract_delimiter(self, query: str) -> Optional[str]:
        patterns = [
            r"(?:delimiter|separator|separated by|split by|split on)\s+['\"]?([^'\"\s]+)",
            r"['\"]([^'\"]+)['\"]"
        ]
        for pattern in patterns:
            match = re.search(pattern, query, re.IGNORECASE)
            if match:
                return match.group(1)
        if "dash" in query.lower() or "hyphen" in query.lower():
            return "-"
        return None

    def _infer_split_delimiter(self, series: pd.Series, query: str) -> str:
        if " - " in query or "dash" in query or "hyphen" in query:
            return "-"
        candidates = ["-", "_", "|", "/", "\\", ":", ";", ","]
        sample = series.dropna().astype(str).head(200)
        scores = {candidate: int(sample.str.contains(re.escape(candidate), regex=True).sum()) for candidate in candidates}
        best = max(scores, key=scores.get)
        return best if scores[best] > 0 else "-"

    def _extract_split_part_count(self, query: str) -> Optional[int]:
        lower_query = query.lower()
        if "two" in lower_query:
            return 2
        if "three" in lower_query:
            return 3
        match = re.search(r"\b(\d+)\s+(?:columns|parts|fields)\b", lower_query)
        if match:
            return max(2, min(int(match.group(1)), 8))
        return None

    def _extract_split_output_columns(self, query: str, source_column: str, max_parts: int) -> List[str]:
        match = re.search(r"(?:into|to)\s+(.+)$", query, re.IGNORECASE)
        if match:
            if re.match(r"\s*(?:two|three|\d+)\s+(?:columns|parts|fields)\b", match.group(1), re.IGNORECASE):
                return self._default_split_columns(source_column, max_parts)
            raw_names = re.split(r"\s*(?:,|and|\+)\s*", match.group(1))
            names = [
                self._normalize_column_name(name)
                for name in raw_names
                if self._normalize_column_name(name)
            ]
            if len(names) >= max_parts:
                return names[:max_parts]
        return self._default_split_columns(source_column, max_parts)

    def _default_split_columns(self, source_column: str, max_parts: int) -> List[str]:
        return [f"{source_column}_part_{index}" for index in range(1, max_parts + 1)]

    def _normalize_column_name(self, value: str) -> str:
        value = re.sub(r"\b(?:column|field|called|named|using|because|since|it|is|are|split|delimiter)\b", "", value, flags=re.IGNORECASE)
        value = re.sub(r"[^A-Za-z0-9_]+", "_", value.strip()).strip("_")
        if not value:
            return ""
        if value[0].isdigit():
            value = f"column_{value}"
        return value[:80]

    def _dedupe_columns(self, df: pd.DataFrame, columns: List[str]) -> List[str]:
        existing = set(df.columns)
        deduped = []
        for column in columns:
            candidate = column
            suffix = 2
            while candidate in existing or candidate in deduped:
                candidate = f"{column}_{suffix}"
                suffix += 1
            deduped.append(candidate)
        return deduped

    def _percentage_metric(self, df: pd.DataFrame, query: str) -> Optional[AnalysisResult]:
        lower_query = query.lower()
        group_column = self._find_columns_after_by(df, query)
        filter_column = self._find_preferred_column(df, ["state", "status", "close", "resolved", "resolution"])
        target_value = None
        if "backlog" in lower_query:
            target_value = "backlog"
        elif "resolved" in lower_query or "resolution" in lower_query or "closed" in lower_query:
            target_value = "closed"
        if not filter_column or not target_value:
            return None

        series = df[filter_column].astype(str).str.lower()
        if target_value == "backlog":
            if any(token in series.to_string() for token in ("closed", "resolved", "complete")):
                mask = ~series.str.contains("closed|resolved|complete", na=False)
            else:
                mask = series.str.contains("backlog|open|pending|new", na=False)
        else:
            mask = series.str.contains("closed|resolved|complete|done", na=False)

        if group_column:
            grouped = df.assign(_metric_mask=mask).groupby(group_column, dropna=False)["_metric_mask"]
            result = grouped.agg(total="count", matching="sum").reset_index()
            result["percentage"] = (result["matching"] / result["total"] * 100).round(2)
            result = result.sort_values("percentage", ascending=False).head(self.MAX_RECORDS)
            records = self._records(result)
        else:
            total = len(df)
            matching = int(mask.sum())
            records = [{
                "total": total,
                "matching": matching,
                "percentage": round((matching / total * 100) if total else 0, 2)
            }]

        return AnalysisResult(
            tool="percentage_metric",
            summary=f"Computed {target_value} percentage using {filter_column}.",
            data={
                "filter_column": filter_column,
                "group_column": group_column,
                "target": target_value,
                "records": records
            }
        )

    def _create_datetime_diff_column(self, df: pd.DataFrame, query: str) -> AnalysisResult:
        start_column = self._find_column(df, query, ["created", "opened", "start", "request"])
        end_column = self._find_column(df, query, ["resolved", "closed", "end", "completed"])
        if start_column and start_column == end_column:
            end_column = self._find_column(df.drop(columns=[start_column]), query, ["resolved", "closed", "end", "completed"])
        if not start_column or not end_column:
            return AnalysisResult(
                tool="create_datetime_diff_column",
                summary="I could not find both a start date column and an end date column.",
                data={"available_columns": list(df.columns)}
            )

        lower_query = query.lower()
        unit = "hours"
        divisor = 3600
        if "day" in lower_query:
            unit = "days"
            divisor = 86400
        elif "minute" in lower_query:
            unit = "minutes"
            divisor = 60

        new_column = self._extract_new_column(query) or f"{self._normalize(end_column)}_minus_{self._normalize(start_column)}_{unit}"
        new_df = df.copy()
        start = pd.to_datetime(new_df[start_column], errors="coerce")
        end = pd.to_datetime(new_df[end_column], errors="coerce")
        new_df[new_column] = ((end - start).dt.total_seconds() / divisor).round(2)
        valid_count = int(new_df[new_column].notna().sum())

        return AnalysisResult(
            tool="create_datetime_diff_column",
            summary=f"Created {new_column} from {end_column} - {start_column} in {unit}.",
            data={
                "new_column": new_column,
                "start_column": start_column,
                "end_column": end_column,
                "unit": unit,
                "valid_rows": valid_count,
                "sample": self._records(new_df[[start_column, end_column, new_column]].head(self.MAX_RECORDS))
            },
            dataframe=new_df,
            operation_summary=f"Created {new_column} from {end_column} - {start_column} in {unit}.",
            suggested_actions=["use_result_in_chat", "download_csv", "save_dataset", "discard"]
        )

    def _create_binary_flag_column(self, df: pd.DataFrame, query: str) -> AnalysisResult:
        lower_query = query.lower()
        source_column = self._find_preferred_column(df, ["state", "status", "resolution", "close", "priority"])
        new_column = self._extract_new_column(query)
        comparison_match = re.search(
            r"([a-zA-Z_][a-zA-Z0-9_]*)\s*(>=|<=|>|<|==|=|!=)\s*['\"]?([^'\"\n]+)",
            query
        )

        new_df = df.copy()
        if comparison_match:
            source_column = self._find_column(df, comparison_match.group(1)) or comparison_match.group(1)
            if source_column not in df.columns:
                return AnalysisResult(
                    tool="create_binary_flag_column",
                    summary=f"I could not find column {comparison_match.group(1)}.",
                    data={"available_columns": list(df.columns)}
                )
            operator = comparison_match.group(2)
            raw_value = comparison_match.group(3).strip().rstrip(".")
            raw_value = re.split(r"\s+(?:as|called|named|field|column)\s+", raw_value, flags=re.IGNORECASE)[0].strip()
            numeric_value = pd.to_numeric(pd.Series([raw_value]), errors="coerce").iloc[0]
            if pd.notna(numeric_value):
                values = pd.to_numeric(new_df[source_column], errors="coerce")
                mask = self._compare_numeric(values, operator, float(numeric_value))
                rule_value = f"{float(numeric_value):g}"
            else:
                values = new_df[source_column].astype(str).str.strip().str.lower()
                compare_value = raw_value.lower()
                mask = self._compare_text(values, operator, compare_value)
                rule_value = raw_value
            new_column = new_column or ("sla_missed" if "sla" in lower_query else f"{source_column}_flag")
            rule = f"{source_column} {operator} {rule_value}"
        elif "backlog" in lower_query and source_column:
            values = new_df[source_column].astype(str).str.lower()
            if any(token in values.to_string() for token in ("closed", "resolved", "complete")):
                mask = ~values.str.contains("closed|resolved|complete", na=False)
                rule = f"{source_column} is not closed/resolved/complete"
            else:
                mask = values.str.contains("backlog|open|pending|new", na=False)
                rule = f"{source_column} contains backlog/open/pending/new"
            new_column = new_column or "is_backlog"
        else:
            return AnalysisResult(
                tool="create_binary_flag_column",
                summary="I could not infer a safe flag rule from the question.",
                data={"available_columns": list(df.columns)}
            )

        new_df[new_column] = mask.fillna(False)
        true_count = int(new_df[new_column].sum())
        return AnalysisResult(
            tool="create_binary_flag_column",
            summary=f"Created {new_column} using rule: {rule}.",
            data={
                "new_column": new_column,
                "rule": rule,
                "true_count": true_count,
                "false_count": int(len(new_df) - true_count),
                "sample": self._records(new_df[[source_column, new_column]].head(self.MAX_RECORDS))
            },
            dataframe=new_df,
            operation_summary=f"Created {new_column} using rule: {rule}.",
            suggested_actions=["use_result_in_chat", "download_csv", "save_dataset", "discard"]
        )

    def _compare_numeric(self, values: pd.Series, operator: str, threshold: float) -> pd.Series:
        if operator == ">":
            return values > threshold
        if operator == ">=":
            return values >= threshold
        if operator == "<":
            return values < threshold
        if operator == "<=":
            return values <= threshold
        if operator in ("=", "=="):
            return values == threshold
        if operator == "!=":
            return values != threshold
        return values == threshold

    def _compare_text(self, values: pd.Series, operator: str, compare_value: str) -> pd.Series:
        if operator == "!=":
            return values != compare_value
        if operator in ("=", "=="):
            return values == compare_value
        return values.str.contains(re.escape(compare_value), na=False)

    def _extract_new_column(self, query: str) -> Optional[str]:
        patterns = [
            r"(?:called|named|as|field|column)\s+`?([a-zA-Z_][a-zA-Z0-9_]*)`?",
            r"`([a-zA-Z_][a-zA-Z0-9_]*)`"
        ]
        for pattern in patterns:
            match = re.search(pattern, query, re.IGNORECASE)
            if match:
                return match.group(1)
        return None
