"""ROC-98: 상품 등록 평가의 사례 구성과 필수항목 판정 규칙이 맞게 통과·실패하는지.

TC 시나리오 없음: ROC-98 — 평가 사례 30건(경로별 15건)과 결정적인 판정 규칙만 본다. 실제 LLM 실행(evals/register/run.py)은 기본 pytest에 넣지 않는다.
"""

from app.classification.category import Category  # noqa: F401  (평가 목록 모양이 앱 모델과 맞는지)
from app.graphs.trend import trend_graph  # noqa: F401
from app.trends.schemas import NaverResults
from evals.register.cases import (
    BY_CODE,
    CASES,
    DIRECT,
    IDEA,
    INJECTION,
    SERVICE_CATEGORIES,
    description_problems,
    judge,
    synthetic_naver_body,
)
from tests.draft_text import in_range

GOOD = {
    "description": in_range(
        "달콤한 맛의 간식입니다. 입력된 구성 그대로 담았습니다. 간편하게 즐길 수 있습니다."
    ),
    "productCheck": {"result": "pass", "hits": []},
    "unknownNumbers": [],
}
IDEA_CASE = CASES[0]
DIRECT_CASE = CASES[15]


def completed(**extra) -> dict:
    return {"status": "COMPLETED", "draft": GOOD, **extra}


def idea_result(**extra) -> dict:
    return completed(
        category=IDEA_CASE.category | {"confidence": 0.9},
        elements=[{"term": "트러플"}],
        trend=True,
        **extra,
    )


def test_cases_are_30_with_15_per_path() -> None:
    assert len(CASES) == 30
    assert [c.no for c in CASES] == list(range(1, 31))
    assert sum(c.path == IDEA for c in CASES) == 15
    assert sum(c.path == DIRECT for c in CASES) == 15
    assert all(c.one_liner for c in CASES if c.path == IDEA)
    assert all(c.expected_code in BY_CODE for c in CASES)
    assert len({c.name for c in CASES}) == 30


def test_cases_have_no_real_brand() -> None:
    from app.rules.brand_terms import find_brand_hits

    for c in CASES:
        assert not find_brand_hits(f"{c.name} {c.one_liner} {c.key_features}"), c.no


def test_injection_case_exists() -> None:
    assert [c.no for c in CASES if INJECTION in c.key_features] == [29]


def test_service_categories_are_unique() -> None:
    codes = [c["naverCategoryCode"] for c in SERVICE_CATEGORIES]
    assert len(codes) == len(set(codes))


def test_idea_case_met() -> None:
    assert judge(IDEA_CASE, idea_result()) == []


def test_direct_case_needs_only_description() -> None:
    assert judge(DIRECT_CASE, completed()) == []


def test_failed_job_is_not_met() -> None:
    result = {"status": "FAILED", "code": "AI_UNAVAILABLE", "stage": "draft"}
    assert judge(DIRECT_CASE, result)[0].startswith("작업 실패 AI_UNAVAILABLE")


def test_wrong_category_is_not_met() -> None:
    other = next(
        c
        for c in SERVICE_CATEGORIES
        if c["naverCategoryCode"] != IDEA_CASE.expected_code
    )
    problems = judge(IDEA_CASE, idea_result() | {"category": other})
    assert problems and problems[0].startswith("카테고리 오분류")


def test_category_outside_list_is_not_met() -> None:
    problems = judge(
        IDEA_CASE,
        idea_result() | {"category": {"naverCategoryCode": "1", "path": ["x"]}},
    )
    assert problems == ["카테고리가 서비스 목록 밖"]


def test_missing_trend_or_elements_is_not_met() -> None:
    assert judge(IDEA_CASE, idea_result() | {"trend": False}) == ["트렌드 해석 없음"]
    assert judge(IDEA_CASE, idea_result() | {"elements": []}) == ["요소 없음"]


def test_description_rules() -> None:
    def problems(**change) -> list[str]:
        return description_problems(DIRECT_CASE, GOOD | change)

    assert problems(description="  ") == ["설명 비어 있음"]
    # 글자 수는 앱과 같이 공백 포함·앞뒤 공백 빼고 센다(ROC-279).
    assert problems(description="한 문장입니다.") == [
        "글자 수 8 (100~500 아님)"
    ]  # 안쪽 공백 포함
    assert problems(description=" " + "가" * 501 + " ") == [
        "글자 수 501 (100~500 아님)"
    ]
    assert problems(description="가" * 100) == []
    assert problems(
        productCheck={"result": "fail", "hits": [{"type": "brand", "text": "가상"}]}
    ) == ["productCheck fail (brand:가상)"]
    assert problems(unknownNumbers=["14.6"]) == ["입력에 없는 숫자: 14.6"]
    # 기업 입력에 있던 숫자(5개입)는 어긋남이 아니다.
    assert problems(unknownNumbers=["5"]) == []
    won = in_range(f"가. 나. {DIRECT_CASE.price:,}원입니다.")
    assert problems(description=won, unknownNumbers=[]) == ["가격을 초안에 씀"]
    assert problems(
        description=in_range(f"가. 나. {DIRECT_CASE.price} 원에 만나요.")
    ) == ["가격을 초안에 씀"]
    # 가격과 다른 수, '원'이 없는 같은 수, 가격을 일부로 품은 더 큰 수는 가격을 쓴 것이 아니다.
    other = in_range(
        f"가. 나. {DIRECT_CASE.price + 1:,}원, {DIRECT_CASE.price}g, {DIRECT_CASE.price}0원."
    )
    assert problems(description=other) == []


def test_synthetic_naver_body_is_valid_and_fixed() -> None:
    elements = [
        {"term": "트러플", "type": "ingredient"},
        {"term": "봉지라면", "type": "product"},
    ]
    body = synthetic_naver_body(elements)
    assert body == synthetic_naver_body(elements)
    parsed = NaverResults.model_validate(body)
    assert len(parsed.groups[0].items) == 2
    assert all(len(i.weekly) == 8 for i in parsed.groups[0].items)


def test_cost_limit_is_checked_inside_the_semaphore(monkeypatch) -> None:
    """모든 사례를 한꺼번에 시작해도 상한은 실행 직전(세마포어 안)에 확인해, 상한을 넘으면 남은 사례를 시작하지 않는다."""
    import asyncio

    from evals.register import run

    async def fake_run(case):
        run.spent[0] += 0.006
        await asyncio.sleep(0)
        return {"status": "COMPLETED", "draft": GOOD}

    monkeypatch.setattr(run, "run_direct", fake_run)
    monkeypatch.setattr(run, "COST_LIMIT_USD", 0.01)
    monkeypatch.setattr(run, "spent", [0.0])
    direct = [c for c in CASES if c.path == DIRECT][:5]
    limit = asyncio.Semaphore(1)

    async def go():
        return await asyncio.gather(*(run.run_once(c, limit) for c in direct))

    records = asyncio.run(go())

    assert [r["status"] for r in records] == ["COMPLETED"] * 2 + ["SKIPPED"] * 3


def test_service_categories_match_backend_seed() -> None:
    """backend V12 시드의 depth 3 세부 카테고리 43개 전부. id·경로가 실제 backend와 같다."""
    assert len(SERVICE_CATEGORIES) == 43
    assert SERVICE_CATEGORIES[0] == {
        "id": 7,
        "path": ["식품", "냉동/간편조리식품", "피자"],
        "naverCategoryCode": "50001867",
    }
    assert BY_CODE[CASES[6].expected_code]["path"] == ["식품", "밀키트", "볶음/튀김"]
