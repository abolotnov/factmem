"""Dataclasses and Parquet schema constants for factmem v0.1."""
from dataclasses import dataclass, field
import pyarrow as pa

ENTITY_SCHEMA = pa.schema([
    pa.field("project_id", pa.string()),
    pa.field("snapshot_id", pa.string()),
    pa.field("id", pa.string()),
    pa.field("type", pa.string()),
    pa.field("name", pa.string()),
    pa.field("language", pa.string()),
    pa.field("parent_id", pa.string()),
    pa.field("source_ref", pa.string()),
    pa.field("attrs_json", pa.string()),
])

FACT_SCHEMA = pa.schema([
    pa.field("project_id", pa.string()),
    pa.field("snapshot_id", pa.string()),
    pa.field("subject", pa.string()),
    pa.field("predicate", pa.string()),
    pa.field("object", pa.string()),
    pa.field("value", pa.string()),
    pa.field("source_ref", pa.string()),
    pa.field("language", pa.string()),
])

FILE_SCHEMA = pa.schema([
    pa.field("project_id", pa.string()),
    pa.field("snapshot_id", pa.string()),
    pa.field("path", pa.string()),
    pa.field("language", pa.string()),
    pa.field("content_hash", pa.string()),
    pa.field("text", pa.string()),
])


@dataclass
class Entity:
    project_id: str
    snapshot_id: str
    id: str
    type: str
    name: str
    language: str
    parent_id: str
    source_ref: str
    attrs_json: str = "{}"


@dataclass
class Fact:
    project_id: str
    snapshot_id: str
    subject: str
    predicate: str
    object: str = ""
    value: str = ""
    source_ref: str = ""
    language: str = ""


@dataclass
class FileRecord:
    project_id: str
    snapshot_id: str
    path: str
    language: str
    content_hash: str
    text: str


@dataclass
class Snapshot:
    project_id: str
    snapshot_id: str
    entities: list[Entity] = field(default_factory=list)
    facts: list[Fact] = field(default_factory=list)
    files: list[FileRecord] = field(default_factory=list)
