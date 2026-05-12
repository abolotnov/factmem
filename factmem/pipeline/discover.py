"""Stage 1: discover source files under root_path."""
import fnmatch
from pathlib import Path

LANG_EXTENSIONS: dict[str, str] = {
    ".py": "python",
    ".java": "java",
    ".go": "go",
}

_DEFAULT_EXCLUDE: list[str] = [
    ".env/**",
    ".venv/**",
    "env/**",
    "venv/**",
    "**/site-packages/**",
    "**/__pycache__/**",
    ".git/**",
    ".factmem/**",
    "node_modules/**",
]


def discover_files(
    root_path: Path,
    include: list[str] | None = None,
    exclude: list[str] | None = None,
    languages: list[str] | None = None,
) -> list[tuple[Path, str]]:
    """Return list of (path, language) for all supported source files."""
    results: list[tuple[Path, str]] = []

    for path in sorted(root_path.rglob("*")):
        if not path.is_file():
            continue
        lang = LANG_EXTENSIONS.get(path.suffix.lower())
        if lang is None:
            continue
        if languages and lang not in languages:
            continue

        rel = path.relative_to(root_path).as_posix()

        if include and not any(fnmatch.fnmatch(rel, pat) for pat in include):
            continue
        all_exclude = _DEFAULT_EXCLUDE + (exclude or [])
        if any(fnmatch.fnmatch(rel, pat) for pat in all_exclude):
            continue

        results.append((path, lang))

    return results
