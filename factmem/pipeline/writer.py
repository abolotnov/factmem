"""Stage 6: write Parquet artifacts and manifest.json."""
import dataclasses
import json
from datetime import datetime, timezone
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from factmem.schema import ENTITY_SCHEMA, FACT_SCHEMA, FILE_SCHEMA, Snapshot

GENERATOR_NAME = "code-knowledge-pipeline"
GENERATOR_VERSION = "0.1.0"
SPEC_VERSION = "0.1"


def write_snapshot(snap: Snapshot, output_path: Path) -> Path:
    """Write all artifacts to output_path/project_id=X/snapshot_id=Y/. Returns snapshot dir."""
    snap_dir = output_path / f"project_id={snap.project_id}" / f"snapshot_id={snap.snapshot_id}"
    snap_dir.mkdir(parents=True, exist_ok=True)

    _write_entities(snap, snap_dir)
    _write_facts(snap, snap_dir)
    _write_files(snap, snap_dir)
    _write_manifest(snap, snap_dir)

    return snap_dir


def write_snapshot_flat(snap: Snapshot, snap_dir: Path) -> None:
    """Write all artifacts directly to snap_dir (no project_id/snapshot_id subdirs)."""
    snap_dir.mkdir(parents=True, exist_ok=True)
    _write_entities(snap, snap_dir)
    _write_facts(snap, snap_dir)
    _write_files(snap, snap_dir)
    _write_manifest(snap, snap_dir)


def _rows(objects: list, fields: list[str]) -> dict[str, list]:
    cols: dict[str, list] = {f: [] for f in fields}
    for obj in objects:
        d = dataclasses.asdict(obj)
        for f in fields:
            cols[f].append(d[f])
    return cols


def _write_entities(snap: Snapshot, snap_dir: Path) -> None:
    fields = [f.name for f in ENTITY_SCHEMA]
    cols = _rows(snap.entities, fields)
    table = pa.table({f: pa.array(cols[f], type=ENTITY_SCHEMA.field(f).type) for f in fields})
    pq.write_table(table, snap_dir / "entities.parquet")


def _write_facts(snap: Snapshot, snap_dir: Path) -> None:
    fields = [f.name for f in FACT_SCHEMA]
    cols = _rows(snap.facts, fields)
    table = pa.table({f: pa.array(cols[f], type=FACT_SCHEMA.field(f).type) for f in fields})
    pq.write_table(table, snap_dir / "facts.parquet")


def _write_files(snap: Snapshot, snap_dir: Path) -> None:
    fields = [f.name for f in FILE_SCHEMA]
    cols = _rows(snap.files, fields)
    table = pa.table({f: pa.array(cols[f], type=FILE_SCHEMA.field(f).type) for f in fields})
    pq.write_table(table, snap_dir / "files.parquet")


def _write_manifest(snap: Snapshot, snap_dir: Path) -> None:
    langs = sorted({e.language for e in snap.entities})
    manifest = {
        "spec_version": SPEC_VERSION,
        "project_id": snap.project_id,
        "snapshot_id": snap.snapshot_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "languages": langs,
        "entity_count": len(snap.entities),
        "fact_count": len(snap.facts),
        "file_count": len(snap.files),
        "generator": {
            "name": GENERATOR_NAME,
            "version": GENERATOR_VERSION,
        },
    }
    (snap_dir / "manifest.json").write_text(json.dumps(manifest, indent=2))
