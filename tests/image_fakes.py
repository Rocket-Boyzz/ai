"""대표 이미지 생성(ROC-302) 테스트용 가짜 이미지 모델. 실제 OpenAI는 부르지 않는다.

`install(monkeypatch)`가 이미지 클라이언트(`app.agents.image_draft.image_client`)·시간 상한 호출(`with_timeout`)을 가짜로 바꾸고,
호출 기록과 응답을 바꿀 수 있는 world를 돌려준다. 자동 검사는 없으므로 이미지 작업은 LLM을 부르지 않는다
(`litellm.acompletion`이 불리면 world.llm_calls에 남기고 실패시켜, 부른 테스트가 드러나게 한다).
- image_calls: images.edit에 넘긴 인자 목록 / llm_calls: LLM(acompletion) 호출 인자 목록(항상 비어 있어야 한다)
- image_error: 주면 images.edit가 그 예외를 올린다 / delay_seconds: 이미지 모델이 돌려주기까지 걸리는 시간(가상 시계)
시간 상한은 가상 시계로 본다. delay_seconds가 with_timeout에 넘어온 상한보다 크면 TimeoutError다(실제로 기다리지 않는다).
virtual_clock=False면 with_timeout을 바꾸지 않아 실제 시간으로 상한이 걸린다.
"""

import base64
import io
from types import SimpleNamespace
from typing import Self

import litellm
from PIL import Image

from app.agents import image_draft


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
        image_error=None,
        image_b64=png_b64(),
        delay_seconds=0,
        timeout_seconds=None,
    )

    async def fake_with_timeout(call, seconds):
        world.timeout_seconds = seconds
        if world.delay_seconds > seconds:
            call.close()
            raise TimeoutError
        return await call

    async def fake_acompletion(**kwargs) -> None:
        world.llm_calls.append(kwargs)
        raise AssertionError("대표 이미지 생성은 LLM을 부르지 않는다")

    monkeypatch.setattr(image_draft, "image_client", lambda: FakeImageClient(world))
    if virtual_clock:
        monkeypatch.setattr(image_draft, "with_timeout", fake_with_timeout)
    monkeypatch.setattr(litellm, "acompletion", fake_acompletion)
    return world
