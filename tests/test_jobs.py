import asyncio

from fastapi import BackgroundTasks

from app.jobs import jobs, start_job


def test_job_is_running_while_graph_runs() -> None:
    seen = []

    class Graph:
        async def ainvoke(self, graph_input: dict, config: dict) -> dict:
            seen.append((jobs[job_id]["status"], str(config["run_id"])))
            return {}

    tasks = BackgroundTasks()
    job_id = start_job(tasks, "ping", Graph(), {})["jobId"]
    asyncio.run(tasks())

    # 실행 중에는 RUNNING이고, 그래프 실행 ID(run_id)가 traceId와 같다.
    assert seen == [("RUNNING", jobs[job_id]["traceId"])]
    assert jobs[job_id]["status"] == "COMPLETED"
