"""고정 집계 예시. 실제 집계 API(ROC-94)를 연결하기 전까지 get_aggregated_metrics가 돌려준다.

모양은 백엔드 대시보드 응답(GET /company/products/{productId}/metrics, 백엔드 API 명세서 §10 초안)을 따른다.
핵심 지표는 tests/features/ai-insight.feature Background(고유 조회자 100, 고유 가상 구매자 15, 전환율 15%)와 맞춘다.
연령대는 구간 정의가 문서마다 달라(ADR-027 제안 vs 6구간) 50대 이상 그룹은 넣지 않는다.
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
    "comparison": {
        "categoryId": 101,
        "upcomingAvgConversion": {"rate": 0.31, "uniqueViewers": 120},
        "existingAvgConversion": {"rate": 0.2, "uniqueViewers": 640},
    },
}
