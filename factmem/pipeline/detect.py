"""Stage 2: language detection (extension-based)."""
from pathlib import Path

EXT_TO_LANG: dict[str, str] = {
    ".py": "python",
    ".java": "java",
    ".go": "go",
}


def detect_language(path: Path) -> str | None:
    return EXT_TO_LANG.get(path.suffix.lower())
