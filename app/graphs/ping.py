"""그래프 실행 구조 확인용 테스트 그래프. 실제 그래프(1차 분석·소개문 초안·인사이트)가 생기면 지운다."""

from typing import TypedDict

from langgraph.graph import END, START, StateGraph


class PingState(TypedDict):
    message: str
    reply: str


# 작업 결과(result)에는 출력 항목만 담는다.
class PingOutput(TypedDict):
    reply: str


def respond(state: PingState) -> dict[str, str]:
    return {"reply": f"pong: {state['message']}"}


builder = StateGraph(PingState, output_schema=PingOutput)
builder.add_node("respond", respond)
builder.add_edge(START, "respond")
builder.add_edge("respond", END)
ping_graph = builder.compile()
