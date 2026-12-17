"""CLI script to ingest the generated knowledge base into Qdrant + SQLite (idempotent on unchanged docs)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from api.config import get_settings
from api.main import build_container


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest Northwind KB into Qdrant and SQLite.")
    parser.add_argument("--data-dir", type=Path, default=None)
    parser.add_argument("--force", action="store_true", help="Rebuild collection from scratch.")
    args = parser.parse_args()

    settings = get_settings()
    if args.data_dir:
        settings.data_dir = args.data_dir
    container = build_container(settings)
    before_embeds = container.llm.embedding_call_count
    summary = container.ingestion.ingest_manifest(settings.data_dir, force=args.force)
    after_embeds = container.llm.embedding_call_count
    summary["embedding_calls"] = after_embeds - before_embeds
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
