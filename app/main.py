from fastapi import FastAPI
from pydantic import BaseModel

from app.graphs.ping import ping_graph

app = FastAPI(title="내일의 장 AI 서버")


class PingRequest(BaseModel):
    message: str


class PingResponse(BaseModel):
    reply: str


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/ai/v1/ping")
async def ping(body: PingRequest) -> PingResponse:
    state = await ping_graph.ainvoke({"message": body.message})
    return PingResponse(reply=state["reply"])
