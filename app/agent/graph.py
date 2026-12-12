"""
LangGraph StateGraph for the continuous JobApplicationManager agent.
Reuses existing discovery connectors, duplicate detection, 100-point scoring,
application preparation, and mandatory human-approval guardrails.
"""
import asyncio
import json
import random
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Type

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app.agent.state import JobAgentState
from app.ai.llamacpp_provider import LlamaCppProvider
from app.applications.approval_manager import ApprovalManager
from app.applications.submission_manager import SubmissionManager
from app.browser.connectors.base import JobSourceConnector
from app.browser.connectors.foundit import FounditConnector
from app.browser.connectors.indeed import IndeedConnector
from app.browser.connectors.linkedin import LinkedInConnector
from app.browser.connectors.monster import MonsterConnector
from app.browser.connectors.naukri_gulf import NaukriGulfConnector
from app.config import settings
from app.core.logging_config import logger
from app.core.recovery import reconcile_application_states
from app.core.workflow import ApplicationWorkflow
from app.database.database import SessionLocal
from app.database.models import Application, Candidate, Job, JobSource, SystemEvent

CONNECTOR_REGISTRY: Dict[str, Type[JobSourceConnector]] = {
    "linkedin": LinkedInConnector,
    "indeed": IndeedConnector,
    "naukri_gulf": NaukriGulfConnector,
    "foundit": FounditConnector,
    "monster": MonsterConnector,
}


def _default_sources() -> List[str]:
    raw = getattr(settings, "AGENT_SOURCES", "linkedin,indeed,naukri_gulf,foundit")
    return [s.strip() for s in raw.split(",") if s.strip()]


def parse_intent(state: JobAgentState) -> Dict[str, Any]:
    """Normalize orchestrator command or parse natural-language Studio/Chat command."""
    explicit_cmd = state.get("command")
    messages = state.get("messages") or []

    if explicit_cmd in {"cycle", "status", "approve", "idle"}:
        return {"command": explicit_cmd}

    if messages and isinstance(messages[-1], HumanMessage):
        text = str(messages[-1].content).strip()
        lower = text.lower()

        if lower in {"status", "health", "summary", "check"}:
            return {"command": "status"}

        approve_match = re.match(r"^approve\s+([a-zA-Z0-9_-]+)$", lower)
        if approve_match:
            return {
                "command": "approve",
                "approve_application_id": approve_match.group(1),
            }

        if lower.startswith("search "):
            keywords = text[7:].strip()
            criteria = dict(state.get("search_criteria") or {})
            criteria["keywords"] = keywords
            return {"command": "cycle", "search_criteria": criteria}

    return {"command": "cycle"}


async def reconcile_and_health(state: JobAgentState) -> Dict[str, Any]:
    """Run startup/cycle state reconciliation, LLM health check, and candidate resolution."""
    errors = list(state.get("errors") or [])
    reconcile_result = reconcile_application_states()

    llm_health = await LlamaCppProvider().health_check()

    candidate_id = state.get("candidate_id")
    search_criteria = dict(state.get("search_criteria") or {})

    with SessionLocal() as db:
        candidate = (
            db.query(Candidate).filter(Candidate.id == candidate_id).first()
            if candidate_id
            else db.query(Candidate).first()
        )
        if candidate:
            candidate_id = candidate.id
            if not search_criteria.get("keywords") and candidate.preferred_titles:
                try:
                    titles = json.loads(candidate.preferred_titles)
                    if isinstance(titles, list) and titles:
                        search_criteria["keywords"] = titles[0]
                except Exception:
                    pass
            if not search_criteria.get("location") and candidate.preferred_locations:
                try:
                    locs = json.loads(candidate.preferred_locations)
                    if isinstance(locs, list) and locs:
                        search_criteria["location"] = locs[0]
                except Exception:
                    pass
        else:
            errors.append("No candidate profile found in database; discovery will run without scoring.")

    return {
        "candidate_id": candidate_id,
        "sources": state.get("sources") or _default_sources(),
        "search_criteria": search_criteria,
        "min_score_for_prepare": float(
            state.get("min_score_for_prepare", getattr(settings, "AGENT_MIN_SCORE", 70.0))
        ),
        "health": {
            "recovery": reconcile_result,
            "llamacpp": llm_health,
        },
        "errors": errors,
    }


def route_command(state: JobAgentState) -> str:
    """Route graph execution based on normalized command."""
    cmd = state.get("command", "cycle")
    if cmd == "status":
        return "report_status"
    if cmd == "approve":
        return "handle_approval"
    if cmd == "idle":
        return "report_status"
    return "discover_jobs"


async def discover_jobs(state: JobAgentState) -> Dict[str, Any]:
    """Discover jobs across configured connectors (or pass through pre-seeded jobs)."""
    preseeded = state.get("discovered_jobs")
    if preseeded is not None:
        return {"discovered_jobs": preseeded}

    sources = state.get("sources") or _default_sources()
    criteria = state.get("search_criteria") or {}
    errors = list(state.get("errors") or [])
    discovered: List[Dict[str, Any]] = []

    if not criteria.get("keywords"):
        logger.info("No search keywords configured; skipping live connector scraping this cycle.")
        return {"discovered_jobs": [], "errors": errors}

    for source_code in sources:
        connector_cls = CONNECTOR_REGISTRY.get(source_code)
        if not connector_cls:
            errors.append(f"Unknown job source connector: {source_code}")
            continue

        connector = connector_cls()
        try:
            connected = await connector.connect()
            if not connected:
                reason = connector.last_access_error or "connector unreachable or blocked"
                errors.append(f"{source_code}: access_failed - {reason}")
                continue
            listings = await connector.search_jobs(criteria)
            if connector.last_access_error:
                errors.append(f"{source_code}: access_failed - {connector.last_access_error}")
                continue
            max_details = int(criteria.get("max_details_per_portal", 10))
            for idx, item in enumerate(listings):
                item.setdefault("source_code", source_code)
                if idx < max_details and item.get("job_url"):
                    try:
                        details = await connector.extract_job_details(item["job_url"])
                        desc = (details.get("description_raw") or "").strip()
                        if desc:
                            item["description_raw"] = desc
                            item["description_extracted"] = True
                        else:
                            item["description_extracted"] = False
                        if details.get("location") and not item.get("location"):
                            item["location"] = details["location"]
                    except Exception as det_exc:
                        logger.debug("Detail extraction failed on %s for %s: %s", source_code, item.get("job_url"), det_exc)
                        item["description_extracted"] = False
                discovered.append(item)
        except Exception as exc:
            logger.warning("Discovery error on %s: %s", source_code, exc)
            errors.append(f"{source_code}: {exc}")
        finally:
            try:
                await connector.close()
            except Exception:
                pass

    return {"discovered_jobs": discovered, "errors": errors}


async def ingest_and_score(state: JobAgentState) -> Dict[str, Any]:
    """Deduplicate, persist, and score discovered jobs using ApplicationWorkflow."""
    discovered = state.get("discovered_jobs") or []
    candidate_id = state.get("candidate_id")
    errors = list(state.get("errors") or [])
    results: List[Dict[str, Any]] = []

    if not discovered:
        return {"ingested_results": [], "errors": errors}

    workflow = ApplicationWorkflow()
    with SessionLocal() as db:
        for job_data in discovered:
            source_code = job_data.get("source_code", "linkedin")
            source = db.query(JobSource).filter(JobSource.code == source_code).first()
            if not source:
                errors.append(f"JobSource '{source_code}' missing in database")
                continue

            payload = dict(job_data)
            payload["source_id"] = source.id
            try:
                res = await workflow.ingest_job(
                    db,
                    payload,
                    auto_score_candidate_id=candidate_id,
                )
                results.append(res)
            except Exception as exc:
                logger.warning("Ingest failed for '%s': %s", job_data.get("title"), exc)
                errors.append(f"ingest({job_data.get('title')}): {exc}")

    return {"ingested_results": results, "errors": errors}


async def prepare_applications(state: JobAgentState) -> Dict[str, Any]:
    """Prepare tailored cover letters & draft answers for eligible high-scoring jobs."""
    candidate_id = state.get("candidate_id")
    min_score = float(state.get("min_score_for_prepare", 70.0))
    ingested = state.get("ingested_results") or []
    errors = list(state.get("errors") or [])
    queued: List[Dict[str, Any]] = []

    if not candidate_id or not ingested:
        return {"queued_applications": [], "errors": errors}

    workflow = ApplicationWorkflow()
    with SessionLocal() as db:
        for item in ingested:
            if item.get("is_duplicate"):
                continue
            score = item.get("score")
            if score is None or float(score) < min_score:
                continue

            job_id = item["job_id"]
            try:
                app = await workflow.prepare_application_for_job(db, job_id, candidate_id)
                queued.append({
                    "application_id": app.id,
                    "job_id": job_id,
                    "status": app.status,
                    "score": score,
                })
            except ValueError as exc:
                # Duplicate application or validation guard — expected in continuous loops
                logger.debug("Skipping prepare for job %s: %s", job_id, exc)
            except Exception as exc:
                logger.warning("Prepare failed for job %s: %s", job_id, exc)
                errors.append(f"prepare({job_id}): {exc}")

    return {"queued_applications": queued, "errors": errors}


def route_after_prepare(state: JobAgentState) -> str:
    """Pause for human-in-the-loop approval only when interactive_approval is enabled."""
    if state.get("interactive_approval") and state.get("queued_applications"):
        return "human_approval_gate"
    return "submit_approved_applications"


def human_approval_gate(state: JobAgentState) -> Dict[str, Any]:
    """LangGraph native interrupt() so Studio or an orchestrator can approve/reject queued apps."""
    queued = state.get("queued_applications") or []
    decision = interrupt({
        "type": "application_approval_required",
        "message": "Applications are queued in QUEUED_FOR_APPROVAL. Approve or skip.",
        "queued_applications": queued,
    })

    if isinstance(decision, dict) and decision.get("approve_ids"):
        with SessionLocal() as db:
            for app_id in decision["approve_ids"]:
                try:
                    ApprovalManager.approve_application(
                        db,
                        application_id=app_id,
                        approved_by=decision.get("approved_by", "langgraph_operator"),
                        comments=decision.get("comments", "Approved via LangGraph interrupt"),
                    )
                except Exception as exc:
                    logger.warning("Interrupt approval failed for %s: %s", app_id, exc)

    return {"approval_decision": decision}


def handle_approval(state: JobAgentState) -> Dict[str, Any]:
    """Handle explicit approve <application_id> command from Studio or orchestrator."""
    app_id = state.get("approve_application_id")
    errors = list(state.get("errors") or [])
    if not app_id:
        errors.append("approve command missing approve_application_id")
        return {"errors": errors}

    with SessionLocal() as db:
        try:
            app = ApprovalManager.approve_application(
                db,
                application_id=app_id,
                approved_by="langgraph_operator",
                comments="Approved via LangGraph command",
            )
            return {"approval_decision": {"approved_id": app.id, "status": app.status}}
        except Exception as exc:
            errors.append(f"approve({app_id}): {exc}")
            return {"errors": errors}


async def submit_approved_applications(state: JobAgentState) -> Dict[str, Any]:
    """Automatically submit APPROVED applications via real browser automation (rate-limited)."""
    errors = list(state.get("errors") or [])
    max_per_cycle = max(1, int(settings.MAX_SUBMISSIONS_PER_CYCLE))

    with SessionLocal() as db:
        approved_ids = [
            row[0]
            for row in db.query(Application.id)
            .filter(Application.status == "APPROVED")
            .order_by(Application.updated_at.asc())
            .limit(max_per_cycle)
            .all()
        ]

    if not approved_ids:
        return {"errors": errors}

    for idx, app_id in enumerate(approved_ids):
        if idx > 0:
            delay = random.uniform(settings.SUBMISSION_DELAY_MIN_SEC, settings.SUBMISSION_DELAY_MAX_SEC)
            await asyncio.sleep(delay)
        with SessionLocal() as db:
            try:
                app = await SubmissionManager.submit_application(db, app_id, submission_method="AUTOMATED")
                logger.info("Auto-submit finished for %s -> status=%s", app_id, app.status)
            except Exception as exc:
                logger.warning("Auto-submit failed for %s: %s", app_id, exc)
                errors.append(f"submit({app_id}): {exc}")

    return {"errors": errors}


def report_status(state: JobAgentState) -> Dict[str, Any]:
    """Summarize DB + cycle state and append an AIMessage for Studio / Agent Chat UI."""
    cycle_count = int(state.get("cycle_count") or 0) + 1
    now_iso = datetime.now(timezone.utc).isoformat()

    with SessionLocal() as db:
        total_jobs = db.query(Job).count()
        queued_count = db.query(Application).filter(Application.status == "QUEUED_FOR_APPROVAL").count()
        approved_count = db.query(Application).filter(Application.status == "APPROVED").count()
        submitted_count = db.query(Application).filter(Application.status == "SUBMITTED").count()

        summary = {
            "cycle_count": cycle_count,
            "last_run_at": now_iso,
            "command": state.get("command", "cycle"),
            "discovered_this_cycle": len(state.get("discovered_jobs") or []),
            "ingested_this_cycle": len(state.get("ingested_results") or []),
            "queued_this_cycle": len(state.get("queued_applications") or []),
            "db_totals": {
                "jobs": total_jobs,
                "queued_for_approval": queued_count,
                "approved": approved_count,
                "submitted": submitted_count,
            },
            "llamacpp_status": (state.get("health") or {}).get("llamacpp", {}).get("status", "unknown"),
            "errors": state.get("errors") or [],
        }

        db.add(SystemEvent(
            event_type="LANGGRAPH_AGENT_CYCLE",
            severity="INFO" if not summary["errors"] else "WARNING",
            message=json.dumps(summary),
        ))
        db.commit()

    reply = (
        f"Cycle #{cycle_count} ({summary['command']}) complete at {now_iso}.\n"
        f"- Discovered: {summary['discovered_this_cycle']} | Ingested: {summary['ingested_this_cycle']} | "
        f"Newly queued: {summary['queued_this_cycle']}\n"
        f"- Database totals: {total_jobs} jobs | {queued_count} queued for approval | "
        f"{approved_count} approved | {submitted_count} submitted\n"
        f"- llama.cpp: {summary['llamacpp_status']}"
    )
    if summary["errors"]:
        reply += f"\n- Warnings/Errors: {'; '.join(summary['errors'])}"

    return {
        "cycle_count": cycle_count,
        "last_run_at": now_iso,
        "status_summary": summary,
        "discovered_jobs": None,
        "messages": [AIMessage(content=reply)],
    }


def build_job_agent_graph(checkpointer: Any = None):
    """Build and compile the JobApplicationManager LangGraph StateGraph."""
    builder = StateGraph(JobAgentState)

    builder.add_node("parse_intent", parse_intent)
    builder.add_node("reconcile_and_health", reconcile_and_health)
    builder.add_node("discover_jobs", discover_jobs)
    builder.add_node("ingest_and_score", ingest_and_score)
    builder.add_node("prepare_applications", prepare_applications)
    builder.add_node("human_approval_gate", human_approval_gate)
    builder.add_node("handle_approval", handle_approval)
    builder.add_node("submit_approved_applications", submit_approved_applications)
    builder.add_node("report_status", report_status)

    builder.add_edge(START, "parse_intent")
    builder.add_edge("parse_intent", "reconcile_and_health")
    builder.add_conditional_edges(
        "reconcile_and_health",
        route_command,
        {
            "discover_jobs": "discover_jobs",
            "handle_approval": "handle_approval",
            "report_status": "report_status",
        },
    )
    builder.add_edge("discover_jobs", "ingest_and_score")
    builder.add_edge("ingest_and_score", "prepare_applications")
    builder.add_conditional_edges(
        "prepare_applications",
        route_after_prepare,
        {
            "human_approval_gate": "human_approval_gate",
            "submit_approved_applications": "submit_approved_applications",
        },
    )
    builder.add_edge("human_approval_gate", "submit_approved_applications")
    builder.add_edge("handle_approval", "submit_approved_applications")
    builder.add_edge("submit_approved_applications", "report_status")
    builder.add_edge("report_status", END)

    return builder.compile(checkpointer=checkpointer)


# Exported graph for `langgraph dev` / LangGraph Server (uses server-managed persistence)
graph = build_job_agent_graph()
