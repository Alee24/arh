#!/usr/bin/env python3
"""CLI for extracting v4.0 MSc Thesis stylometric/linguistic features across downloaded documents
and exporting the Thesis Features + 5 AI Detectors CSV."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from backend.app.db.session import SessionLocal
from backend.app.services.document_feature_service import (
    iter_thesis_features_csv,
    run_bulk_document_feature_extraction,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="ARH Thesis Document Feature Extractor CLI")
    parser.add_argument("--repository-id", type=int, default=None)
    parser.add_argument("--campaign-id", type=int, default=None)
    parser.add_argument("--included-only", action="store_true")
    parser.add_argument("--force", action="store_true", help="Re-extract even if v4.0 features already exist")
    parser.add_argument("--no-spacy", action="store_true", help="Use fast rule-based POS/syntax instead of spaCy")
    parser.add_argument("--export-csv", type=str, default=None, help="Optional output path to write CSV")
    args = parser.parse_args()

    res = run_bulk_document_feature_extraction(
        repository_id=args.repository_id,
        campaign_id=args.campaign_id,
        included_only=args.included_only,
        force_reextract=args.force,
        use_spacy=not args.no_spacy,
    )
    print(json.dumps(res, indent=2))

    if args.export_csv:
        out = Path(args.export_csv)
        out.parent.mkdir(parents=True, exist_ok=True)
        with SessionLocal() as db, out.open("wb") as fh:
            for chunk in iter_thesis_features_csv(
                db,
                repository_id=args.repository_id,
                campaign_id=args.campaign_id,
                included_only=args.included_only,
            ):
                fh.write(chunk)
        print(f"Exported CSV to {out} ({out.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
