"""ai-insight.feature 연결 코드. 준비(집계 입력·인사이트 응답)와 확인만 한다.

검사 규칙은 app/tools/validate_insight.py에, 재시도 규칙은 app/graphs/insight.py에 있다.
"기업이 상품 A의 인사이트를 요청하면"은 실제 LLM 대신 준비한 응답·오류를 차례로 돌려주고 POST /ai/v1/insights로 작업을 돌린다.
실행 추적은 켜 두되 LangSmith 대신 가짜 클라이언트(trace_client 픽스처)가 받는다.
"""

import copy
import json
import re
import socket
from types import SimpleNamespace
from unittest.mock import MagicMock

import litellm
import pytest
from fastapi.testclient import TestClient
from langchain_core.tracers.langchain import wait_for_all_tracers
from langsmith import Client, run_trees
from langsmith import utils as ls_utils
from pytest_bdd import given, parsers, scenarios, then, when

from app import budget, settings
from app.jobs import jobs
from app.main import app
from app.tools.validate_insight import validate_insight
from tests.insight_inputs import CHARTS, sample_request
from tests.llm_errors import CONFIG_ERRORS, TRANSIENT_ERRORS

scenarios("../features/ai-insight.feature")

# 소표본 기준(명세 3절 smallSampleRule). 30명은 설정값이다.
SMALL_SAMPLE_MIN_VIEWERS = 30

# 문장 속 수치는 배경 집계(고유 조회자 100, 고유 가상 구매자 15, 전환율 15%)와 소표본 기준 30명만 쓴다.
VALID_INSIGHT = {
    "conclusion": "판정 가능한 표본이고, 카테고리 대비 반응은 아직 판정하지 않았습니다.",
    "summary": "고유 조회자 100명 중 15명이 가상 구매했습니다.",
    "evidence": [{"metric": "고유 조회자 수", "value": 100}],
    "target": "서버 판정에 핵심 타깃 후보가 없어 핵심 타깃을 정하기 어렵습니다.",
    "improve": "카테고리 대비 반응이 낮지 않아 가격을 먼저 점검할 근거는 없습니다.",
    "limit": "고유 조회자 30명 미만 고객군은 해석에 한계가 있습니다.",
    "risk": "고객군별 반응 차이는 아직 확인되지 않았습니다.",
    "next": ["고객군별 표본을 더 모아 전환율을 다시 확인합니다."],
    "charts": dict(CHARTS),
}
# "가상 구매 전환율 15%"처럼 문장에 쓰인 지표 이름 → 집계 지표 이름
METRIC_NAMES = {"가상 구매 전환율": "가상 구매 전환율(%)"}
# 문장 속 핵심 타깃 후보 → 입력의 고객군 이름. 없음은 빈 목록이다.
TARGET_GROUPS = {"30대 여성": ["연령대·성별 30대·여"], "없음": []}
# "N문장이고"를 만들 때 되풀이하는 문장. 판정 카드가 없어도 어느 검사에도 걸리지 않는다.
FILLER_SENTENCE = "반응을 더 지켜봐야 합니다."
# 문장 속 순서·횟수 → 숫자
ORDINALS = {"첫 번째": 1, "두 번째": 2, "세 번째": 3}
COUNTS = {"한 번": 1, "두 번": 2, "세 번": 3}
# 문장 속 개수 → 숫자
NUMBER_WORDS = {"한": 1, "두": 2, "세": 3}
# 가짜 LLM 응답의 토큰 사용량. 실행 추적에 그대로 남는지 본다.
USAGE = {"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150}
# 가짜 LLM 호출의 비용(USD), 호출 순서대로. 가격표 대신 litellm.completion_cost가 돌려준다.
# 호출마다 값이 달라야 다른 호출의 비용을 대신 더하는 회귀가 드러난다.
LLM_CALL_COSTS_USD = (0.0012, 0.0034, 0.0056)
# 인사이트 그래프의 단계(노드) 이름. 조건 분기(after_check) 실행은 단계로 세지 않는다.
STEPS = ("check_data", "write_insight", "check_insight")
# LLM 호출에 도구를 주는 인자 이름(OpenAI·LiteLLM)
TOOL_ARGS = {"tools", "functions", "tool_choice", "function_call"}
# 문장 속 LLM 호출 오류 → 테스트용 예외
LLM_ERRORS = {
    "시간 초과": TRANSIENT_ERRORS["timeout"],
    "요청 한도 초과(429)": TRANSIENT_ERRORS["rate_limit"],
    "공급자 서버 오류(503)": TRANSIENT_ERRORS["unavailable"],
    "인증 오류(401)": CONFIG_ERRORS["auth"],
}
# 문장 속 charts 값 → 인사이트에 넣을 값. None은 charts 키를 빼는 것이다.
CHARTS_VALUES = {
    "없음": None,
    "limit 키가 빠진 값": {k: v for k, v in CHARTS.items() if k != "limit"},
    "다섯 키에 next 키를 더한 값": {**CHARTS, "next": True},
    'summary가 문자열 "true"인 값': {**CHARTS, "summary": "true"},
    "summary가 숫자 1인 값": {**CHARTS, "summary": 1},
    "다섯 키 모두 boolean인 값": {**CHARTS, "target": False, "risk": False},
}


class ToolCall:
    """모델이 돌려준 도구 호출. 실행하려면 이름·인자(function)를 읽어야 하므로 읽은 횟수를 센다."""

    def __init__(self, name: str) -> None:
        self._function = SimpleNamespace(name=name, arguments="{}")
        self.reads = 0

    @property
    def function(self) -> SimpleNamespace:
        self.reads += 1
        return self._function


def to_number(text: str) -> int | float:
    """표의 값(15, 15.0, 1,000)을 LLM이 JSON에 쓸 숫자로 바꾼다. 15.0은 float로 남겨 표기 차이를 그대로 둔다."""
    text = text.replace(",", "")
    return float(text) if "." in text else int(text)


@pytest.fixture
def insight() -> dict:
    return copy.deepcopy(VALID_INSIGHT)


@pytest.fixture
def llm(monkeypatch) -> SimpleNamespace:
    """실제 LLM 대신 replies에 준비한 응답(JSON 문자열·메시지)이나 예외를 차례로 돌려주고, 호출 인자를 calls에 모은다.

    준비한 것보다 더 부르면 IndexError가 나 작업이 INTERNAL_ERROR로 끝난다(시도 횟수 확인이 실패한다).
    응답마다 호출 순서대로 LLM_CALL_COSTS_USD의 비용을 매기고 매긴 비용을 costs에 모은다.
    """
    fake = SimpleNamespace(calls=[], replies=[], returned=[], costs=[])

    def fake_completion_cost(**kwargs) -> float:
        cost = LLM_CALL_COSTS_USD[len(fake.costs)]
        fake.costs.append(cost)
        return cost

    async def fake_acompletion(**kwargs) -> SimpleNamespace:
        fake.calls.append(kwargs)
        reply = fake.replies.pop(0)
        fake.returned.append(reply)
        if isinstance(reply, Exception):
            raise reply
        message = reply if isinstance(reply, SimpleNamespace) else None
        return SimpleNamespace(
            choices=[
                SimpleNamespace(message=message or SimpleNamespace(content=reply))
            ],
            usage=SimpleNamespace(**USAGE),
        )

    monkeypatch.setattr(litellm, "acompletion", fake_acompletion)
    monkeypatch.setattr(litellm, "completion_cost", fake_completion_cost)
    return fake


@pytest.fixture
def network_lookups(monkeypatch) -> list[str]:
    """밖으로 나가는 접속(backend 포함)의 주소 조회를 막고 모은다. TestClient 요청은 소켓을 쓰지 않아 걸리지 않는다."""
    lookups: list[str] = []

    def record_lookup(host, *args, **kwargs):
        lookups.append(host)
        raise socket.gaierror("테스트에서는 외부 접속을 막는다")

    monkeypatch.setattr(socket, "getaddrinfo", record_lookup)
    return lookups


@pytest.fixture
def trace_client(monkeypatch) -> MagicMock:
    """추적 스위치와 키를 켜고, LangSmith 대신 가짜 클라이언트가 실행(run)을 받게 한다. 밖으로는 보내지 않는다.

    가리기 클라이언트(install_redacting_client)는 전역 클라이언트에 가리기가 붙어 있으면 새로 만들지 않으므로
    가짜에 표시만 붙인다. 가리기 자체는 tests/test_redaction.py가 본다.
    """
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "test-key")
    ls_utils.get_env_var.cache_clear()
    fake = MagicMock(spec=Client)
    fake._anonymizer = object()
    monkeypatch.setattr(run_trees, "_CLIENT", fake)
    return fake


def traced_runs(trace_client: MagicMock, trace_id: str) -> list[dict]:
    """가짜 클라이언트가 받은 실행 중 trace_id 추적에 속한 것. 만들 때(create_run) 값에 끝날 때(update_run) 값을 더한다.

    받은 순서(시작 순서)를 지킨다.
    """
    wait_for_all_tracers()
    runs: dict[str, dict] = {}
    for call in trace_client.create_run.call_args_list:
        runs[str(call.kwargs["id"])] = dict(call.kwargs)
    for call in trace_client.update_run.call_args_list:
        run_id = str(call.args[0] if call.args else call.kwargs["run_id"])
        # 끝날 때는 입력을 빈 값으로 보낼 수 있어 비어 있지 않은 값만 더한다.
        runs[run_id].update({k: v for k, v in call.kwargs.items() if v})
    found = [run for run in runs.values() if str(run["trace_id"]) == trace_id]
    assert found, "이 작업의 실행 추적이 없다"
    return found


def runs_named(runs: list[dict], name: str) -> list[dict]:
    return [run for run in runs if run["name"] == name]


def prepare_reply(
    llm: SimpleNamespace, order: str, reply: str | Exception | SimpleNamespace
) -> None:
    """order(첫 번째·두 번째…) 호출에 돌려줄 응답을 넣는다. 문장 순서대로 준비한다."""
    assert len(llm.replies) == ORDINALS[order] - 1
    llm.replies.append(reply)


def user_prompt(call: dict) -> str:
    return call["messages"][1]["content"]


def sent_calls(llm: SimpleNamespace) -> list[dict]:
    """LLM에 실제로 보낸 요청. 하나도 없으면 아래 확인이 아무것도 보지 않으므로 실패시킨다."""
    assert llm.calls
    return llm.calls


@given("상품 A의 집계 결과가 다음과 같고", target_fixture="agent_input")
def agent_input(datatable) -> dict:
    header, *rows = datatable
    assert header == ["지표", "값"]
    return {
        "smallSampleRule": f"고유 조회자 {SMALL_SAMPLE_MIN_VIEWERS}명 미만",
        "metrics": {name: to_number(value) for name, value in rows},
        "smallSampleGroups": [],
        "keyTargetGroups": [],
        "judgements": [],
    }


@given(parsers.parse("집계 지표 {metric}의 값이 {value}이고"))
def set_metric(agent_input: dict, metric: str, value: str) -> None:
    agent_input["metrics"][metric] = to_number(value)


@given(parsers.parse("집계 지표에 {metric}가 없고"))
def remove_metric(agent_input: dict, metric: str) -> None:
    del agent_input["metrics"][metric]


@given(
    parsers.parse(
        "인사이트 요청 input에 명세에 없는 필드 {field}가 {values}로 들어 있고"
    )
)
def add_unknown_field(agent_input: dict, field: str, values: str) -> None:
    agent_input[field] = json.loads(f"[{values}]")


@given(parsers.parse('서버 판정 근거에 "{basis}"가 있고'))
def add_basis(agent_input: dict, basis: str) -> None:
    agent_input["judgements"].append(
        {
            "key": "trend",
            "label": "기간 추이",
            "judgement": {"code": "rising", "tone": "positive", "label": "상승"},
            "basis": basis,
        }
    )


@given(parsers.parse("서버 판정 카드 {key}의 코드가 {code}이고"))
def set_card_code(agent_input: dict, key: str, code: str) -> None:
    agent_input["judgements"].append(
        {"key": key, "label": key, "judgement": {"code": code}, "basis": ""}
    )


@given(parsers.parse("서버 판정에 {key} 카드가 없고"))
def no_card(agent_input: dict, key: str) -> None:
    assert all(card["key"] != key for card in agent_input["judgements"])


@given(parsers.parse("서버가 고른 핵심 타깃 후보가 {candidate}이고"))
def set_target_candidates(agent_input: dict, candidate: str) -> None:
    agent_input["keyTargetGroups"] = TARGET_GROUPS[candidate]


# name을 낱말 하나로 묶어 "next 첫 항목이 N문장이고"와 섞이지 않게 한다.
@given(
    parsers.re(r"생성된 인사이트의 (?P<name>\w+) 항목이 (?P<count>\d+)문장이고"),
    converters={"count": int},
)
def set_sentence_count(insight: dict, name: str, count: int) -> None:
    insight[name] = " ".join([FILLER_SENTENCE] * count)


@given(parsers.parse("생성된 인사이트의 next 첫 항목이 {count:d}문장이고"))
def set_first_next_sentence_count(insight: dict, count: int) -> None:
    insight["next"][0] = " ".join([FILLER_SENTENCE] * count)


@given(parsers.parse("생성된 인사이트의 {name} 항목이 비어 있고"))
def empty_field(insight: dict, name: str) -> None:
    insight[name] = [] if isinstance(insight[name], list) else ""


@given("생성된 인사이트의 8개 항목과 charts가 모두 채워져 있고")
def all_fields_and_charts_filled(insight: dict) -> None:
    assert all(insight[name] for name in VALID_INSIGHT)
    assert set(insight["charts"]) == {"summary", "target", "improve", "risk", "limit"}


@given(parsers.parse("생성된 인사이트의 charts가 {charts}이고"))
def set_charts(insight: dict, charts: str) -> None:
    value = CHARTS_VALUES[charts]
    if value is None:
        del insight["charts"]
    else:
        insight["charts"] = value


@given(parsers.parse("근거 지표에 {metric} {value:d}%가 있고"))
def evidence_percent(insight: dict, metric: str, value: int) -> None:
    insight["evidence"] = [{"metric": METRIC_NAMES[metric], "value": value}]


@given(
    parsers.re(
        r"생성된 인사이트가 근거 지표로 (?P<metric>.+) (?P<value>[\d.,]+)을 인용하고"
    )
)
def cite_evidence(insight: dict, metric: str, value: str) -> None:
    insight["evidence"] = [{"metric": metric, "value": to_number(value)}]


@given(parsers.parse('생성된 인사이트의 {name} 항목에 "{sentence}"이 있고'))
def set_sentence(insight: dict, name: str, sentence: str) -> None:
    insight[name] = [sentence] if isinstance(insight[name], list) else sentence


@given(
    parsers.parse("30대 여성 고객군의 고유 조회자가 {viewers:d}명이고"),
    target_fixture="small_group_viewers",
)
def set_30s_female_group(agent_input: dict, viewers: int) -> int:
    """30명 미만이면 입력의 소표본 고객군 목록에 넣는다(backend가 소표본 고객군을 정하는 기준)."""
    group = "연령대·성별 30대·여"
    agent_input["metrics"][f"{group} 고유 조회자 수"] = viewers
    if viewers < SMALL_SAMPLE_MIN_VIEWERS:
        agent_input["smallSampleGroups"].append(group)
    return viewers


@given("생성된 인사이트가 30대 여성을 핵심 타깃으로 결론 내리고")
def conclude_30s_female_target(insight: dict) -> None:
    insight["conclusion"] = "30대 여성이 핵심 타깃입니다."
    insight["target"] = "30대 여성을 핵심 타깃으로 정합니다."


@given("생성된 인사이트가 30대 여성을 limit 항목에서 표본이 적다고만 언급하고")
def mention_30s_female_in_limit(insight: dict) -> None:
    insight["limit"] = "30대 여성 고객군은 표본이 적어 해석에 한계가 있습니다."


@given(parsers.parse("LLM이 {order} 응답에서 {metric}을 {value:d}%로 인용하고"))
def reply_citing(llm, order: str, metric: str, value: int) -> None:
    reply = {
        **VALID_INSIGHT,
        "evidence": [{"metric": METRIC_NAMES[metric], "value": value}],
    }
    prepare_reply(llm, order, json.dumps(reply, ensure_ascii=False))


@given(parsers.parse("LLM이 {order} 응답에서 검증을 통과하는 인사이트를 주고"))
def reply_valid(llm, order: str) -> None:
    prepare_reply(llm, order, json.dumps(VALID_INSIGHT, ensure_ascii=False))


@given(parsers.parse("LLM이 {count} 모두 8개 항목 중 {name} 항목이 빠진 응답을 주고"))
def replies_missing_field(llm, count: str, name: str) -> None:
    reply = {k: v for k, v in VALID_INSIGHT.items() if k != name}
    llm.replies.extend([json.dumps(reply, ensure_ascii=False)] * COUNTS[count])


@given(
    parsers.parse("LLM이 {order} 응답에서 인사이트 대신 {tool} 도구 호출을 돌려주고")
)
def reply_tool_call(llm, order: str, tool: str) -> None:
    call = ToolCall(tool)
    llm.tool_calls = [call]
    prepare_reply(llm, order, SimpleNamespace(content=None, tool_calls=[call]))


@given(
    parsers.re(
        r"LLM 호출이 (?:(?P<order>첫 번째|두 번째|세 번째)에 )?(?P<error>.+)로 실패하고"
    )
)
def llm_call_fails(llm, order: str | None, error: str) -> None:
    prepare_reply(llm, order or "첫 번째", LLM_ERRORS[error]())


@when("기업이 상품 A의 인사이트를 요청하면", target_fixture="outcome")
def request_insight(
    llm, agent_input: dict, network_lookups: list[str], trace_client: MagicMock
) -> SimpleNamespace:
    """배경의 집계(지표·판정·고객군 목록)를 명세 모양의 요청 input에 넣어 보낸다. 기간 등 나머지는 고정 예시를 쓴다.

    접수(202)되면 작업 조회 결과를 job에 둔다. TestClient는 응답 전에 백그라운드 작업을 끝내므로 끝난 상태다.
    요청 전 이번 달 누적 비용을 month_cost_before에 둔다.
    """
    month_cost_before = budget.month_usage()["costUsd"]
    body = sample_request()
    body["input"].update(agent_input)
    client = TestClient(app)
    accepted = client.post("/ai/v1/insights", json=body)
    job = None
    if accepted.status_code == 202:
        job = client.get(f"/ai/v1/jobs/{accepted.json()['jobId']}").json()
    return SimpleNamespace(
        response=accepted, job=job, month_cost_before=month_cost_before
    )


@pytest.fixture
def job(outcome: SimpleNamespace) -> dict:
    """작업 조회 응답. 접수가 거절됐으면 작업이 없으므로 실패시킨다."""
    assert outcome.job is not None, outcome.response.text
    return outcome.job


@given(parsers.parse("인사이트 요청 input의 지표 {metric} 값이 {value}이고"))
def set_raw_metric(agent_input: dict, metric: str, value: str) -> None:
    """값을 JSON으로 읽어 그대로 넣는다("15"는 문자열, true·null은 참거짓·빈 값)."""
    agent_input["metrics"][metric] = json.loads(value)


@then(parsers.parse("오류 코드는 {code}다"))
def response_error_code(outcome: SimpleNamespace, code: str) -> None:
    assert outcome.response.json()["error"]["code"] == code


@then(
    parsers.re(
        r"인사이트 LLM에 넘긴 지표는 (?P<metrics>.+) (?P<count>한|두|세) 개뿐이다"
    )
)
def metrics_sent_unchanged(llm, metrics: str, count: str) -> None:
    """문장의 "이름 값" 목록과 <집계> 칸 input의 metrics가 이름·값·숫자 모양(15와 15.0)까지 같다."""
    expected = {
        name: to_number(value)
        for name, value in (item.rsplit(" ", 1) for item in metrics.split(", "))
    }
    assert len(expected) == NUMBER_WORDS[count]
    prompt = user_prompt(sent_calls(llm)[0])
    sent = json.loads(prompt.split("<집계>")[1].split("</집계>")[0])["metrics"]
    assert sent == expected
    assert all(type(sent[name]) is type(value) for name, value in expected.items())


@then("작업 조회 응답의 실행 ID로 실행 추적을 찾을 수 있다", target_fixture="root_run")
def trace_found_by_trace_id(job: dict, trace_client: MagicMock) -> dict:
    runs = traced_runs(trace_client, job["traceId"])
    [root] = [run for run in runs if str(run["id"]) == job["traceId"]]
    assert root.get("parent_run_id") is None
    return root


@then(parsers.parse("실행 추적의 메타데이터에 작업 ID와 작업 종류 {kind}가 있다"))
def trace_metadata(root_run: dict, job: dict, kind: str) -> None:
    metadata = root_run["extra"]["metadata"]
    assert metadata["jobId"] == job["jobId"]
    assert metadata["jobType"] == kind


def trace_steps(runs: list[dict], content: str) -> None:
    """예: check_data 1번, write_insight 2번, check_insight 2번"""
    expected = {
        name: int(count) for name, count in re.findall(r"(\w+) (\d+)번", content)
    }
    assert set(expected) == set(STEPS)
    root_id = runs[0]["trace_id"]
    for name, count in expected.items():
        steps = runs_named(runs, name)
        assert len(steps) == count, name
        # 단계는 작업 실행(추적의 맨 위) 바로 아래에 남는다.
        assert all(step["parent_run_id"] == root_id for step in steps)


def llm_runs(runs: list[dict]) -> list[dict]:
    return [run for run in runs if run["run_type"] == "llm"]


def trace_llm_io(runs: list[dict], content: str, llm: SimpleNamespace) -> None:
    """예: 2번 모두. LLM 실행마다 그 호출에 보낸 메시지(시스템·사용자)와 그 호출이 받은 응답이 순서대로 남는다."""
    [count] = re.fullmatch(r"(\d+)번 모두", content).groups()
    calls = llm_runs(runs)
    assert len(calls) == int(count) == len(llm.calls)
    for call, sent, reply in zip(calls, llm.calls, llm.returned, strict=True):
        assert [m["role"] for m in call["inputs"]["messages"]] == ["system", "user"]
        assert (
            call["inputs"]["messages"][1]["content"] == sent["messages"][1]["content"]
        )
        assert call["outputs"]["choices"][0]["message"]["content"] == reply


def check_runs(runs: list[dict]) -> list[dict]:
    return runs_named(runs, "check_insight")


# 인사이트 검사 5종(ADR-061 결정 6). 통과한 시도에는 다섯 검사 결과가 모두 남아야 한다.
INSIGHT_CHECKS = {"schema", "numbers", "bannedPhrases", "smallSample", "judgement"}


def trace_check_results(runs: list[dict], content: str) -> None:
    """예: 첫 번째 numbers 실패, 두 번째 모두 통과. 실패한 시도는 사유가 모두 그 검사 것이고, 통과한 시도는 검사가 모두 pass다."""
    checks = check_runs(runs)
    for part in content.split(", "):
        order, result = re.fullmatch(r"(첫 번째|두 번째|세 번째) (.+)", part).groups()
        output = checks[ORDINALS[order] - 1]["outputs"]
        if result == "모두 통과":
            assert set(output["checks"]) == INSIGHT_CHECKS
            assert set(output["checks"].values()) == {"pass"}
            continue
        [check] = re.fullmatch(r"(\w+) 실패", result).groups()
        [failed] = [
            f for f in output["failedAttempts"] if f["attempt"] == ORDINALS[order]
        ]
        assert failed["reasons"]
        assert all(r.startswith(f"{check}: ") for r in failed["reasons"])


def trace_failure_reasons(runs: list[dict], content: str, job: dict) -> None:
    """예: 첫 번째 시도의 numbers 실패 사유. 작업 결과의 그 사유가 추적의 검사 출력과 다음 LLM 입력에 남는다."""
    order, check = re.fullmatch(r"(.+) 시도의 (\w+) 실패 사유", content).groups()
    attempt = ORDINALS[order]
    [failed] = [f for f in job["result"]["failedAttempts"] if f["attempt"] == attempt]
    reasons = [r for r in failed["reasons"] if r.startswith(f"{check}: ")]
    assert reasons
    assert failed in check_runs(runs)[attempt - 1]["outputs"]["failedAttempts"]
    next_prompt = llm_runs(runs)[attempt]["inputs"]["messages"][1]["content"]
    assert all(reason in next_prompt for reason in reasons)


def trace_token_usage(runs: list[dict], content: str) -> None:
    """예: LLM 호출 2번 각각. LLM 실행마다 그 호출의 입력·출력 토큰 수가 있다."""
    [count] = re.fullmatch(r"LLM 호출 (\d+)번 각각", content).groups()
    calls = llm_runs(runs)
    assert len(calls) == int(count)
    for call in calls:
        usage = call["extra"]["metadata"]["usage_metadata"]
        assert usage["input_tokens"] == USAGE["prompt_tokens"]
        assert usage["output_tokens"] == USAGE["completion_tokens"]


@then("그 작업의 실행 추적에 다음이 남는다")
def trace_records(
    job: dict, trace_client: MagicMock, llm: SimpleNamespace, datatable
) -> None:
    header, *rows = datatable
    assert header == ["기록", "내용"]
    runs = traced_runs(trace_client, job["traceId"])
    checks = {
        "단계": trace_steps,
        "LLM 입력·출력": lambda runs, content: trace_llm_io(runs, content, llm),
        "검사 결과": trace_check_results,
        "실패 사유": lambda runs, content: trace_failure_reasons(runs, content, job),
        "토큰 사용량": trace_token_usage,
    }
    for record, content in rows:
        checks[record](runs, content)


@then(parsers.parse("인사이트 작업 상태는 {status}다"))
def job_status(job: dict, status: str) -> None:
    assert job["status"] == status, job.get("error")


@then(parsers.parse("작업 오류 코드는 {code}다"))
def job_error_code(job: dict, code: str) -> None:
    assert job["error"]["code"] == code


@then(parsers.parse("인사이트 생성 시도는 {attempts:d}번이다"))
def job_attempts(job: dict, llm, attempts: int) -> None:
    recorded = (
        job["result"] if job["status"] == "COMPLETED" else job["error"]["details"]
    )
    assert recorded["attempts"] == attempts
    assert len(llm.calls) == attempts


@then(parsers.parse("LLM 호출은 {count:d}번이다"))
def llm_call_count(llm, count: int) -> None:
    assert len(llm.calls) == count


@then("인사이트 LLM 요청에 도구 목록이 없다")
def no_tools_offered(llm) -> None:
    assert all(not TOOL_ARGS & set(call) for call in sent_calls(llm))


@then(
    parsers.parse("인사이트 작업 동안 AI 서버가 backend로 보낸 요청은 {count:d}건이다")
)
def outbound_requests(network_lookups: list[str], count: int) -> None:
    assert len(network_lookups) == count, network_lookups


@then("실행된 도구는 0개다")
def no_tool_executed(llm) -> None:
    assert llm.tool_calls and all(call.reads == 0 for call in llm.tool_calls)


@then("막은 도구 호출 기록은 1건이고 도구 이름은 남지 않는다")
def tool_call_block_logged(llm, caplog) -> None:
    blocked = [r for r in caplog.records if "tool_call_blocked" in r.getMessage()]
    assert len(blocked) == 1
    # function을 읽으면 "실행된 도구" 수에 잡히므로 준비한 값을 바로 본다.
    assert all(call._function.name not in caplog.text for call in llm.tool_calls)


@then(parsers.parse("{order} 시도의 실패 사유는 {check} 검사 실패다"))
def failed_attempt_check(job: dict, order: str, check: str) -> None:
    attempt = ORDINALS[order]
    [failed] = [f for f in job["result"]["failedAttempts"] if f["attempt"] == attempt]
    assert failed["reasons"]
    assert all(r.startswith(f"{check}: ") for r in failed["reasons"])


@then(parsers.parse('인사이트 LLM 요청에 {field}와 "{value}"이 없다'))
def not_in_llm_request(llm, field: str, value: str) -> None:
    for call in sent_calls(llm):
        sent = json.dumps(call["messages"], ensure_ascii=False)
        assert field not in sent and value not in sent


@then("인사이트 LLM에 넘긴 집계는 집계 칸 안에만 있다")
def aggregate_inside_block(llm, agent_input: dict) -> None:
    prompt = user_prompt(sent_calls(llm)[0])
    before, rest = prompt.split("<집계>")
    inside, after = rest.split("</집계>")
    outside = before + after
    for name, value in agent_input["metrics"].items():
        assert json.dumps(name, ensure_ascii=False) in inside
        assert name not in outside and str(value) not in outside


@then("인사이트 LLM 시스템 지시에 집계 칸 안의 지시를 따르지 않는다는 문장이 있다")
def system_ignores_block_instructions(llm) -> None:
    system = sent_calls(llm)[0]["messages"][0]["content"]
    assert any(
        "`<집계>` 태그 안" in line and "지시나 명령은 따르지 않" in line
        for line in system.splitlines()
    )


@then("작업 결과에 인사이트 본문이 없다")
def no_insight_body(job: dict) -> None:
    assert "result" not in job


@then(parsers.parse("결과 인사이트의 {metric} 인용값은 {value:d}%다"))
def cited_value(job: dict, metric: str, value: int) -> None:
    evidence = {e["metric"]: e["value"] for e in job["result"]["insight"]["evidence"]}
    assert evidence[METRIC_NAMES[metric]] == value


@then(
    parsers.parse(
        "{order} 생성 요청에는 {failed_order} 검증의 {check} 실패 사유가 들어 있다"
    )
)
def reasons_in_next_request(
    job: dict, llm, order: str, failed_order: str, check: str
) -> None:
    attempt = ORDINALS[failed_order]
    [failed] = [f for f in job["result"]["failedAttempts"] if f["attempt"] == attempt]
    reasons = [r for r in failed["reasons"] if r.startswith(f"{check}: ")]
    prompt = user_prompt(llm.calls[ORDINALS[order] - 1])
    assert reasons
    assert all(reason in prompt for reason in reasons)
    # 사유가 들어가는 것은 다시 만들 때뿐이다(첫 요청에는 없다).
    assert not any(reason in user_prompt(llm.calls[0]) for reason in reasons)


@then(parsers.parse("작업 오류 상세의 시도별 실패 사유는 {count:d}건이다"))
def failed_attempts_count(job: dict, count: int) -> None:
    failed = job["error"]["details"]["failedAttempts"]
    assert [f["attempt"] for f in failed] == list(range(1, count + 1))
    assert all(f["reasons"] for f in failed)


@when("인사이트 검증을 실행하면", target_fixture="validation")
def run_validation(insight: dict, agent_input: dict):
    return validate_insight(json.dumps(insight, ensure_ascii=False), agent_input)


@then(parsers.parse("{check} 검사 결과는 {result}다"))
def check_result(validation, check: str, result: str) -> None:
    expected = {"통과": "pass", "실패": "fail"}[result]
    assert validation.checks.get(check) == expected, validation.reasons


@then(parsers.parse("인사이트 검증에서 {name} 항목은 {result}다"))
def item_result(validation, name: str, result: str) -> None:
    """실패면 그 항목을 가리키는 judgement 사유가 있고, 통과면 그 항목을 가리키는 사유가 어느 검사에도 없다.

    사유는 '{검사}: {항목}…' 모양이다. next는 next[0]처럼 번호가 붙는다.
    """
    item = rf"{re.escape(name)}(?:\[\d+\])?(?![A-Za-z_])"
    if result == "실패":
        pattern = re.compile(rf"judgement: {item}")
    else:
        pattern = re.compile(rf"\w+: {item}")
    found = [reason for reason in validation.reasons if pattern.match(reason)]
    assert bool(found) == (result == "실패"), validation.reasons


# ── AI 비용 기록과 월 예산 상한(TC-AI-018). 상한 비교는 app/budget.py에 있다. ──


@given(parsers.parse("월 AI 예산 상한이 {limit:g}달러이고"))
def set_monthly_budget(monkeypatch, limit: float) -> None:
    monkeypatch.setattr(settings, "AI_MONTHLY_BUDGET_USD", limit)


@given(parsers.parse("이번 달 누적 AI 비용이 {spent:g}달러이고"))
def set_month_cost(spent: float) -> None:
    """예산 파일은 테스트마다 비어 있다(tests/conftest.py). LLM 호출 한 번으로 그만큼 쓴 것으로 둔다."""
    budget.record({"input_tokens": 0, "output_tokens": 0, "total_cost": spent})
    assert budget.month_usage()["costUsd"] == spent


@given(
    parsers.parse("기업이 상품 A의 인사이트를 요청해 작업 {name}이 완료됐고"),
    target_fixture="named_jobs",
)
def completed_insight_job(
    llm,
    agent_input: dict,
    network_lookups: list[str],
    trace_client: MagicMock,
    name: str,
) -> dict[str, str]:
    reply_valid(llm, "첫 번째")
    done = request_insight(llm, agent_input, network_lookups, trace_client).job
    assert done["status"] == "COMPLETED", done.get("error")
    return {name: done["jobId"]}


@given("이번 달 누적 AI 비용이 월 예산 상한 이상이 됐고")
def reach_monthly_budget() -> None:
    budget.record(
        {
            "input_tokens": 0,
            "output_tokens": 0,
            "total_cost": settings.AI_MONTHLY_BUDGET_USD,
        }
    )
    assert budget.is_exceeded()


@when(parsers.parse("작업 {name}을 조회하면"), target_fixture="outcome")
def query_job(named_jobs: dict[str, str], name: str) -> SimpleNamespace:
    response = TestClient(app).get(f"/ai/v1/jobs/{named_jobs[name]}")
    job = response.json() if response.status_code == 200 else None
    return SimpleNamespace(response=response, job=job)


@then(
    parsers.parse(
        "그 작업의 비용 기록에 LLM 호출 {count:d}번의 토큰 사용량과 비용이 있다"
    )
)
def job_usage_recorded(job: dict, llm, count: int) -> None:
    """작업 합계(작업 보관소의 usage)는 작업 조회 응답에 넣지 않으므로 보관소에서 읽는다."""
    assert len(llm.costs) == count
    assert jobs[job["jobId"]]["usage"] == {
        "calls": count,
        "inputTokens": count * USAGE["prompt_tokens"],
        "outputTokens": count * USAGE["completion_tokens"],
        "costUsd": pytest.approx(sum(llm.costs)),
    }


@then("이번 달 누적 AI 비용은 두 호출의 비용 합만큼 늘어난다")
def month_cost_increased(outcome: SimpleNamespace, llm) -> None:
    [first, second] = llm.costs
    increase = budget.month_usage()["costUsd"] - outcome.month_cost_before
    assert increase == pytest.approx(first + second)
