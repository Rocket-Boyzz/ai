# /// script
# requires-python = ">=3.13"
# dependencies = ["psycopg[binary]>=3.2", "boto3>=1.35", "httpx>=0.28"]
# ///
"""아이디어 상품 시드(products.json)와 대표 이미지(ROC-305)를 DB·S3에 바로 넣는다(ROC-307).

실행(ai 저장소 루트에서. 서버 의존성과 섞이지 않게 스크립트 전용 환경으로 돈다):
    uv run --script seed/idea_products/load.py --images <이미지 폴더> --dry-run      # 넣지 않고 계획만
    uv run --script seed/idea_products/load.py --images <이미지 폴더>                # 적재 + 검사
    uv run --script seed/idea_products/load.py --images <이미지 폴더> --verify-only  # 검사만

설정
    --backend-env  backend .env 경로(기본 ../backend/.env). DB_URL·DB_USERNAME·DB_PASSWORD, S3_BUCKET·S3_REGION·
                   IMAGE_PUBLIC_BASE_URL을 읽는다. 값은 출력하지 않는다.
    --api-base     기업 계정을 만들 backend 주소(기본 http://localhost:8080). 가입 API(POST /api/v1/companies)를 불러
                   비밀번호를 backend와 같은 방식으로 저장한다. 이미 있는 loginId는 건너뛴다.
    SEED_COMPANY_PASSWORD  시드 기업 5곳의 비밀번호(환경변수, 8자 이상). 저장소에 적지 않는다.
    AWS 자격 증명  boto3 기본 순서(환경변수·~/.aws). `aws login`이면 `aws configure export-credentials --format env`로 넘긴다.

넣는 행(상태별, docs/data/idea-product-seed.md 4절)
    listed    productImage · productDraft(approved) · productRevision · productCheck(pass) · productReview(approved) · product(upcoming)
    pending   productImage · productDraft(pending)  · productRevision · productCheck(pass) · productReview(pending)
    rejected  productImage · productDraft(rejected) · productRevision · productCheck(pass) · productReview(rejected, 사유)
    ID는 상품 key로 만든 uuid5라 다시 실행하면 같은 행을 고친다(중복 없음). 이미지는 product-images/{imageId}.png.
    productImage.imageType은 기업이 올린 사진과 같은 'upload'(생성 이미지 타입 'generated'는 ROC-303에서 생긴다).
    운영자 심사 행의 operatorId는 비워 둔다(운영자 계정 없이 넣은 시드).
"""

import argparse
import hashlib
import json
import os
import sys
import uuid
from pathlib import Path

import boto3
import httpx
import psycopg
from botocore.exceptions import ClientError

HERE = Path(__file__).resolve().parent
SEED_FILE = HERE / "products.json"
# 이 스크립트가 만든 행을 알아보는 고정 값. 바꾸면 다시 실행할 때 새 행이 생긴다.
ID_NAMESPACE = uuid.UUID("3b0f6a52-9c4e-4f7d-8a21-5e6d7c8b9a01")
KEY_PREFIX = "product-images/"
DRAFT_STATUS = {"listed": "approved", "pending": "pending", "rejected": "rejected"}


def make_id(kind: str, key: str) -> uuid.UUID:
    return uuid.uuid5(ID_NAMESPACE, f"idea-{kind}:{key}")


def read_env(path: Path) -> dict[str, str]:
    """KEY=VALUE 줄만 읽는다. 같은 키가 여러 번이면 마지막 값."""
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"')
    return values


def db_conninfo(env: dict[str, str]) -> str:
    """jdbc:postgresql://host:port/db → psycopg 접속 문자열."""
    url = env["DB_URL"].removeprefix("jdbc:")
    rest = url.removeprefix("postgresql://")
    hostport, dbname = rest.split("/", 1)
    host, _, port = hostport.partition(":")
    return psycopg.conninfo.make_conninfo(
        host=host,
        port=port or "5432",
        dbname=dbname.split("?")[0],
        user=env["DB_USERNAME"],
        password=env["DB_PASSWORD"],
    )


def load_seed() -> list[dict]:
    seed = json.loads(SEED_FILE.read_text(encoding="utf-8"))
    return seed["brands"]


def ensure_companies(
    conn, brands: list[dict], api_base: str, password: str | None
) -> dict[str, uuid.UUID]:
    ids = {}
    for brand in brands:
        row = conn.execute(
            'select id from company where "loginId" = %s', (brand["loginId"],)
        ).fetchone()
        if not row:
            if not password:
                raise SystemExit(
                    "SEED_COMPANY_PASSWORD가 없어 기업 계정을 만들 수 없습니다"
                )
            response = httpx.post(
                f"{api_base}/api/v1/companies",
                json={
                    "name": brand["name"],
                    "bizRegNo": brand["bizRegNo"],
                    "loginId": brand["loginId"],
                    "password": password,
                    "passwordConfirm": password,
                },
                timeout=30,
            )
            if response.status_code != 201:
                raise SystemExit(
                    f"{brand['loginId']} 가입 실패: {response.status_code} {response.text[:300]}"
                )
            print(f"  기업 계정 생성: {brand['name']} ({brand['loginId']})")
            row = conn.execute(
                'select id from company where "loginId" = %s', (brand["loginId"],)
            ).fetchone()
        ids[brand["key"]] = row[0]
    return ids


def upload_images(s3, bucket: str, brands: list[dict], images: Path) -> None:
    for brand in brands:
        for product in brand["products"]:
            source = images / f"{product['key']}.png"
            key = f"{KEY_PREFIX}{make_id('image', product['key'])}.png"
            try:
                head = s3.head_object(Bucket=bucket, Key=key)
                if head["ContentLength"] == source.stat().st_size:
                    continue
            except ClientError as e:
                if e.response["Error"]["Code"] not in ("404", "NoSuchKey", "NotFound"):
                    raise
            s3.upload_file(
                str(source), bucket, key, ExtraArgs={"ContentType": "image/png"}
            )
            print(f"  업로드: {product['key']} → s3://{bucket}/{key}")


def upsert(
    conn, brands: list[dict], company_ids: dict[str, uuid.UUID], images: Path
) -> None:
    categories = {
        code: (cid, unit)
        for cid, code, unit in conn.execute(
            'select id, "naverCategoryCode", "amountUnit" from category where depth = 3'
        ).fetchall()
    }
    for brand in brands:
        company_id = company_ids[brand["key"]]
        for product in brand["products"]:
            key = product["key"]
            image_id, draft_id = make_id("image", key), make_id("draft", key)
            revision_id, check_id = make_id("revision", key), make_id("check", key)
            review_id, product_id = make_id("review", key), make_id("product", key)
            category_id, amount_unit = categories[product["categoryCode"]]
            status = product["status"]
            source = images / f"{key}.png"

            conn.execute(
                """insert into "productImage" (id, "companyId", "imageType", "storageKey", "mimeType", "byteSize")
                   values (%s, %s, 'upload', %s, 'image/png', %s)
                   on conflict (id) do update set "companyId" = excluded."companyId",
                     "storageKey" = excluded."storageKey", "byteSize" = excluded."byteSize\"""",
                (
                    image_id,
                    company_id,
                    f"{KEY_PREFIX}{image_id}.png",
                    source.stat().st_size,
                ),
            )
            conn.execute(
                """insert into "productDraft" (id, "companyId", "entryPath") values (%s, %s, 'direct')
                   on conflict (id) do update set "companyId" = excluded."companyId", "updatedAt" = now()""",
                (draft_id, company_id),
            )
            conn.execute(
                """insert into "productRevision" (id, "productDraftId", "revisionNo", name, "categoryId", price,
                     "unitLabel", keywords, description, "mainProductImageId", "keyFeatures", "totalAmount", "amountUnit")
                   values (%s, %s, 1, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                   on conflict (id) do update set name = excluded.name, "categoryId" = excluded."categoryId",
                     price = excluded.price, "unitLabel" = excluded."unitLabel", keywords = excluded.keywords,
                     description = excluded.description, "mainProductImageId" = excluded."mainProductImageId",
                     "keyFeatures" = excluded."keyFeatures", "totalAmount" = excluded."totalAmount",
                     "amountUnit" = excluded."amountUnit\"""",
                (
                    revision_id,
                    draft_id,
                    product["name"],
                    category_id,
                    product["price"],
                    product["unitLabel"],
                    product["keywords"],
                    product["description"],
                    image_id,
                    product["keyFeatures"],
                    product["totalAmount"],
                    amount_unit,
                ),
            )
            conn.execute(
                """insert into "productCheck" (id, "productRevisionId", result, hits) values (%s, %s, 'pass', '[]')
                   on conflict (id) do update set result = 'pass', hits = '[]'""",
                (check_id, revision_id),
            )
            review_status = DRAFT_STATUS[status]
            conn.execute(
                """insert into "productReview" (id, "productDraftId", "productRevisionId", status, reason, "reviewedAt")
                   values (%s, %s, %s, %s, %s, case when %s::text = 'pending' then null else now() end)
                   on conflict (id) do update set status = excluded.status, reason = excluded.reason,
                     "reviewedAt" = case when excluded.status = 'pending' then null
                                         else coalesce("productReview"."reviewedAt", now()) end""",
                (
                    review_id,
                    draft_id,
                    revision_id,
                    review_status,
                    product.get("rejectReason"),
                    review_status,
                ),
            )
            if status == "listed":
                conn.execute(
                    """insert into product (id, "productType", "categoryId", "companyId", name, price, "unitLabel",
                         description, keywords, "mainProductImageId", "publishedProductRevisionId", status,
                         "totalAmount", "amountUnit")
                       values (%s, 'upcoming', %s, %s, %s, %s, %s, %s, %s, %s, %s, 'listed', %s, %s)
                       on conflict (id) do update set "categoryId" = excluded."categoryId", name = excluded.name,
                         price = excluded.price, "unitLabel" = excluded."unitLabel", description = excluded.description,
                         keywords = excluded.keywords, "mainProductImageId" = excluded."mainProductImageId",
                         "publishedProductRevisionId" = excluded."publishedProductRevisionId",
                         "totalAmount" = excluded."totalAmount", "amountUnit" = excluded."amountUnit",
                         "updatedAt" = now()""",
                    (
                        product_id,
                        category_id,
                        company_id,
                        product["name"],
                        product["price"],
                        product["unitLabel"],
                        product["description"],
                        product["keywords"],
                        image_id,
                        revision_id,
                        product["totalAmount"],
                        amount_unit,
                    ),
                )
            else:
                # 상태를 진열에서 바꿔 다시 넣는 경우: 등록 건 연결을 먼저 끊고 진열 행을 지운다.
                conn.execute(
                    'update "productDraft" set "productId" = null where id = %s',
                    (draft_id,),
                )
                conn.execute("delete from product where id = %s", (product_id,))
            conn.execute(
                """update "productDraft" set status = %s, "latestProductRevisionId" = %s, "productId" = %s,
                     "updatedAt" = now() where id = %s""",
                (
                    review_status,
                    revision_id,
                    product_id if status == "listed" else None,
                    draft_id,
                ),
            )


def verify(conn, brands: list[dict], env: dict[str, str], s3) -> list[str]:
    problems = []
    keys = [p["key"] for b in brands for p in b["products"]]
    expected = {p["key"]: p for b in brands for p in b["products"]}
    for key in keys:
        p = expected[key]
        draft = conn.execute(
            'select status, "latestProductRevisionId", "productId" from "productDraft" where id = %s',
            (make_id("draft", key),),
        ).fetchone()
        if not draft:
            problems.append(f"{key}: 등록 건 없음")
            continue
        status, latest, product_id = draft
        if status != DRAFT_STATUS[p["status"]] or latest != make_id("revision", key):
            problems.append(f"{key}: 등록 건 상태·수정본 불일치 ({status})")
        reviews = conn.execute(
            'select status, reason from "productReview" where "productDraftId" = %s',
            (make_id("draft", key),),
        ).fetchall()
        if [r[0] for r in reviews] != [DRAFT_STATUS[p["status"]]]:
            problems.append(f"{key}: 심사 행 {reviews}")
        if p["status"] == "rejected" and not (reviews and reviews[0][1]):
            problems.append(f"{key}: 반려 사유 없음")
        checks = conn.execute(
            'select result from "productCheck" where "productRevisionId" = %s',
            (make_id("revision", key),),
        ).fetchall()
        if checks != [("pass",)]:
            problems.append(f"{key}: 문구 검사 행 {checks}")
        listed = conn.execute(
            'select status, "publishedProductRevisionId", "productType" from product where id = %s',
            (make_id("product", key),),
        ).fetchone()
        if p["status"] == "listed":
            if listed != (
                "listed",
                make_id("revision", key),
                "upcoming",
            ) or product_id != make_id("product", key):
                problems.append(f"{key}: 진열 상품 불일치 {listed}")
        elif listed or product_id:
            problems.append(f"{key}: 진열되면 안 되는데 진열 행이 있음")
        storage_key = f"{KEY_PREFIX}{make_id('image', key)}.png"
        try:
            s3.head_object(Bucket=env["S3_BUCKET"], Key=storage_key)
        except ClientError:
            problems.append(f"{key}: S3에 이미지 없음 ({storage_key})")
        public = f"{env['IMAGE_PUBLIC_BASE_URL'].rstrip('/')}/{storage_key}"
        response = httpx.head(public, timeout=30)
        if response.status_code != 200:
            problems.append(f"{key}: 공개 주소 {response.status_code} ({public})")
    overlap = conn.execute(
        """select u.name from product u join product e on e.name = u.name
           where u."productType" = 'upcoming' and e."productType" = 'existing'"""
    ).fetchall()
    if overlap:
        problems.append(f"기존 상품과 이름이 같은 진열 상품: {overlap}")
    counts = conn.execute(
        """select d.status, count(*) from "productDraft" d join company c on c.id = d."companyId"
           where c."loginId" = any(%s) group by d.status order by 1""",
        ([b["loginId"] for b in brands],),
    ).fetchall()
    print(f"  시드 기업 등록 건: {dict(counts)}")
    print(f"  행 지문: {fingerprint(conn, brands)}")
    return problems


# 시간 칸(createdAt·updatedAt·listedAt·submittedAt·reviewedAt·checkedAt)을 뺀 시드 행. 두 번 넣은 결과가 같은지 비교한다.
FINGERPRINT_QUERIES = (
    """select c."loginId", c.name, c."bizRegNo", c.status from company c
       where c."loginId" = any(%(logins)s) order by 1""",
    """select i.id, c."loginId", i."imageType", i."storageKey", i."mimeType", i."byteSize"
       from "productImage" i join company c on c.id = i."companyId" where c."loginId" = any(%(logins)s) order by 1""",
    """select d.id, c."loginId", d."entryPath", d.status, d."latestProductRevisionId", d."productId"
       from "productDraft" d join company c on c.id = d."companyId" where c."loginId" = any(%(logins)s) order by 1""",
    """select r.id, r."productDraftId", r."revisionNo", r.name, r."categoryId", r.price, r."unitLabel", r.keywords,
              r.description, r."mainProductImageId", r."keyFeatures", r."totalAmount", r."amountUnit"
       from "productRevision" r join "productDraft" d on d.id = r."productDraftId"
       join company c on c.id = d."companyId" where c."loginId" = any(%(logins)s) order by 1""",
    """select k.id, k."productRevisionId", k.result, k.hits::text
       from "productCheck" k join "productRevision" r on r.id = k."productRevisionId"
       join "productDraft" d on d.id = r."productDraftId" join company c on c.id = d."companyId"
       where c."loginId" = any(%(logins)s) order by 1""",
    """select v.id, v."productDraftId", v."productRevisionId", v.status, v.reason, v."operatorId",
              v."reviewedAt" is null
       from "productReview" v join "productDraft" d on d.id = v."productDraftId"
       join company c on c.id = d."companyId" where c."loginId" = any(%(logins)s) order by 1""",
    """select p.id, c."loginId", p."productType", p."categoryId", p.name, p.price, p."unitLabel", p.description,
              p.keywords, p."mainProductImageId", p."publishedProductRevisionId", p.status, p."totalAmount",
              p."amountUnit"
       from product p join company c on c.id = p."companyId" where c."loginId" = any(%(logins)s) order by 1""",
)


def fingerprint(conn, brands: list[dict]) -> str:
    logins = [b["loginId"] for b in brands]
    digest = hashlib.sha256()
    for query in FINGERPRINT_QUERIES:
        for row in conn.execute(query, {"logins": logins}).fetchall():
            digest.update(repr(row).encode("utf-8"))
    return digest.hexdigest()[:16]


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--images", type=Path, required=True, help="ROC-305 이미지 폴더(<상품 key>.png)"
    )
    parser.add_argument(
        "--backend-env", type=Path, default=HERE.parents[2] / "backend" / ".env"
    )
    parser.add_argument("--api-base", default="http://localhost:8080")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="파일·설정만 확인하고 아무것도 쓰지 않는다",
    )
    parser.add_argument(
        "--verify-only", action="store_true", help="넣지 않고 검사만 한다"
    )
    args = parser.parse_args()

    brands = load_seed()
    missing = [
        p["key"]
        for b in brands
        for p in b["products"]
        if not (args.images / f"{p['key']}.png").exists()
    ]
    if missing:
        raise SystemExit(f"이미지가 없는 상품: {missing}")
    env = read_env(args.backend_env)
    for name in (
        "DB_URL",
        "DB_USERNAME",
        "DB_PASSWORD",
        "S3_BUCKET",
        "S3_REGION",
        "IMAGE_PUBLIC_BASE_URL",
    ):
        if not env.get(name):
            raise SystemExit(f"{args.backend_env}에 {name}이 없습니다")
    total = sum(len(b["products"]) for b in brands)
    print(
        f"시드: 기업 {len(brands)} · 상품 {total} · DB {env['DB_URL'].split('/')[-2]} · 버킷 {env['S3_BUCKET']}"
    )
    if args.dry_run:
        print("dry-run: 쓰지 않고 끝냅니다")
        return 0

    s3 = boto3.client("s3", region_name=env["S3_REGION"])
    with psycopg.connect(db_conninfo(env)) as conn:
        if not args.verify_only:
            company_ids = ensure_companies(
                conn, brands, args.api_base, os.environ.get("SEED_COMPANY_PASSWORD")
            )
            upload_images(s3, env["S3_BUCKET"], brands, args.images)
            with conn.transaction():
                upsert(conn, brands, company_ids, args.images)
            print("  DB 적재 완료")
        problems = verify(conn, brands, env, s3)
    for line in problems:
        print(f"[문제] {line}")
    print(f"검사: 문제 {len(problems)}건")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
