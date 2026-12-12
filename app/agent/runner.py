"""
Continuous background runner for the JobApplicationManager LangGraph agent.
Persists graph state in SQLite (langgraph_checkpoints.db) and executes discovery,
matching, and approval-queue preparation on a continuous interval.
"""
import argparse
import asyncio
import signal
from pathlib import Path
from typing import Optional

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from app.agent.graph import build_job_agent_graph
from app.config import BASE_DIR, settings
from app.core.logging_config import logger
from app.database.migrations import run_migrations

DEFAULT_CHECKPOINT_DB = BASE_DIR / "data" / "database" / "langgraph_checkpoints.db"


async def run_continuous_loop(
    interval_seconds: int = 300,
    thread_id: str = "continuous-job-agent",
    once: bool = False,
    checkpoint_db: Optional[Path] = None,
) -> None:
    """Run the LangGraph job application agent continuously with SQLite checkpointing."""
    settings.ensure_directories()
    run_migrations()

    db_path = checkpoint_db or DEFAULT_CHECKPOINT_DB
    db_path.parent.mkdir(parents=True, exist_ok=True)

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            # Windows ProactorEventLoop does not support add_signal_handler for SIGTERM
            pass

    logger.info(
        "Starting continuous LangGraph Job Agent (thread_id=%s, interval=%ss, db=%s)",
        thread_id,
        interval_seconds,
        db_path,
    )

    async with AsyncSqliteSaver.from_conn_string(str(db_path)) as checkpointer:
        compiled = build_job_agent_graph(checkpointer=checkpointer)
        config = {"configurable": {"thread_id": thread_id}}

        while not stop_event.is_set():
            try:
                result = await compiled.ainvoke(
                    {
                        "command": "cycle",
                        "interactive_approval": False,
                        "errors": [],
                    },
                    config=config,
                )
                summary = result.get("status_summary") or {}
                logger.info("Continuous agent cycle finished: %s", summary)
            except Exception as exc:
                logger.exception("Unhandled error in continuous agent cycle: %s", exc)

            if once:
                break

            try:
                await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
            except asyncio.TimeoutError:
                continue

    logger.info("Continuous LangGraph Job Agent stopped cleanly.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Continuous LangGraph Job Application Agent")
    parser.add_argument(
        "--interval",
        type=int,
        default=getattr(settings, "AGENT_POLL_INTERVAL_SECONDS", 300),
        help="Seconds between continuous agent cycles (default: 300)",
    )
    parser.add_argument(
        "--thread-id",
        type=str,
        default="continuous-job-agent",
        help="LangGraph checkpoint thread ID",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run a single cycle and exit",
    )
    args = parser.parse_args()

    try:
        asyncio.run(
            run_continuous_loop(
                interval_seconds=args.interval,
                thread_id=args.thread_id,
                once=args.once,
            )
        )
    except KeyboardInterrupt:
        logger.info("KeyboardInterrupt received; shutting down continuous agent.")


if __name__ == "__main__":
    main()
