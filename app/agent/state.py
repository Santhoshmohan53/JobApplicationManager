"""
LangGraph state definition for the continuous JobApplicationManager agent.
Designed for both autonomous background cycles and external orchestrator control.
"""
from typing import Annotated, Any, Dict, List, Optional, TypedDict
from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages


class JobAgentState(TypedDict, total=False):
    """Shared state across all nodes of the job application LangGraph."""

    # Conversational / command channel (used by LangGraph Studio & Agent Chat UI)
    messages: Annotated[List[AnyMessage], add_messages]

    # Orchestrator / control fields
    command: str  # "cycle" | "status" | "approve" | "idle"
    candidate_id: Optional[int]
    sources: List[str]
    search_criteria: Dict[str, Any]
    min_score_for_prepare: float
    interactive_approval: bool
    approve_application_id: Optional[int]

    # Cycle working data
    health: Dict[str, Any]
    discovered_jobs: List[Dict[str, Any]]
    ingested_results: List[Dict[str, Any]]
    queued_applications: List[Dict[str, Any]]
    approval_decision: Optional[Dict[str, Any]]

    # Persistent telemetry across continuous runs
    cycle_count: int
    last_run_at: Optional[str]
    status_summary: Dict[str, Any]
    errors: List[str]
