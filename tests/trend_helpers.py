"""트렌드 해석 테스트 공용 도구. 사례 요청(tests/fixtures/trend)을 읽고 값을 조금씩 바꿔 쓴다."""

import copy
import json
from datetime import date, timedelta
from pathlib import Path

from app.trends.factlist import analyse
from app.trends.facts import build_cards
from app.trends.schemas import TrendRequest

FIXTURES = Path(__file__).parent / "fixtures" / "trend"
START = date(2026, 9, 7)

FULL = [50.0] * 8
UP = [10.0, 10.0, 10.0, 10.0, 20.0, 20.0, 20.0, 20.0]
DOWN = [20.0, 20.0, 20.0, 20.0, 10.0, 10.0, 10.0, 10.0]


def fixture(name: str) -> dict:
    return copy.deepcopy(
        json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    )


def weekly(values: list[float | None]) -> list[dict]:
    """주별 값 목록. None인 주는 값이 없어 목록에서 빠진다."""
    return [
        {"period": (START + timedelta(weeks=i)).isoformat(), "ratio": v}
        for i, v in enumerate(values)
        if v is not None
    ]


def element(term: str, values, type="ingredient", **extra) -> dict:
    return {
        "term": term,
        "queriedTerm": term,
        "type": type,
        "status": "ok" if any(v is not None for v in values) else "no_data",
        "weekly": weekly(values),
        **extra,
    }


def compound(term: str, queried: str, values) -> dict:
    return {
        "term": term,
        "queriedTerm": queried,
        "type": "ingredient",
        "status": "ok" if any(v is not None for v in values) else "no_data",
        "tried": [queried],
        "weekly": weekly(values),
    }


def request_body(elements: list[dict], compounds=None, volumes=None, product="상품"):
    groups = [{"scope": "elements", "categoryName": "식품", "items": elements}]
    if compounds:
        groups.append(
            {
                "scope": "compound",
                "categoryName": "세부",
                "productTerm": product,
                "items": compounds,
            }
        )
    return {
        "oneLiner": "시험 소개",
        "category": {"path": ["식품", "중분류", "세부"]},
        "period": {
            "startDate": "2026-09-07",
            "endDate": "2026-11-01",
            "timeUnit": "week",
        },
        "groups": groups,
        "searchVolume": volumes or [],
    }


def volume(term: str, kind: str, pc, mobile) -> dict:
    return {
        "term": term,
        "kind": kind,
        "status": "ok",
        "monthlyPc": pc,
        "monthlyMobile": mobile,
    }


def analysed(body: dict):
    request = TrendRequest.model_validate(body)
    cards = build_cards(request)
    return request, cards, analyse(request, cards)


# 트렌드 해석은 1차 분석 그래프를 이어 가서 돈다. 사례 요청의 한 줄 소개·카테고리로 1차 분석을 접수할 때 쓰는 값.
PHASE_ONE_CODE = "50000000"


def phase_one_body(body: dict) -> dict:
    """사례 요청에서 1차 분석 접수 본문을 만든다. 카테고리는 사례의 분류 경로 하나다."""
    category = {
        "id": 1,
        "path": body["category"]["path"],
        "naverCategoryCode": PHASE_ONE_CODE,
    }
    return {"oneLiner": body["oneLiner"], "categories": [category]}


def naver_part(body: dict) -> dict:
    """사례 요청에서 백엔드가 보내는 네이버 조회 결과(naver-results 본문)만 남긴다."""
    return {k: v for k, v in body.items() if k not in ("oneLiner", "category")}


class PhaseOneDecisions:
    """분류 결정 API 대신 늘 PHASE_ONE_CODE를 고른다."""

    def create(self, **request) -> dict:
        answer = {
            "type": "choice",
            "name": "category",
            "choice": PHASE_ONE_CODE,
            "confidence": 0.93,
            "probabilities": [{"value": PHASE_ONE_CODE, "probability": 0.93}],
        }
        return {"answers": [answer]}
