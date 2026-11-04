import asyncio

from fastapi import BackgroundTasks

from app.jobs import JobFailed, jobs, start_job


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


def test_job_failed_sets_fixed_error_code(caplog) -> None:
    # ROC-86: 정해진 오류 코드(예: CATEGORY_UNMAPPED)로 끝난 작업은 그 코드를 작업 조회 응답에 담는다.
    class Graph:
        async def ainvoke(self, graph_input: dict, config: dict) -> dict:
            raise JobFailed("CATEGORY_UNMAPPED", "맞는 카테고리가 없습니다.", {})

    tasks = BackgroundTasks()
    job_id = start_job(tasks, "idea_analysis", Graph(), {})["jobId"]
    asyncio.run(tasks())

    assert jobs[job_id]["status"] == "FAILED"
    assert jobs[job_id]["error"] == {
        "code": "CATEGORY_UNMAPPED",
        "message": "맞는 카테고리가 없습니다.",
        "details": {},
    }
    assert "result" not in jobs[job_id]
    assert "code=CATEGORY_UNMAPPED" in caplog.text
