"""Static validation harness for the Vertex AI migration.

This script intentionally avoids live Vertex AI calls. It validates that the
legacy Azure/OpenAI imports are gone from backend application code and that the
main public service method signatures remain stable for dependent modules.
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND_APP = ROOT / "backend" / "app"
FORBIDDEN_CODE_STRINGS = (
    "AsyncAzureOpenAI",
    "AzureChatOpenAI",
    "langchain_openai",
    "from openai",
    "azure_openai_",
)
EXPECTED_METHODS = {
    ("backend/app/services/chat.py", "ChatService", "process_query"): [
        "self",
        "df",
        "query",
        "context",
    ],
    ("backend/app/services/clustering.py", "ClusteringService", "embed_batch"): [
        "self",
        "texts",
        "model",
        "retries",
    ],
    ("backend/app/services/clustering.py", "ClusteringService", "categorize_and_explain_cluster"): [
        "self",
        "records",
    ],
    ("backend/app/services/clustering.py", "ClusteringService", "process_clustering"): [
        "self",
        "task_id",
        "dataset_id",
        "df",
        "description_column",
        "number_column",
        "n_clusters",
    ],
}


def read_code(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def assert_no_legacy_azure_usage() -> None:
    failures: list[str] = []
    for path in BACKEND_APP.rglob("*.py"):
        rel = path.relative_to(ROOT).as_posix()
        code = read_code(path)
        for forbidden in FORBIDDEN_CODE_STRINGS:
            if forbidden in code:
                failures.append(f"{rel}: contains {forbidden!r}")
    if failures:
        raise AssertionError("Legacy Azure/OpenAI code remains:\n" + "\n".join(failures))


def find_class(tree: ast.AST, class_name: str) -> ast.ClassDef:
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            return node
    raise AssertionError(f"Class {class_name} not found")


def find_method(class_node: ast.ClassDef, method_name: str) -> ast.AsyncFunctionDef | ast.FunctionDef:
    for node in class_node.body:
        if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef)) and node.name == method_name:
            return node
    raise AssertionError(f"Method {class_node.name}.{method_name} not found")


def assert_signatures_stable() -> None:
    for (rel_path, class_name, method_name), expected_args in EXPECTED_METHODS.items():
        tree = ast.parse(read_code(ROOT / rel_path))
        class_node = find_class(tree, class_name)
        method_node = find_method(class_node, method_name)
        actual_args = [arg.arg for arg in method_node.args.args]
        if actual_args != expected_args:
            raise AssertionError(
                f"{class_name}.{method_name} args changed: "
                f"expected {expected_args}, got {actual_args}"
            )


def assert_vertex_config_exists() -> None:
    config_code = read_code(ROOT / "backend" / "app" / "config.py")
    required_settings = (
        "vertex_project_id",
        "vertex_location",
        "vertex_model_name",
        "vertex_embedding_model_name",
        "vertex_embedding_max_tokens",
    )
    missing = [setting for setting in required_settings if setting not in config_code]
    if missing:
        raise AssertionError(f"Missing Vertex settings: {missing}")


def main() -> None:
    assert_no_legacy_azure_usage()
    assert_signatures_stable()
    assert_vertex_config_exists()
    print("Vertex migration static validation passed.")


if __name__ == "__main__":
    main()
