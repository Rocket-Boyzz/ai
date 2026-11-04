"""트렌드 해석(AI 작업 2) 입력 스키마. 1차 분석 흐름 ADR 초안(2026-11-03) 4절 "요청"을 따른다.

- `NaverResults`: 백엔드가 네이버 쇼핑인사이트·검색광고 응답으로 만들어 멈춰 있는 1차 분석 작업에 보내는 본문
  (`POST /ai/v1/idea-analyses/{jobId}/naver-results`). 원값(ratio, 검색 수)은 고치지 않고 그대로 받는다.
  형식만 검사하고 1차 결과(요소·합성어 후보)와 맞는지는 보지 않는다(백엔드 결과를 믿는다, 2026-11-04 결정).
- `TrendRequest`: 위 본문에 그래프 상태의 한 줄 소개·카테고리를 붙인 트렌드 해석 입력.
- `elements` 그룹은 정확히 1개(식품 분야 한 요청). 재료·형태·상품 종류가 모두 이 그룹 안에 있다.
- `compound` 그룹은 상품 종류마다 0~1개(세부 카테고리에서 확인한 "재료·형태 + 상품 종류" 합성어). 성별·연령은 받지 않는다.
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
# 요소 term은 1~10자(ADR 초안 2절), 조합은 요소 둘을 붙여 최대 20자다. 합성어 후보도 12자 이하다.
TERM_MAX_LENGTH = 20
# 네이버 카테고리 이름("냉동/간편조리식품" 등)은 짧다. 여유를 둔 값이다.
CATEGORY_NAME_MAX_LENGTH = 50
# elements 항목은 한 요청의 키워드 그룹 최대 5개, compound 항목은 그룹(상품 종류)당 최대 4개(ADR 초안 4절)
MAX_ELEMENT_ITEMS = 5
MAX_COMPOUND_ITEMS = 4
# 요소 5 + 조합 3 + 합성어 후보 12(ADR 초안 4절)
MAX_SEARCH_VOLUMES = 20
# elements 그룹 1개 + compound 그룹은 상품 종류마다 하나인데, 재료·형태가 하나는 있어야 하므로 상품 종류는 최대 4개다.
MAX_GROUPS = 5
# 합성어 확인 시도 형태(tried)는 후보 최대 3개다. 여유를 둔다.
MAX_TRIED = 5

# 숫자 자리에 문자열("175")이 오면 바꾸지 않고 400으로 거절한다.
Ratio = Annotated[StrictInt | StrictFloat, Field(ge=0)]
MonthlyCount = Annotated[StrictInt, Field(ge=0)] | Literal["< 10"]
ItemStatus = Literal["ok", "no_data", "failed"]
ErrorCode = Literal["TIMEOUT", "AUTH", "RATE_LIMITED", "HTTP_ERROR"]
# 요소 종류(ADR 초안 2절). 맛 표현은 단독 검색이 적어 요소로 뽑지 않으므로 flavor는 없다.
# unknown은 요소 분해가 실패해 낱말로 대신한 경우다(elementSource: fallback).
ElementType = Literal["product", "ingredient", "form", "unknown"]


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


class BaseItem(CamelModel):
    term: str = Field(min_length=1, max_length=TERM_MAX_LENGTH)
    queried_term: str = Field(
        alias="queriedTerm", min_length=1, max_length=TERM_MAX_LENGTH
    )
    type: ElementType
    status: ItemStatus
    error_code: ErrorCode | None = Field(default=None, alias="errorCode")
    # 값이 없는 주는 목록에서 빠진다. 0으로 채워 보내지 않는다.
    weekly: list[WeeklyPoint] = []

    @model_validator(mode="after")
    def ok_has_weekly(self) -> "BaseItem":
        # ok는 값 있는 주가 1주 이상이라는 뜻이다(ADR 초안 3절).
        if self.status == "ok" and not self.weekly:
            raise ValueError("status가 ok이면 weekly 값이 1개 이상 있어야 합니다.")
        return self


class ElementItem(BaseItem):
    gender: list[GenderPoint] = []
    age: list[AgePoint] = []


class CompoundItem(BaseItem):
    """합성어 항목. term은 elements 그룹의 재료·형태 요소 이름이고, queriedTerm이 확정한 합성어다."""

    # 확인해 본 합성어 형태(최대 후보 수). 해석 문장에 "이 상품과 붙은 검색" 근거로 쓴다.
    tried: list[str] = Field(default=[], max_length=MAX_TRIED)
    # 합성어는 성별·연령을 조회하지 않는다. 오면 접수하지 않는다(ADR 초안 4절).
    gender: list[GenderPoint] = []
    age: list[AgePoint] = []

    @model_validator(mode="after")
    def no_gender_age(self) -> "CompoundItem":
        if self.gender or self.age:
            raise ValueError("compound 항목은 성별·연령을 받지 않습니다.")
        return self


class GroupBase(CamelModel):
    """같은 쇼핑인사이트 요청으로 조회한 항목 묶음. 지수는 이 그룹 안에서만 비교할 수 있다."""

    # 실제로 조회한 분야. 지수·해석은 이 분야 기준이다. elements는 식품, compound는 기업이 고른 세부 카테고리다.
    category_name: str = Field(
        alias="categoryName", min_length=1, max_length=CATEGORY_NAME_MAX_LENGTH
    )

    @model_validator(mode="after")
    def terms_unique(self) -> "GroupBase":
        # 같은 요청 안에 같은 term이 둘이면 해석을 어느 항목에 붙일지 정할 수 없다.
        terms = [item.term for item in self.items]  # type: ignore[attr-defined]
        if len(terms) != len(set(terms)):
            raise ValueError("같은 그룹 안에 같은 term이 있습니다.")
        return self


class ElementsGroup(GroupBase):
    scope: Literal["elements"]
    product_term: None = Field(default=None, alias="productTerm")
    items: list[ElementItem] = Field(min_length=1, max_length=MAX_ELEMENT_ITEMS)


class CompoundGroup(GroupBase):
    scope: Literal["compound"]
    # 합성어를 만든 상품 종류의 term(상품 종류 요소가 없으면 세부 카테고리 이름)
    product_term: str = Field(
        alias="productTerm", min_length=1, max_length=TERM_MAX_LENGTH
    )
    items: list[CompoundItem] = Field(min_length=1, max_length=MAX_COMPOUND_ITEMS)


TrendGroup = Annotated[ElementsGroup | CompoundGroup, Field(discriminator="scope")]


class SearchVolume(CamelModel):
    term: str = Field(min_length=1, max_length=TERM_MAX_LENGTH)
    kind: Literal["element", "combination", "compound"]
    status: ItemStatus
    # 조회에 실패했거나 값이 없으면 비어 있다.
    monthly_pc: MonthlyCount | None = Field(default=None, alias="monthlyPc")
    monthly_mobile: MonthlyCount | None = Field(default=None, alias="monthlyMobile")


class NaverResults(CamelModel):
    """백엔드가 보내는 네이버 조회 결과. 한 요청 안의 형식(그룹 수·이름 겹침·합성어 term)만 검사한다."""

    period: Period
    groups: list[TrendGroup] = Field(min_length=1, max_length=MAX_GROUPS)
    search_volume: list[SearchVolume] = Field(
        default=[], alias="searchVolume", max_length=MAX_SEARCH_VOLUMES
    )

    @model_validator(mode="after")
    def check_groups(self) -> "NaverResults":
        elements = [g for g in self.groups if isinstance(g, ElementsGroup)]
        if len(elements) != 1:
            raise ValueError("elements 그룹은 정확히 1개여야 합니다.")
        # 해석은 (scope, categoryName, productTerm)으로 그룹을 구분하므로 같은 키가 둘이면 구분할 수 없다.
        keys = [(g.scope, g.category_name, g.product_term) for g in self.groups]
        if len(keys) != len(set(keys)):
            raise ValueError("같은 elements·compound 그룹이 둘 이상 있습니다.")
        # compound 항목은 elements 그룹의 재료·형태 요소여야 한다.
        names = {
            item.term
            for item in elements[0].items
            if item.type in ("ingredient", "form")
        }
        for group in self.groups:
            if isinstance(group, CompoundGroup):
                for item in group.items:
                    if item.term not in names:
                        raise ValueError(
                            "compound 항목의 term은 elements 그룹의 재료·형태 요소여야 합니다."
                        )
        volume_keys = [(v.kind, v.term) for v in self.search_volume]
        if len(volume_keys) != len(set(volume_keys)):
            raise ValueError("같은 kind·term의 searchVolume이 둘 이상 있습니다.")
        return self


class TrendRequest(NaverResults):
    """트렌드 해석 입력. 한 줄 소개·카테고리는 1차 분석 그래프 상태에서 붙인다(백엔드가 다시 보내지 않는다)."""

    one_liner: str = Field(alias="oneLiner", max_length=ONE_LINER_MAX_LENGTH)
    category: Category

    @field_validator("one_liner")
    @classmethod
    def one_liner_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("한 줄 소개가 비어 있습니다.")
        return value
