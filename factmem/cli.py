"""CLI entry point: code-knowledge-index."""
import logging
import sys
from pathlib import Path

import click

from factmem.pipeline import extractor
from factmem.pipeline.writer import write_snapshot, write_snapshot_flat


@click.command("code-knowledge-index")
@click.option("--project-id", required=True, help="Project identifier")
@click.option("--snapshot-id", required=True, help="Snapshot identifier (e.g. git SHA)")
@click.option("--root-path", required=True, type=click.Path(exists=True, file_okay=False), help="Repository root")
@click.option("--output-path", default=None, type=click.Path(file_okay=False),
              help="Output directory (required unless --factmem is set)")
@click.option("--factmem", "use_factmem", is_flag=True, default=False,
              help="Write snapshot flat to <root-path>/.factmem/ (for use with factmem-mcp)")
@click.option("--include", multiple=True, help="Include glob patterns (relative to root)")
@click.option("--exclude", multiple=True, help="Exclude glob patterns (relative to root)")
@click.option("--language", "languages", multiple=True, help="Restrict to language(s)")
@click.option("--verbose", is_flag=True, default=False, help="Debug logging")
def main(
    project_id: str,
    snapshot_id: str,
    root_path: str,
    output_path: str | None,
    use_factmem: bool,
    include: tuple[str, ...],
    exclude: tuple[str, ...],
    languages: tuple[str, ...],
    verbose: bool,
) -> None:
    if not use_factmem and not output_path:
        raise click.UsageError("--output-path is required unless --factmem is set")

    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(stream=sys.stderr, level=level,
                        format="%(asctime)s %(levelname)s %(message)s")

    try:
        snap = extractor.run(
            project_id=project_id,
            snapshot_id=snapshot_id,
            root_path=Path(root_path),
            include=list(include) or None,
            exclude=list(exclude) or None,
            languages=list(languages) or None,
        )
        if use_factmem:
            flat_dir = Path(root_path) / ".factmem"
            write_snapshot_flat(snap, flat_dir)
            click.echo(f"Snapshot written to {flat_dir}", err=False)
        else:
            out_dir = write_snapshot(snap, Path(output_path))  # type: ignore[arg-type]
            click.echo(f"Snapshot written to {out_dir}", err=False)
    except Exception as exc:
        click.echo(f"ERROR: {exc}", err=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
