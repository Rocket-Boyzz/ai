"""아이디어 상품 시드(products.json)를 작성 기준(docs/data/idea-product-seed.md)에 비춰 검사한다.

실행(ai 저장소 루트에서):
    uv run python seed/idea_products/check.py
    uv run python seed/idea_products/check.py --existing <product.csv> --categories <category.csv>

--existing·--categories는 기존 상품 내보내기 CSV(data-pipeline export)다. 주면 가격 범위(100g·ml당 25~75%)와
기존 상품 이름 겹침, 카테고리 계층까지 검사한다. 문제가 하나라도 있으면 종료 코드 1이다.
"""

import argparse
import csv
import difflib
import json
import re
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.rules.brand_terms import find_brand_hits

SEED_FILE = Path(__file__).resolve().parent / "products.json"
STATUSES = {"listed", "pending", "rejected"}
IMAGE_STYLES = {"A", "C"}
MAX_PRODUCTS_PER_BRAND = 20
MAX_KEYWORDS = 10
MAX_DESCRIPTION_LENGTH = (
    300  # 상세 설명 글자 수 상한(공백 포함, 사용자 결정 2026-11-12)
)
MIN_PRICE = 100  # productRevision.price CHECK
SIMILAR_NAME_RATIO = 0.85
# ROC-89: 질병 예방·치료 효능 표현만 금지한다. 영양·건강 표현은 걸지 않는다.
DISEASE_WORDS = ("예방", "치료", "면역", "질병", "질환", "완화", "낫게", "처방")
DIGIT_PATTERN = re.compile(r"\d")
UNIT_PATTERN = re.compile(r"^(\d+(?:\.\d+)?)(g|ml)(?:×(\d+)입)?$")
PRODUCT_FIELDS = (
    "key",
    "status",
    "categoryCode",
    "categoryName",
    "name",
    "price",
    "unitLabel",
    "totalAmount",
    "keyFeatures",
    "keywords",
    "description",
)


def quantile(values: list[float], ratio: float) -> float:
    """PostgreSQL percentile_cont와 같은 선형 보간 분위수."""
    ordered = sorted(values)
    position = (len(ordered) - 1) * ratio
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def compact(text: str) -> str:
    return "".join(unicodedata.normalize("NFKC", text).split()).lower()


def parse_amount(unit_label: str) -> tuple[float, str] | None:
    """'80g×5입' → (400, 'g'). 시드는 '숫자+단위' 또는 '숫자+단위×N입'만 쓴다."""
    match = UNIT_PATTERN.match(unit_label)
    if not match:
        return None
    amount = float(match.group(1)) * int(match.group(3) or 1)
    return amount, match.group(2)


def load_categories(path: Path) -> dict[str, dict]:
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    by_id = {row["id"]: row for row in rows}
    categories = {}
    for row in rows:
        parent = by_id.get(row["parentCategoryId"] or "")
        categories[row["naverCategoryCode"]] = {
            "id": row["id"],
            "name": row["name"],
            "depth": int(row["depth"]),
            "amountUnit": row["amountUnit"],
            "parentCode": parent["naverCategoryCode"] if parent else None,
        }
    return categories


def load_existing(path: Path, categories: dict[str, dict]) -> tuple[dict, list[str]]:
    """세부 카테고리별 100g(ml)당 가격 목록(가격 통계 표본 규칙)과 기존 상품 이름."""
    code_by_id = {value["id"]: code for code, value in categories.items()}
    per_unit: dict[str, list[float]] = defaultdict(list)
    names = []
    for row in csv.DictReader(path.open(encoding="utf-8")):
        names.append(row["name"])
        code = code_by_id.get(row["categoryId"])
        if (
            row["productType"] != "existing"
            or row["status"] != "listed"
            or not row["totalAmount"]
            or code is None
            or row["amountUnit"] != categories[code]["amountUnit"]
        ):
            continue
        per_unit[code].append(float(row["price"]) * 100 / float(row["totalAmount"]))
    return per_unit, names


def check_text(where: str, field: str, text: str, problems: list[str]) -> None:
    hits = find_brand_hits(text)
    if hits:
        problems.append(f"{where}: {field}에 금지어 {hits}")


def check(
    seed: dict, categories: dict | None, existing: tuple | None
) -> tuple[list[str], list[str]]:
    problems: list[str] = []
    notes: list[str] = []
    seen: dict[str, set] = defaultdict(set)

    def unique(kind: str, value: str, where: str) -> None:
        if value in seen[kind]:
            problems.append(f"{where}: {kind} '{value}' 중복")
        seen[kind].add(value)

    per_unit, existing_names = existing if existing else ({}, [])
    existing_compact = {compact(name): name for name in existing_names}

    for brand in seed["brands"]:
        b = brand["key"]
        for kind in ("key", "name", "loginId", "bizRegNo", "midCategoryCode"):
            unique(f"brand.{kind}", brand[kind], b)
        check_text(b, "브랜드 이름", brand["name"], problems)
        if compact(brand["name"]) in {compact(n) for n in existing_names}:
            problems.append(f"{b}: 브랜드 이름이 기존 상품 이름과 같음")
        if not re.fullmatch(r"\d{10}", brand["bizRegNo"]):
            problems.append(f"{b}: bizRegNo는 숫자 10자리")
        # backend CompanySignupService.LOGIN_ID와 같은 규칙
        if not re.fullmatch(r"[a-z0-9_]{4,20}", brand["loginId"]):
            problems.append(f"{b}: loginId는 영소문자·숫자·밑줄 4~20자")
        if brand["imageStyle"] not in IMAGE_STYLES:
            problems.append(f"{b}: imageStyle은 A·C 중 하나")
        if not 1 <= len(brand["products"]) <= MAX_PRODUCTS_PER_BRAND:
            problems.append(f"{b}: 상품 수는 1~{MAX_PRODUCTS_PER_BRAND}개")
        if categories:
            mid = categories.get(brand["midCategoryCode"])
            if not mid or mid["depth"] != 2 or mid["name"] != brand["midCategoryName"]:
                problems.append(
                    f"{b}: midCategoryCode·이름이 카테고리(depth 2)와 맞지 않음"
                )

        statuses = defaultdict(int)
        for product in brand["products"]:
            p = product["key"]
            missing = [f for f in PRODUCT_FIELDS if product.get(f) in (None, "", [])]
            if missing:
                problems.append(f"{p}: 빈 칸 {missing}")
                continue
            if not p.startswith(f"{b}-"):
                problems.append(f"{p}: 상품 key는 '{b}-NN' 형식")
            unique("product.key", p, p)
            unique("product.name", compact(product["name"]), p)

            status = product["status"]
            statuses[status] += 1
            if status not in STATUSES:
                problems.append(f"{p}: status는 {sorted(STATUSES)} 중 하나")
            if (status == "rejected") != bool(product.get("rejectReason")):
                problems.append(f"{p}: 반려(rejected)만 rejectReason을 가진다")

            if not isinstance(product["price"], int) or product["price"] < MIN_PRICE:
                problems.append(f"{p}: price는 {MIN_PRICE} 이상 정수")
            parsed = parse_amount(product["unitLabel"])
            if not parsed:
                problems.append(f"{p}: unitLabel 형식 '{product['unitLabel']}'")
            elif parsed[0] != product["totalAmount"]:
                problems.append(
                    f"{p}: totalAmount {product['totalAmount']} ≠ unitLabel 합계 {parsed[0]:g}"
                )

            keywords = product["keywords"]
            if (
                len(keywords) > MAX_KEYWORDS
                or len(set(keywords)) != len(keywords)
                or not all(k.strip() for k in keywords)
            ):
                problems.append(
                    f"{p}: keywords는 빈 값·중복 없이 {MAX_KEYWORDS}개 이하"
                )

            for field in ("name", "keyFeatures", "description"):
                check_text(p, field, product[field], problems)
            for keyword in keywords:
                check_text(p, "keywords", keyword, problems)

            description = product["description"]
            if len(description) > MAX_DESCRIPTION_LENGTH:
                problems.append(
                    f"{p}: description {len(description)}자(최대 {MAX_DESCRIPTION_LENGTH}자)"
                )
            if DIGIT_PATTERN.search(unicodedata.normalize("NFKC", description)):
                problems.append(f"{p}: description에 아라비아 숫자")
            disease = [w for w in DISEASE_WORDS if w in description]
            if disease:
                problems.append(f"{p}: description에 질병 효능 의심 표현 {disease}")
            if brand["name"] in description:
                problems.append(f"{p}: description에 브랜드 이름")

            if categories:
                leaf = categories.get(product["categoryCode"])
                if (
                    not leaf
                    or leaf["depth"] != 3
                    or leaf["name"] != product["categoryName"]
                ):
                    problems.append(
                        f"{p}: categoryCode·이름이 세부 카테고리(depth 3)와 맞지 않음"
                    )
                    continue
                if leaf["parentCode"] != brand["midCategoryCode"]:
                    problems.append(f"{p}: 세부 카테고리가 브랜드 중분류 밖")
                if parsed and parsed[1] != leaf["amountUnit"]:
                    problems.append(
                        f"{p}: 단위 {parsed[1]} ≠ 카테고리 단위 {leaf['amountUnit']}"
                    )

            if existing:
                name_key = compact(product["name"])
                if name_key in existing_compact:
                    problems.append(
                        f"{p}: 기존 상품과 이름이 같음 '{existing_compact[name_key]}'"
                    )
                close = difflib.get_close_matches(
                    name_key, existing_compact, n=1, cutoff=SIMILAR_NAME_RATIO
                )
                if close and close[0] != name_key:
                    notes.append(
                        f"{p}: 기존 상품 이름과 비슷함 '{existing_compact[close[0]]}' (눈으로 확인)"
                    )
                values = per_unit.get(product["categoryCode"], [])
                unit_price = product["price"] * 100 / product["totalAmount"]
                if len(values) < 5:
                    notes.append(
                        f"{p}: 가격 표본 {len(values)}개(5개 미만)라 범위 검사 생략"
                    )
                else:
                    low, high = quantile(values, 0.25), quantile(values, 0.75)
                    mark = "OK" if low <= unit_price <= high else "범위 밖"
                    line = f"{p}: 100{parsed[1] if parsed else 'g'}당 {unit_price:,.0f}원 / 범위 {low:,.0f}~{high:,.0f} {mark}"
                    (notes if mark == "OK" else problems).append(line)

        notes.append(f"{b}: 상태 {dict(statuses)}")
    return problems, notes


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seed", type=Path, default=SEED_FILE)
    parser.add_argument("--existing", type=Path, help="기존 상품 product.csv")
    parser.add_argument("--categories", type=Path, help="category.csv")
    args = parser.parse_args()
    if args.existing and not args.categories:
        parser.error("--existing에는 --categories가 필요하다")

    seed = json.loads(args.seed.read_text(encoding="utf-8"))
    categories = load_categories(args.categories) if args.categories else None
    existing = load_existing(args.existing, categories) if args.existing else None
    problems, notes = check(seed, categories, existing)

    for line in notes:
        print(f"  {line}")
    total = sum(len(b["products"]) for b in seed["brands"])
    print(f"\n브랜드 {len(seed['brands'])}개 · 상품 {total}개 · 문제 {len(problems)}건")
    for line in problems:
        print(f"[문제] {line}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
