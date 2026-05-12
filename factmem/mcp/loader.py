"""Load a snapshot from Parquet files into memory."""
import json
from dataclasses import dataclass
from pathlib import Path

import pyarrow.parquet as pq


@dataclass
class SnapshotData:
    project_id: str
    snapshot_id: str
    manifest: dict
    entities: list[dict]       # list of row dicts
    facts: list[dict]
    files: list[dict]
    # indexes
    entity_by_id: dict[str, dict]
    entity_by_name: dict[str, list[dict]]   # name -> [entity, ...]
    facts_by_subject: dict[str, list[dict]]
    facts_by_object: dict[str, list[dict]]
    file_by_path: dict[str, dict]


def load(snapshot_dir: Path) -> SnapshotData:
    manifest = json.loads((snapshot_dir / "manifest.json").read_text())

    entities = _read_parquet(snapshot_dir / "entities.parquet")
    facts = _read_parquet(snapshot_dir / "facts.parquet")
    files = _read_parquet(snapshot_dir / "files.parquet")

    entity_by_id: dict[str, dict] = {e["id"]: e for e in entities}
    entity_by_name: dict[str, list[dict]] = {}
    for e in entities:
        entity_by_name.setdefault(e["name"], []).append(e)
        # also index by short name (last segment)
        short = e["name"].split(".")[-1]
        if short != e["name"]:
            entity_by_name.setdefault(short, []).append(e)

    facts_by_subject: dict[str, list[dict]] = {}
    facts_by_object: dict[str, list[dict]] = {}
    for f in facts:
        facts_by_subject.setdefault(f["subject"], []).append(f)
        if f["object"]:
            facts_by_object.setdefault(f["object"], []).append(f)

    file_by_path: dict[str, dict] = {f["path"]: f for f in files}

    return SnapshotData(
        project_id=manifest["project_id"],
        snapshot_id=manifest["snapshot_id"],
        manifest=manifest,
        entities=entities,
        facts=facts,
        files=files,
        entity_by_id=entity_by_id,
        entity_by_name=entity_by_name,
        facts_by_subject=facts_by_subject,
        facts_by_object=facts_by_object,
        file_by_path=file_by_path,
    )


def find_factmem_dir(start: Path) -> Path | None:
    """Walk up from start looking for .factmem/ with a valid manifest.json."""
    current = start.resolve()
    while True:
        candidate = current / ".factmem"
        if (candidate / "manifest.json").exists():
            return candidate
        parent = current.parent
        if parent == current:
            return None
        current = parent


def _read_parquet(path: Path) -> list[dict]:
    table = pq.ParquetFile(path).read()
    return table.to_pylist()
