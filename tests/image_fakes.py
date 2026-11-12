"""대표 이미지 생성(ROC-302) 테스트용 가짜 이미지 모델과 가짜 검사 LLM. 실제 OpenAI는 부르지 않는다.

`install(monkeypatch)`가 이미지 클라이언트(`app.agents.image_draft.image_client`)·시간 상한 호출(`with_timeout`)·
`litellm.acompletion`(검사 LLM)을 가짜로 바꾸고, 호출 기록과 응답을 바꿀 수 있는 world를 돌려준다.
- image_calls: images.edit에 넘긴 인자 목록 / llm_calls: 검사 LLM(acompletion) 호출 인자 목록
- image_error: 주면 images.edit가 그 예외를 올린다 / delay_seconds: 이미지 모델이 돌려주기까지 걸리는 시간(가상 시계)
- check_reply: 검사 LLM 응답(dict 또는 JSON 문자열) / check_error: 주면 검사 호출이 그 예외를 올린다
- llm_costs: 검사 호출에 매긴 비용(litellm.completion_cost 가짜)
시간 상한은 가상 시계로 본다. delay_seconds가 with_timeout에 넘어온 상한보다 크면 TimeoutError다(실제로 기다리지 않는다).
virtual_clock=False면 with_timeout을 바꾸지 않아 실제 시간으로 상한이 걸린다.
"""

import base64
import io
import json
from types import SimpleNamespace
from typing import Self

import litellm
from PIL import Image

from app.agents import image_draft

CHECK_COST_USD = 0.002
CLEAN_CHECK = {
    "text_found": "트러플 짜장라면",
    "title_exact": True,
    "extra_text": False,
    "brand_trace": False,
    "dish_ok": True,
    "props_found": False,
    "problems": [],
}


def png_b64(size: tuple[int, int] = (1024, 1024)) -> str:
    out = io.BytesIO()
    Image.new("RGB", size, (180, 120, 60)).save(out, format="PNG")
    return base64.b64encode(out.getvalue()).decode("ascii")


class FakeImageClient:
    def __init__(self, world: SimpleNamespace) -> None:
        self.world = world
        self.images = self

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info) -> None:
        return None

    async def edit(self, **kwargs) -> SimpleNamespace:
        self.world.image_calls.append(kwargs)
        if self.world.image_error is not None:
            raise self.world.image_error
        return SimpleNamespace(data=[SimpleNamespace(b64_json=self.world.image_b64)])


def install(monkeypatch, virtual_clock: bool = True) -> SimpleNamespace:
    world = SimpleNamespace(
        image_calls=[],
        llm_calls=[],
        llm_costs=[],
        image_error=None,
        image_b64=png_b64(),
        delay_seconds=0,
        timeout_seconds=None,
        check_reply=dict(CLEAN_CHECK),
        check_error=None,
    )

    async def fake_with_timeout(call, seconds):
        world.timeout_seconds = seconds
        if world.delay_seconds > seconds:
            call.close()
            raise TimeoutError
        return await call

    async def fake_acompletion(**kwargs) -> SimpleNamespace:
        world.llm_calls.append(kwargs)
        if world.check_error is not None:
            raise world.check_error
        reply = world.check_reply
        content = reply if isinstance(reply, str) else json.dumps(reply)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
            usage=SimpleNamespace(
                prompt_tokens=900, completion_tokens=40, total_tokens=940
            ),
        )

    def fake_completion_cost(**kwargs) -> float:
        world.llm_costs.append(CHECK_COST_USD)
        return CHECK_COST_USD

    monkeypatch.setattr(image_draft, "image_client", lambda: FakeImageClient(world))
    if virtual_clock:
        monkeypatch.setattr(image_draft, "with_timeout", fake_with_timeout)
    monkeypatch.setattr(litellm, "acompletion", fake_acompletion)
    monkeypatch.setattr(litellm, "completion_cost", fake_completion_cost)
    return world
