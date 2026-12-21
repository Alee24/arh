#!/usr/bin/env python3
"""CLI for the MSc Thesis Harvest Campaign Manager & Bundle Exporter.

Examples:
  python3 scripts/thesis_campaign_cli.py health-check
  python3 scripts/thesis_campaign_cli.py repair-canonical
  python3 scripts/thesis_campaign_cli.py run --name "Kenya_Pilot_2014_2020" --repos uon,strathmore --target 10 --min-year 2014 --max-year 2020
  python3 scripts/thesis_campaign_cli.py export --campaign-id 1 --word-cap 6000 --batch-size 25
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.core.config import get_settings
from backend.app.db.session import SessionLocal
from backend.app.models.models import HarvestCampaign, HarvestQuota
from backend.app.services.thesis_bundle_exporter import export_msc_thesis_bundle
from backend.app.services.thesis_campaign_service import (
    build_default_quotas,
    check_kenyan_repository_health,
    ensure_kenyan_repositories_registered,
    execute_thesis_campaign,
    repair_canonical_institutions_and_repos,
    retry_failed_campaign_downloads,
)
from backend.app.services.thesis_guardrails import KENYAN_THESIS_REPOSITORIES


def main() -> int:
    parser = argparse.ArgumentParser(description="ARH MSc Thesis Campaign CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_hc = sub.add_parser("health-check", help="Check connection health of all 8 Kenyan repositories")
    p_hc.add_argument("--repos", default="", help="Comma-separated repo keys (e.g. uon,strathmore,ku)")

    sub.add_parser("repair-canonical", help="Non-destructively repair canonical institution names in DB")

    p_run = sub.add_parser("run", help="Create and run a targeted stratified MSc thesis harvest campaign")
    p_run.add_argument("--name", required=True)
    p_run.add_argument("--repos", default="uon,strathmore", help="Comma-separated preset keys")
    p_run.add_argument("--target", type=int, default=200)
    p_run.add_argument("--min-year", type=int, default=2014)
    p_run.add_argument("--max-year", type=int, default=2020)
    p_run.add_argument("--min-words", type=int, default=500)
    p_run.add_argument("--min-quality", type=float, default=0.75)
    p_run.add_argument("--max-inst-share", type=float, default=0.40)
    p_run.add_argument("--max-scan-per-repo", type=int, default=None)
    p_run.add_argument("--delay", type=float, default=1.5)

    p_ret = sub.add_parser("retry-failed", help="Retry failed PDF downloads for a campaign without re-scraping")
    p_ret.add_argument("--campaign-id", type=int, required=True)
    p_ret.add_argument("--limit", type=int, default=100)

    p_exp = sub.add_parser("export", help="Export MSc Thesis Bundle (Turnitin/DrillBit + Pipeline Ready)")
    p_exp.add_argument("--campaign-id", type=int, required=True)
    p_exp.add_argument("--word-cap", type=int, default=6000)
    p_exp.add_argument("--batch-size", type=int, default=25)

    args = parser.parse_args()

    if args.cmd == "health-check":
        wanted = {k.strip() for k in args.repos.split(",") if k.strip()}
        out = [
            {"key": s["key"], **check_kenyan_repository_health(s["url"], oai_pmh_url=s.get("oai_pmh_url"))}
            for s in KENYAN_THESIS_REPOSITORIES
            if not wanted or s["key"] in wanted
        ]
        print(json.dumps(out, indent=2))
        return 0

    if args.cmd == "repair-canonical":
        with SessionLocal() as db:
            res = repair_canonical_institutions_and_repos(db)
            print(json.dumps(res, indent=2))
        return 0

    if args.cmd == "run":
        keys = [k.strip() for k in args.repos.split(",") if k.strip()]
        with SessionLocal() as db:
            repos = ensure_kenyan_repositories_registered(db, selected_keys=keys)
            d_quotas, t_quotas = build_default_quotas(args.target)
            c = HarvestCampaign(
                name=args.name,
                status="queued",
                min_year=args.min_year,
                max_year=args.max_year,
                target_total_docs=args.target,
                max_institution_share=args.max_inst_share,
                language="en",
                min_body_words=args.min_words,
                min_extraction_quality=args.min_quality,
                repository_ids=[r.id for r in repos],
                discipline_quotas=d_quotas,
                doc_type_quotas=t_quotas,
            )
            db.add(c)
            db.flush()
            for disc, tgt in d_quotas.items():
                db.add(HarvestQuota(campaign_id=c.id, dimension="discipline", bucket_key=disc, target_count=tgt))
            for dt, tgt in t_quotas.items():
                db.add(HarvestQuota(campaign_id=c.id, dimension="doc_type", bucket_key=dt, target_count=tgt))
            db.commit()
            cid = c.id

        res = execute_thesis_campaign(
            cid,
            max_scan_per_repo=args.max_scan_per_repo,
            polite_delay_seconds=args.delay,
        )
        print(json.dumps(res, indent=2))
        return 0

    if args.cmd == "retry-failed":
        with SessionLocal() as db:
            c = db.get(HarvestCampaign, args.campaign_id)
            if not c:
                print("Campaign not found", file=sys.stderr)
                return 1
            res = retry_failed_campaign_downloads(db, c, limit=args.limit)
            print(json.dumps(res, indent=2))
        return 0

    if args.cmd == "export":
        settings = get_settings()
        with SessionLocal() as db:
            c = db.get(HarvestCampaign, args.campaign_id)
            if not c:
                print("Campaign not found", file=sys.stderr)
                return 1
            export_dir = settings.data_dir / "thesis_corpus" / f"campaign_{c.id}" / "msc_thesis_bundle"
            res = export_msc_thesis_bundle(
                db,
                export_dir=export_dir,
                campaign=c,
                repository_ids=list(c.repository_ids or []),
                min_year=c.min_year,
                max_year=c.max_year,
                min_body_words=c.min_body_words,
                min_extraction_quality=c.min_extraction_quality,
                upload_word_cap=args.word_cap if args.word_cap > 0 else None,
                upload_batch_size=args.batch_size,
            )
            c.export_bundle_path = res["bundle_zip_path"]
            c.screening_funnel = res["screening_funnel"]
            db.commit()
            print(json.dumps(res, indent=2))
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
