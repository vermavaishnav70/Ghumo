from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import hashlib
from pathlib import Path

import yaml

PROMPTS_DIR = Path(__file__).resolve().parent

DEFAULT_ACTIVE_VERSIONS: dict[str, str] = {
    "planner": "v1.0.0",
    "editor": "v1.0.0",
    "extractor": "v1.0.0",
}


@dataclass(frozen=True)
class PromptTemplate:
    id: str
    version: str
    sha256_short: str
    version_ref: str
    model_tier: str
    temperature: float
    system: str
    rules: str


@lru_cache(maxsize=32)
def get_prompt(name: str, version: str | None = None) -> PromptTemplate:
    resolved_version = version or DEFAULT_ACTIVE_VERSIONS.get(name, "v1.0.0")
    yaml_path = PROMPTS_DIR / name / f"{resolved_version}.yaml"
    if not yaml_path.exists():
        raise FileNotFoundError(f"Prompt template not found: {yaml_path}")

    raw_bytes = yaml_path.read_bytes()
    sha256_short = hashlib.sha256(raw_bytes).hexdigest()[:8]
    parsed = yaml.safe_load(raw_bytes.decode("utf-8")) or {}

    return PromptTemplate(
        id=str(parsed.get("id") or name),
        version=str(parsed.get("version") or resolved_version),
        sha256_short=sha256_short,
        version_ref=f"{parsed.get('version') or resolved_version}@{sha256_short}",
        model_tier=str(parsed.get("model_tier") or "standard"),
        temperature=float(parsed.get("temperature") or 0.3),
        system=str(parsed.get("system") or "").strip(),
        rules=str(parsed.get("rules") or "").strip(),
    )


def list_active_prompt_versions() -> dict[str, str]:
    versions: dict[str, str] = {}
    for name in DEFAULT_ACTIVE_VERSIONS:
        versions[name] = get_prompt(name).version_ref
    return versions
