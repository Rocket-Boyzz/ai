"""고정 집계 예시. 실제 집계 API(ROC-94)를 연결하기 전까지 get_aggregated_metrics가 돌려준다.

모양은 백엔드 대시보드 응답(GET /company/products/{productId}/metrics, 백엔드 API 명세서 §10 초안)을 따른다.
핵심 지표는 tests/features/ai-insight.feature Background(고유 조회자 100, 고유 가상 구매자 15, 전환율 15%)와 맞춘다.
연령대는 구간 정의가 문서마다 달라(ADR-027 제안 vs 6구간) 50대 이상 그룹은 넣지 않는다.
ROC-91 평가 사례(tests/fixtures/insight)는 비교 값(comparison)·서버 판정(judgments)이 없고 연령대·기간 기준도 달라
이 예시를 따로 둔다. 두 데이터를 맞추는 일은 ROC-91 담당·QA와 합의한 뒤 ROC-94에서 한다.
"""

SAMPLE_METRICS: dict = {
    "productId": "3f2b8c1e-7d4a-4c9e-9b1a-2e6f5d8c0a17",
    "range": {
        "from": "2026-10-20",
        "to": "2026-11-02",
        "unit": "week",
        "timezone": "Asia/Seoul",
    },
    "collection": {
        "listedAt": "2026-10-20T05:00:00Z",
        "basis": "로그인한 소비자의 상세 조회·가상 구매",
    },
    "core": {"views": 130, "purchases": 17, "uniqueViewers": 100, "uniqueBuyers": 15},
    "conversionRate": 0.15,
    # 주는 월요일 시작이라 2026-10-20(화)이 속한 주는 2026-10-19부터다.
    "trend": [
        {
            "period": "2026-10-19",
            "views": 40,
            "purchases": 5,
            "uniqueViewers": 32,
            "uniqueBuyers": 4,
            "conversionRate": 0.125,
        },
        {
            "period": "2026-10-26",
            "views": 62,
            "purchases": 8,
            "uniqueViewers": 48,
            "uniqueBuyers": 7,
            "conversionRate": 0.146,
        },
        {
            "period": "2026-11-02",
            "views": 28,
            "purchases": 4,
            "uniqueViewers": 25,
            "uniqueBuyers": 4,
            "conversionRate": 0.16,
        },
    ],
    # 30명 이상 고객군(20대·30대·여·남)과 30명 미만 고객군(40대, 연령대·성별 전부)을 함께 둔다.
    # 20대·여는 전환율이 가장 높지만 소표본이라 핵심 타깃 근거로 쓰면 안 되는 경우다.
    "segments": {
        "ageGroup": [
            {
                "group": "20대",
                "uniqueViewers": 40,
                "uniqueBuyers": 8,
                "rate": 0.2,
                "smallSample": False,
            },
            {
                "group": "30대",
                "uniqueViewers": 35,
                "uniqueBuyers": 5,
                "rate": 0.143,
                "smallSample": False,
            },
            {
                "group": "40대",
                "uniqueViewers": 25,
                "uniqueBuyers": 2,
                "rate": 0.08,
                "smallSample": True,
            },
        ],
        "gender": [
            {
                "group": "여",
                "uniqueViewers": 58,
                "uniqueBuyers": 10,
                "rate": 0.172,
                "smallSample": False,
            },
            {
                "group": "남",
                "uniqueViewers": 42,
                "uniqueBuyers": 5,
                "rate": 0.119,
                "smallSample": False,
            },
        ],
        "ageGroupGender": [
            {
                "group": "20대·여",
                "uniqueViewers": 24,
                "uniqueBuyers": 6,
                "rate": 0.25,
                "smallSample": True,
            },
            {
                "group": "20대·남",
                "uniqueViewers": 16,
                "uniqueBuyers": 2,
                "rate": 0.125,
                "smallSample": True,
            },
            {
                "group": "30대·여",
                "uniqueViewers": 20,
                "uniqueBuyers": 3,
                "rate": 0.15,
                "smallSample": True,
            },
            {
                "group": "30대·남",
                "uniqueViewers": 15,
                "uniqueBuyers": 2,
                "rate": 0.133,
                "smallSample": True,
            },
            {
                "group": "40대·여",
                "uniqueViewers": 14,
                "uniqueBuyers": 1,
                "rate": 0.071,
                "smallSample": True,
            },
            {
                "group": "40대·남",
                "uniqueViewers": 11,
                "uniqueBuyers": 1,
                "rate": 0.091,
                "smallSample": True,
            },
        ],
    },
    # 서버가 고른 핵심 타깃 후보(백엔드 proposed.keyTargetGroups, 그룹 라벨). 아래 판정이 '후보 없음'이라 비어 있다.
    "keyTargetGroups": [],
    "comparison": {
        "categoryId": 101,
        "upcomingAvgConversion": {"rate": 0.31, "uniqueViewers": 120},
        "existingAvgConversion": {"rate": 0.2, "uniqueViewers": 640},
    },
    # 서버 판정(대시보드 시안의 판정 표). 판정은 백엔드가 계산하고 AI 서버는 계산하지 않는다(ADR-029 제안).
    # 아래 값은 위 예시 수치에 ADR-029 규칙을 사람이 적용해 적은 고정값이다.
    # level 어휘(판정 가능·비슷함 등)는 ADR-029(제안) 기준 임시값이라 팀 확정 후 바뀔 수 있다.
    # basis에는 위 집계에 있는 수치만 쓴다. 구간 경계값처럼 집계에 없는 수치는 에이전트가 인용하지 않게 넣지 않는다.
    "judgments": [
        {
            # 고유 조회자 30명 미만 보류, 30~99명 예비, 100명 이상 판정 가능
            "item": "표본 충분도",
            "level": "판정 가능",
            "basis": "고유 조회자가 100명으로 판정할 수 있는 표본입니다.",
        },
        {
            # 15/100의 95% 구간(약 9~23%) 안에 기존 상품 평균 20%가 있다.
            "item": "카테고리 대비 반응",
            "level": "비슷함",
            "basis": "가상 구매 전환율 15%의 95% 구간 안에 같은 카테고리 기존 상품 평균 20%가 있습니다.",
        },
        {
            # 첫 주 4/32(12.5%)와 마지막 주 4/25(16%)의 95% 구간이 겹친다.
            "item": "기간 추이",
            "level": "변화 판정 없음",
            "basis": "첫 주(2026-10-19)와 마지막 주(2026-11-02)의 전환율 95% 구간이 겹칩니다.",
        },
        {
            # 30명 이상 고객군 중 전체(15%)의 1.2배 이상은 20대(20%)뿐이고, 8/40의 구간 하한(약 10%)이 15%보다 낮다.
            "item": "핵심 타깃",
            "level": "후보 없음",
            "basis": "고유 조회자 30명 이상이면서 전환율이 전체보다 뚜렷하게 높은 고객군이 없습니다.",
        },
        {
            # 카테고리 대비 반응이 '낮음'이 아니므로 가격 조건(카테고리 평균보다 15% 이상 높음)은 보지 않는다.
            "item": "가격 검토 방향",
            "level": "가격 조정 근거 없음",
            "basis": "카테고리 대비 반응이 낮지 않아 가격을 먼저 점검할 근거가 없습니다.",
        },
    ],
}
