"""아이디어 상품 시드(products.json)의 대표 이미지를 서비스와 같은 프롬프트로 만든다(ROC-305).

기업이 상품 정보를 입력해 "AI로 만들기"를 누르는 흐름(ROC-300 ADR `docs/adr/2026-11-12-product-image-generation.md`)과
같은 입력·같은 프롬프트 파일·같은 세부 카테고리별 포장 형태 표를 쓴다. 프롬프트는 서비스 구현(ROC-302)과 함께 쓰려고 `app/prompts/`에 둔다.
(2026-11-12 당시 프롬프트 교체: 이미 만든 시드 이미지는 그대로 두고, 다시 만들 때부터 새 프롬프트를 쓴다.)
(2026-11-13 ROC-322: 이미지 모델을 gpt-image-2.5-flare로, 프롬프트를 사실적 촬영 프롬프트로 바꿨다.
모델은 서비스와 같은 설정(app/settings.py IMAGE_MODEL)을 쓰고 프롬프트도 같은 파일이라, 시드 이미지도 이 설정으로 다시 만들었다. ai ADR `2026-11-13-image-model-flare-and-realistic-prompt`.)

실행(ai 저장소 루트에서, OPENAI_API_KEY가 환경에 있어야 한다):
    uv run python seed/idea_products/generate_images.py --out <폴더> --keys morakdam-01,wasakdang-01
    uv run python seed/idea_products/generate_images.py --out <폴더>                # 아직 없는 상품 전부
    uv run python seed/idea_products/generate_images.py --out <폴더> --keys k --redo  # 눈 검토에서 걸린 상품 다시
    uv run python seed/idea_products/generate_images.py --out <폴더> --keys k --dry-run  # 프롬프트만 보기

입력(ADR §2 요청과 같음): 상품명(name), 세부 카테고리 이름(categoryName), 중분류 코드(midCategoryCode),
핵심 특징(keyFeatures), 키워드(keywords). 가격·용량·설명은 넣지 않는다(이미지에 숫자를 그리지 않게).

스타일(중분류 코드로 정함, 표에 없으면 package)
    package  라면·스낵·아이스크림: 패키지만 (app/prompts/image_draft_package.md)
    combo    밀키트·냉동: 조리된 음식 앞 + 패키지 뒤 왼쪽 (app/prompts/image_draft_combo.md)
    공통     배경 참고 이미지 app/prompts/image_draft_background.png(연회색 콘크리트), 1024×1024

검수: CHECK_MODEL이 결과를 보고 제목·다른 글자·실제 브랜드 흔적·음식·배경을 판정한다(app/prompts/image_check_system.md).
시드는 통과하지 못하면 다시 만든다(상품당 생성 최대 MAX_ATTEMPTS번 = 처음 1 + 다시 2, Jira ROC-305).
서비스는 자동 검사·재생성을 하지 않는다(ai ADR 2026-11-12-image-generation-prompt-and-no-check). 버린 이미지는 지우지 않고 <out>/unselected/로 옮긴다.

출력: <out>/<상품 key>.png, <out>/manifest.jsonl(시도마다 프롬프트 버전·검수·사용량), <out>/review_list.csv
"""

import argparse
import base64
import csv
import json
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from string import Template

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app import image_prompts, settings
from app.image_prompts import PROMPT_VERSIONS, style_of
from app.prompt_tags import strip_prompt_tags

SEED_FILE = Path(__file__).resolve().parent / "products.json"
PROMPT_DIR = ROOT / "app" / "prompts"
BACKGROUND = PROMPT_DIR / "image_draft_background.png"
# 이미지 모델은 서비스(ROC-302)와 같은 설정(app/settings.py IMAGE_MODEL, 환경변수 IMAGE_MODEL로 바꿀 수 있다)을 쓴다.
IMAGE_MODEL = settings.IMAGE_MODEL
CHECK_MODEL = "gpt-6-luna"
MAX_ATTEMPTS = 3
IMAGE_COST_USD = 0.05  # 가격표에 없는 이미지 모델 1장 추정 단가(ADR §2 IMAGE_COST_USD와 같음). 보수적 추정이고 실측은 약 $0.018(2026-11-13)
# 생성 프롬프트 버전·템플릿·스타일 표는 서비스(ROC-302)와 같은 값을 쓴다(app/image_prompts.py).
# 생성 프롬프트(image_draft_*.md)를 바꾸면 거기 PROMPT_VERSIONS의 날짜를, 검수 프롬프트(image_check_system.md)를 바꾸면 아래 날짜를 고친다.
# -2: 음식을 담은 그릇을 소품으로 판정하던 오탐을 막음(파일럿에서 김말이 접시 3번 오탐)
CHECK_PROMPT_VERSION = "image-check-2026-11-12-2"
CHECK_TEMPLATE = Template(
    (PROMPT_DIR / "image_check_system.md").read_text(encoding="utf-8")
)

CHECK_SCHEMA = {
    "type": "object",
    "properties": {
        "text_found": {"type": "string"},
        "title_exact": {"type": "boolean"},
        "extra_text": {"type": "boolean"},
        "brand_trace": {"type": "boolean"},
        "dish_ok": {"type": "boolean"},
        "background_ok": {"type": "boolean"},
        "problems": {"type": "array", "items": {"type": "string"}},
    },
    "required": [
        "text_found",
        "title_exact",
        "extra_text",
        "brand_trace",
        "dish_ok",
        "background_ok",
        "problems",
    ],
    "additionalProperties": False,
}


def load_products() -> dict[str, dict]:
    """시드 상품을 서비스 요청 모양(name·categoryName·midCategoryCode·keyFeatures·keywords)으로 꺼낸다."""
    seed = json.loads(SEED_FILE.read_text(encoding="utf-8"))
    products = {}
    for brand in seed["brands"]:
        for product in brand["products"]:
            products[product["key"]] = {
                "name": product["name"],
                "categoryName": product["categoryName"],
                "midCategoryCode": brand["midCategoryCode"],
                "keyFeatures": product["keyFeatures"],
                "keywords": product["keywords"],
            }
    return products


def build_prompt(request: dict) -> tuple[str, str]:
    """서비스와 같은 함수로 프롬프트를 채운다(app/image_prompts.py). 포장 형태·접시류는 categoryName 표에서 고른다."""
    style = style_of(request["midCategoryCode"])
    keywords = [strip_prompt_tags(k).strip() for k in request.get("keywords", [])]
    prompt = image_prompts.build_prompt(
        style,
        request["name"],
        request["categoryName"],
        request["keyFeatures"],
        [k for k in keywords if k],
    )
    return style, prompt


def usage_of(response) -> dict | None:
    usage = getattr(response, "usage", None)
    return usage.model_dump() if usage else None


def generate(client, prompt: str):
    with open(BACKGROUND, "rb") as background:
        return client.images.edit(
            model=IMAGE_MODEL, image=[background], prompt=prompt, size="1024x1024"
        )


def check(client, image_path: Path, request: dict, style: str) -> dict:
    combo = style == "combo"
    instructions = CHECK_TEMPLATE.substitute(
        name=strip_prompt_tags(request["name"]),
        category_name=strip_prompt_tags(request["categoryName"]),
        dish_rule="앞쪽 음식이 상품명·종류와 맞는 음식인가."
        if combo
        else "패키지 앞면만 보고도 어떤 음식인지 알 수 있는가.",
        dish_word="·음식" if combo else "",
    )
    data_url = (
        "data:image/png;base64," + base64.b64encode(image_path.read_bytes()).decode()
    )
    response = client.responses.create(
        model=CHECK_MODEL,
        instructions=instructions,
        input=[
            {
                "role": "user",
                "content": [{"type": "input_image", "image_url": data_url}],
            }
        ],
        text={
            "format": {
                "type": "json_schema",
                "name": "image_check",
                "schema": CHECK_SCHEMA,
                "strict": True,
            }
        },
    )
    verdict = json.loads(response.output_text)
    verdict["pass"] = (
        verdict["title_exact"]
        and not verdict["extra_text"]
        and not verdict["brand_trace"]
        and verdict["dish_ok"]
        and verdict["background_ok"]
    )
    return {"verdict": verdict, "usage": usage_of(response)}


def read_manifest(out: Path) -> list[dict]:
    manifest = out / "manifest.jsonl"
    if not manifest.exists():
        return []
    return [
        json.loads(line) for line in manifest.read_text(encoding="utf-8").splitlines()
    ]


def write_review_list(out: Path) -> Path:
    """상품마다 마지막 시도 결과를 모아 눈 검토 목록을 만든다."""
    last = {record["key"]: record for record in read_manifest(out)}
    path = out / "review_list.csv"
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "key",
                "name",
                "style",
                "attemptNo",
                "status",
                "pass",
                "textFound",
                "problems",
            ]
        )
        for key in sorted(last):
            record = last[key]
            verdict = record.get("check", {}).get("verdict", {})
            writer.writerow(
                [
                    key,
                    record["name"],
                    record["style"],
                    record["attemptNo"],
                    record["status"],
                    verdict.get("pass", ""),
                    verdict.get("text_found", ""),
                    " / ".join(verdict.get("problems", [])) or record.get("error", ""),
                ]
            )
    return path


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--out", type=Path, required=True, help="이미지·manifest를 둘 폴더(저장소 밖)"
    )
    parser.add_argument(
        "--keys", help="쉼표로 구분한 상품 key. 없으면 이미지가 없는 상품 전부"
    )
    parser.add_argument(
        "--redo",
        action="store_true",
        help="이미 있는 이미지를 unselected/로 옮기고 다시 만든다",
    )
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument(
        "--dry-run", action="store_true", help="프롬프트만 출력하고 호출하지 않는다"
    )
    args = parser.parse_args()

    products = load_products()
    keys = [k.strip() for k in args.keys.split(",")] if args.keys else list(products)
    unknown = [k for k in keys if k not in products]
    if unknown:
        raise SystemExit(f"products.json에 없는 key: {unknown}")
    if args.dry_run:
        for key in keys:
            style, prompt = build_prompt(products[key])
            print(f"== {key} ({PROMPT_VERSIONS[style]})\n{prompt}\n")
        return 0
    if not os.environ.get("OPENAI_API_KEY"):
        raise SystemExit("OPENAI_API_KEY가 없습니다")

    import openai

    client = openai.OpenAI()
    out = args.out.resolve()
    (out / "unselected").mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    for record in read_manifest(out):
        counts[record["key"]] = counts.get(record["key"], 0) + 1
    lock = threading.Lock()

    def log(record: dict) -> None:
        with lock, open(out / "manifest.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    def set_aside(key: str, attempt_no: int) -> None:
        target = out / f"{key}.png"
        if target.exists():
            target.replace(out / "unselected" / f"{key}-a{attempt_no}.png")

    def run(key: str) -> None:
        request = products[key]
        target = out / f"{key}.png"
        done = counts.get(key, 0)
        if target.exists() and not args.redo:
            return
        if done >= MAX_ATTEMPTS:
            print(
                f"  [건너뜀] {key}: 이미 {done}번 생성(최대 {MAX_ATTEMPTS})", flush=True
            )
            return
        set_aside(key, done)
        style, prompt = build_prompt(request)
        while done < MAX_ATTEMPTS:
            done += 1
            record = {
                "key": key,
                "name": request["name"],
                "style": style,
                "model": IMAGE_MODEL,
                "promptVersion": PROMPT_VERSIONS[style],
                "checkPromptVersion": CHECK_PROMPT_VERSION,
                "attemptNo": done,
            }
            try:
                result = generate(client, prompt)
                target.write_bytes(base64.b64decode(result.data[0].b64_json))
                record["imageUsage"] = usage_of(result)
                record["check"] = check(client, target, request, style)
                record["status"] = "ok"
            # 한 장 실패로 전체가 멈추지 않게 기록하고 넘어간다(API 오류, 응답 형식 오류, 파일 쓰기 오류)
            except (openai.OpenAIError, ValueError, KeyError, TypeError, OSError) as e:
                record.update(status="error", error=f"{type(e).__name__}: {e}"[:500])
            log(record)
            verdict = record.get("check", {}).get("verdict", {})
            passed = verdict.get("pass", False)
            print(
                f"  [{record['status']}{' 통과' if passed else ' 미통과'}] {key} {request['name']} "
                f"시도 {done} {record.get('error', '')} {verdict.get('problems') or ''}",
                flush=True,
            )
            if passed:
                return
            if done < MAX_ATTEMPTS:
                set_aside(key, done)
        print(
            f"  [눈 검토 필요] {key}: 생성 {MAX_ATTEMPTS}번 모두 검수 미통과",
            flush=True,
        )

    with ThreadPoolExecutor(args.workers) as pool:
        list(pool.map(run, keys))

    images = sum(1 for r in read_manifest(out) if r["status"] == "ok")
    print(
        f"생성 {images}장(누적) · 이미지 추정 비용 ${images * IMAGE_COST_USD:.2f}"
        f"(1장 ${IMAGE_COST_USD}, 검수 비용 별도)"
    )
    print(f"눈 검토 목록: {write_review_list(out)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
