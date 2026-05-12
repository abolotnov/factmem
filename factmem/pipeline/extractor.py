"""Orchestrate all pipeline stages for a project root."""
import hashlib
import logging
from pathlib import Path

from factmem.pipeline.discover import discover_files
from factmem.pipeline import parse_python
from factmem.schema import Entity, Fact, FileRecord, Snapshot

log = logging.getLogger(__name__)

PARSERS = {
    "python": parse_python.extract,
}


def run(
    project_id: str,
    snapshot_id: str,
    root_path: Path,
    include: list[str] | None = None,
    exclude: list[str] | None = None,
    languages: list[str] | None = None,
) -> Snapshot:
    snap = Snapshot(project_id=project_id, snapshot_id=snapshot_id)

    files = discover_files(root_path, include=include, exclude=exclude, languages=languages)
    log.info("Discovered %d files", len(files))

    for file_path, lang in files:
        if lang not in PARSERS:
            log.debug("No parser for %s, skipping %s", lang, file_path)
            continue

        source = file_path.read_bytes()
        content_hash = hashlib.sha256(source).hexdigest()
        rel = file_path.relative_to(root_path).as_posix()

        snap.files.append(FileRecord(
            project_id=project_id,
            snapshot_id=snapshot_id,
            path=rel,
            language=lang,
            content_hash=content_hash,
            text=source.decode("utf-8", errors="replace"),
        ))

        log.debug("Parsing %s (%s)", rel, lang)
        parser = PARSERS[lang]
        entities, facts = parser(
            file_path=file_path,
            root_path=root_path,
            project_id=project_id,
            snapshot_id=snapshot_id,
            source=source,
        )
        snap.entities.extend(entities)
        snap.facts.extend(facts)
        log.debug("  → %d entities, %d facts", len(entities), len(facts))

    log.info("Total: %d entities, %d facts, %d files",
             len(snap.entities), len(snap.facts), len(snap.files))
    return snap
