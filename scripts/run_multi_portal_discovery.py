"""CLI runner for live multi-portal job discovery and pipeline execution."""
import asyncio
import json
from pathlib import Path

from app.config import BASE_DIR, settings
from app.services.discovery_service import run_multi_portal_discovery


async def main() -> None:
    assert settings.SUBMISSION_STOP_BEFORE_SUBMIT is True, "SUBMISSION_STOP_BEFORE_SUBMIT must remain true"
    result = await run_multi_portal_discovery(
        candidate_id=4,
        criteria={"keywords": "Procurement Manager", "location": "Dubai, UAE"},
        portals=["linkedin", "indeed", "foundit", "monster"],
        max_details_per_portal=8,
        min_score_for_prepare=70.0,
    )
    out_path = Path(BASE_DIR) / "logs" / "multi_portal_discovery_report.json"
    out_path.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    print(f"Report saved to {out_path}")
    print("Execution time (s):", result["execution_time_seconds"])
    print("Portal reports:", json.dumps(result["portal_reports"], indent=2))
    print(
        f"Totals -> discovered={result['total_discovered']}, unique={result['unique_vacancies']}, "
        f"duplicates={result['duplicates_removed']}, descriptions_extracted={result['descriptions_extracted']}, "
        f"eligible={result['eligible_count']}, needs_confirmation={result['needs_confirmation_count']}, "
        f"ineligible={result['ineligible_count']}, prepared={result['applications_prepared']}"
    )


if __name__ == "__main__":
    asyncio.run(main())
