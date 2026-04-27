import toml
from pathlib import Path

DEFAULT_DOC_THRESHOLD = 0.45


def load_config(config_path: str = ".orchestrator.toml") -> dict:
    if Path(config_path).exists():
        with open(config_path) as f:
            return toml.load(f)
    return {}


def get_doc_threshold(cli_value: float | None, config: dict) -> float:
    if cli_value is not None:
        return cli_value
    return config.get("context", {}).get("doc_threshold", DEFAULT_DOC_THRESHOLD)
