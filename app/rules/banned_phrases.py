"""인사이트 금지 표현 목록 읽기. 검사(validate_insight)와 프롬프트(agents/insight)가 같은 함수를 쓴다(ADR 2026-11-02 결정 4)."""

from pathlib import Path

BANNED_PHRASES_FILE = Path(__file__).resolve().parent / "insight_banned_phrases.txt"


def load_banned_phrases() -> dict[str, list[str]]:
    """'종류 → 표현 목록'. 표현 앞의 가장 가까운 '#' 줄이 종류 이름이다. 표현이 없는 주석은 종류로 남지 않는다."""
    kinds: dict[str, list[str]] = {}
    kind = "기타"
    for line in BANNED_PHRASES_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("#"):
            kind = line.lstrip("#").strip()
        else:
            kinds.setdefault(kind, []).append(line)
    return kinds


def all_banned_phrases() -> list[str]:
    return [phrase for phrases in load_banned_phrases().values() for phrase in phrases]


def banned_phrases_for_prompt() -> str:
    """프롬프트에 넣을 목록. 종류마다 한 줄."""
    return "\n".join(
        f"  - {kind}: " + ", ".join(f'"{p}"' for p in phrases)
        for kind, phrases in load_banned_phrases().items()
    )
