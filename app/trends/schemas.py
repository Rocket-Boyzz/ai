"""트렌드 해석(AI 작업 2) 요청 스키마. 1차 분석 흐름 ADR 초안(2026-11-03) 4절 "요청"을 따른다.

백엔드가 네이버 쇼핑인사이트·검색광고 응답으로 만든다. 원값(ratio, 검색 수)은 고치지 않고 그대로 받는다.
"""

from datetime import date
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictFloat,
    StrictInt,
    field_validator,
    model_validator,
)

# 검색광고는 월 검색 수가 적으면 숫자 대신 이 문자열을 준다. 그대로 받는다.
UNDER_TEN = "< 10"

# 입력 상한. 넘으면 접수할 때 400 INVALID_INPUT이다.
# 한 줄 소개는 1차 분석 접수(ROC-86 app/main.py)와 같은 값·같은 이름이다.
ONE_LINER_MAX_LENGTH = 200
# 요소 term은 1~10자(ADR 초안 2절), 조합은 요소 둘을 붙여 최대 20자다.
TERM_MAX_LENGTH = 20
# 네이버 카테고리 이름("냉동/간편조리식품" 등)은 짧다. 여유를 둔 값이다.
CATEGORY_NAME_MAX_LENGTH = 50
# 쇼핑인사이트 한 요청의 키워드 그룹 최대 5개
MAX_ITEMS_PER_GROUP = 5
# 요소 최대 5개 + 조합 최대 3개(ADR 초안 2절)
MAX_SEARCH_VOLUMES = 8
# elements 그룹 최대 1개 + product 그룹 최대 4개.
# product 그룹은 상위 카테고리 보정으로 최종 조회 분야별로 나뉜다(백엔드 idea_flow.lookup_products).
# 분야는 네이버 4단계(세부 → … → 식품)뿐이라 product 그룹은 많아야 4개다. 요소는 모두 5개 이하라
# elements 그룹이 있으면 product 요소가 4개 이하이므로 전체도 5개를 넘지 않는다.
MAX_GROUPS = 5
MAX_ELEMENTS_GROUPS = 1

# 숫자 자리에 문자열("175")이 오면 바꾸지 않고 400으로 거절한다.
Ratio = Annotated[StrictInt | StrictFloat, Field(ge=0)]
MonthlyCount = Annotated[StrictInt, Field(ge=0)] | Literal["< 10"]
ItemStatus = Literal["ok", "no_data", "failed"]


class CamelModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True)


class Category(CamelModel):
    path: list[str] = Field(min_length=1)


class Period(CamelModel):
    start_date: date = Field(alias="startDate")
    end_date: date = Field(alias="endDate")
    # 추이 계산(앞 4주·뒤 4주)이 주 단위를 전제로 하므로 주 단위만 받는다.
    time_unit: Literal["week"] = Field(alias="timeUnit")


class WeeklyPoint(CamelModel):
    period: date
    ratio: Ratio


class GenderPoint(CamelModel):
    period: date
    group: Literal["f", "m"]
    ratio: Ratio


class AgePoint(CamelModel):
    period: date
    # 네이버 연령 6구간. 60은 60대 이상이다.
    group: Literal["10", "20", "30", "40", "50", "60"]
    ratio: Ratio


class TrendItem(CamelModel):
    term: str = Field(min_length=1, max_length=TERM_MAX_LENGTH)
    queried_term: str = Field(
        alias="queriedTerm", min_length=1, max_length=TERM_MAX_LENGTH
    )
    # 요소 종류(ADR 초안 2절). 맛 표현은 단독 검색이 적어 요소로 뽑지 않으므로 flavor는 없다.
    # unknown은 요소 분해가 실패해 낱말로 대신한 경우다(elementSource: fallback).
    type: Literal["product", "ingredient", "form", "unknown"]
    status: ItemStatus
    error_code: Literal["TIMEOUT", "AUTH", "RATE_LIMITED", "HTTP_ERROR"] | None = Field(
        default=None, alias="errorCode"
    )
    # 값이 없는 주는 목록에서 빠진다. 0으로 채워 보내지 않는다.
    weekly: list[WeeklyPoint] = []
    gender: list[GenderPoint] = []
    age: list[AgePoint] = []

    @model_validator(mode="after")
    def ok_has_weekly(self) -> "TrendItem":
        # ok는 값 있는 주가 1주 이상이라는 뜻이다(ADR 초안 3절).
        if self.status == "ok" and not self.weekly:
            raise ValueError("status가 ok이면 weekly 값이 1개 이상 있어야 합니다.")
        return self


class TrendGroup(CamelModel):
    """같은 쇼핑인사이트 요청으로 조회한 항목 묶음. 지수는 이 그룹 안에서만 비교할 수 있다."""

    scope: Literal["elements", "product"]
    # 실제로 조회한 분야. 지수·해석은 이 분야 기준이다.
    category_name: str = Field(
        alias="categoryName", min_length=1, max_length=CATEGORY_NAME_MAX_LENGTH
    )
    # 세부 카테고리에 값이 없어 상위 카테고리로 올라가 조회했을 때만 오는 원래 세부 카테고리(ADR 초안 3절).
    requested_category_name: str | None = Field(
        default=None,
        alias="requestedCategoryName",
        max_length=CATEGORY_NAME_MAX_LENGTH,
    )
    items: list[TrendItem] = Field(min_length=1, max_length=MAX_ITEMS_PER_GROUP)

    @field_validator("items")
    @classmethod
    def terms_unique(cls, items: list[TrendItem]) -> list[TrendItem]:
        # 같은 요청 안에 같은 term이 둘이면 해석을 어느 항목에 붙일지 정할 수 없다.
        terms = [item.term for item in items]
        if len(terms) != len(set(terms)):
            raise ValueError("같은 그룹 안에 같은 term이 있습니다.")
        return items

    @field_validator("requested_category_name")
    @classmethod
    def requested_category_not_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("requestedCategoryName이 비어 있습니다.")
        return value

    @model_validator(mode="after")
    def same_category_is_not_upper(self) -> "TrendGroup":
        # 조회한 분야와 같으면 올라가지 않은 것이다. 거절하지 않고 없는 것으로 본다(안내 문장을 만들지 않는다).
        if self.requested_category_name == self.category_name:
            self.requested_category_name = None
        return self


class SearchVolume(CamelModel):
    term: str = Field(min_length=1, max_length=TERM_MAX_LENGTH)
    kind: Literal["element", "combination"]
    status: ItemStatus
    # 조회에 실패했거나 값이 없으면 비어 있다.
    monthly_pc: MonthlyCount | None = Field(default=None, alias="monthlyPc")
    monthly_mobile: MonthlyCount | None = Field(default=None, alias="monthlyMobile")


class TrendRequest(CamelModel):
    one_liner: str = Field(alias="oneLiner", max_length=ONE_LINER_MAX_LENGTH)
    category: Category
    period: Period
    groups: list[TrendGroup] = Field(min_length=1, max_length=MAX_GROUPS)
    search_volume: list[SearchVolume] = Field(
        default=[], alias="searchVolume", max_length=MAX_SEARCH_VOLUMES
    )

    @field_validator("groups")
    @classmethod
    def groups_unique(cls, groups: list[TrendGroup]) -> list[TrendGroup]:
        # 해석은 (groupScope, categoryName, term)으로 항목에 붙이므로 (scope, categoryName)이 같은 그룹이 둘이면
        # 구분할 수 없다. elements 그룹(식품 분야 한 요청)은 하나뿐이다.
        keys = [(group.scope, group.category_name) for group in groups]
        if len(keys) != len(set(keys)):
            raise ValueError("scope와 categoryName이 같은 그룹이 둘 이상 있습니다.")
        if sum(group.scope == "elements" for group in groups) > MAX_ELEMENTS_GROUPS:
            raise ValueError("elements 그룹은 하나만 받습니다.")
        return groups

    @field_validator("one_liner")
    @classmethod
    def one_liner_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("한 줄 소개가 비어 있습니다.")
        return value
