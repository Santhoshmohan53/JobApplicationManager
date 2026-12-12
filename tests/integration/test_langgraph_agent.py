"""
Integration tests for the LangGraph continuous JobApplicationManager agent.
"""
import pytest
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from app.agent.graph import build_job_agent_graph
from app.agent.runner import run_continuous_loop
from app.database.migrations import run_migrations


@pytest.mark.asyncio
async def test_langgraph_status_command():
    run_migrations()
    compiled = build_job_agent_graph()
    result = await compiled.ainvoke({
        "messages": [HumanMessage(content="status")],
        "errors": [],
    })
    assert result["command"] == "status"
    assert result["cycle_count"] == 1
    assert "db_totals" in result["status_summary"]
    assert len(result["messages"]) >= 2


@pytest.mark.asyncio
async def test_langgraph_continuous_checkpoint_cycle(tmp_path):
    run_migrations()
    ckpt_db = tmp_path / "test_checkpoints.db"

    async with AsyncSqliteSaver.from_conn_string(str(ckpt_db)) as checkpointer:
        compiled = build_job_agent_graph(checkpointer=checkpointer)
        config = {"configurable": {"thread_id": "test-continuous-thread"}}

        res1 = await compiled.ainvoke(
            {
                "command": "cycle",
                "discovered_jobs": [],
                "interactive_approval": False,
                "errors": [],
            },
            config=config,
        )
        assert res1["cycle_count"] == 1

        res2 = await compiled.ainvoke(
            {
                "command": "status",
                "errors": [],
            },
            config=config,
        )
        assert res2["cycle_count"] == 2


@pytest.mark.asyncio
async def test_runner_once(tmp_path, monkeypatch):
    import app.agent.graph as graph_mod

    async def _mock_discover(state):
        return {"discovered_jobs": []}

    monkeypatch.setattr(graph_mod, "discover_jobs", _mock_discover)
    ckpt_db = tmp_path / "runner_once.db"
    await run_continuous_loop(
        interval_seconds=1,
        thread_id="runner-once-test",
        once=True,
        checkpoint_db=ckpt_db,
    )
    assert ckpt_db.exists()
