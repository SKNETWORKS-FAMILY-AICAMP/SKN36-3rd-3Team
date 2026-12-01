"""'우리 집 정보'(사용자가 미리 입력한 가구 정보)를 의도 확인·답변 단계에 넘기는 규칙 (2026-11-29 사용자 요청).

- **검색과 근거 판정에는 쓰지 않는다.** 검색어에 가구 정보를 붙이면 질문의 핵심이 흐려져 결과가 나빠졌다
  (scripts/eval_household_profile.py: 35문항 1등 정답 30 → 27).
- **의도 확인 단계에도 넘기지 않는다**: 의도 확인 LLM 이 검색어를 만들기 때문에, 거기에 가구 정보를 주면 검색어가 바뀔 수 있다(Codex 검토).
  이미 아는 사실을 다시 묻지 않는 일은 답변 단계 지시로 한다.
- 누구 이야기인지 먼저 본다: 다른 사람(엄마·남편 등) 이야기면 쓰지 않고, 본인 이야기가 분명하면 쓰고,
  알 수 없으면 '본인 기준이라면…'처럼 조건부로만 쓴다.
- 받을 수 있다/없다를 판정하지 않는다. 함께 사는 인원은 정책의 '가구원 수 기준'과 같다고 단정하지 않는다.
"""
from __future__ import annotations

import datetime as _dt
import re
from typing import Any

SELF, OTHER, UNSPECIFIED = "self", "other", "unspecified"

_OTHER_PERSON = re.compile(
    r"엄마|어머니|어머님|아버지|아버님|아빠|부모|할머니|할아버지|남편|아내|배우자|집사람|영감|와이프|딸|아들|손주|손자|손녀|"
    r"며느리|사위|친구|이웃|동생|형님|오빠|언니|누나|시어머니|장모|장인|삼촌|이모|고모")
# 본인 이야기를 뜻하는 말. 앞뒤가 다른 한글 글자로 이어지면 다른 낱말이다('제도', '전세', '난방'은 본인 말 아님).
# 한 글자 '전'·'난'은 '전세·전기·난방'과 헷갈려 쓰지 않는다.
_SELF_WORDS = re.compile(r"(?<![가-힣])(?:나는|나도|내가|저는|저도|제가)(?![가-힣])|(?<![가-힣])(?:우리\s*집|혼자\s*(?:사는|살아|살고))")
_LOOKBACK_USER_TURNS = 4   # 지역 답변·짧은 후속 질문이 끼어도 앞의 '어머니 이야기' 문맥을 놓치지 않게

HOUSEHOLD_KO = {"alone": "혼자 삶", "elderly_couple": "노인 부부만 삶", "with_family": "가족과 함께 삶",
                "with_grandchild": "손주와 함께 삶"}   # 정책의 조손가정 요건 충족을 뜻하지 않으므로 '조손'으로 바꾸지 않는다
INCOME_KO = {"basic_livelihood": "기초생활수급자", "near_poverty": "차상위계층", "basic_pension": "기초연금 받음",
             "none": "해당 없음", "unknown": "모름"}


def profile_scope(question: str, history: list[dict] | None = None) -> str:
    """이번 질문이 누구 이야기인가. 다른 사람 말이 있으면 other, 본인 말이 있으면 self, 둘 다 없으면 unspecified.

    지금 질문에 아무 말도 없으면 직전 사용자 말을 본다 ("엄마가 혼자 사세요" → "그럼 신청은?" 은 계속 어머니 이야기).
    """
    q = str(question or "")
    if _OTHER_PERSON.search(q):
        return OTHER
    if _SELF_WORDS.search(q):
        return SELF
    seen = 0
    for turn in reversed(history or []):
        if not (isinstance(turn, dict) and turn.get("role") == "user"):
            continue
        prev = str(turn.get("content") or turn.get("text") or "")
        if _OTHER_PERSON.search(prev):
            return OTHER
        if _SELF_WORDS.search(prev):
            return SELF
        seen += 1
        if seen >= _LOOKBACK_USER_TURNS:
            break
    return UNSPECIFIED


def profile_facts(profile: dict[str, Any] | None, today: _dt.date | None = None) -> list[str]:
    """저장된 정보를 쉬운 문장 목록으로. 비어 있으면 빈 목록."""
    if not isinstance(profile, dict):
        return []
    year = (today or _dt.date.today()).year
    facts = []
    if profile.get("household") in HOUSEHOLD_KO:
        facts.append(f"함께 사는 형태: {HOUSEHOLD_KO[profile['household']]}")
    size = profile.get("household_size")
    if isinstance(size, int) and not isinstance(size, bool) and 1 <= size <= 10:
        facts.append(f"함께 사는 사람 수(본인 포함): {size}명 — 정책의 '가구원 수' 기준(주민등록·건강보험 등)과 다를 수 있음")
    birth = profile.get("birth_year")
    if isinstance(birth, int) and not isinstance(birth, bool) and 1900 <= birth <= year:
        facts.append(f"출생연도: {birth}년 (올해 기준 약 {year - birth}세, 만 나이는 생일에 따라 1살 적을 수 있음)")
    statuses = [INCOME_KO[s] for s in profile.get("income_statuses") or [] if s in INCOME_KO]
    if statuses:
        facts.append(f"수급 상태: {', '.join(statuses)}")
    return facts


def answer_profile_guidance(profile: dict[str, Any] | None, scope: str) -> str | None:
    """답변 단계: 찾은 문서의 조건을 설명할 때만 쓴다. 다른 사람 이야기면 넘기지 않는다."""
    facts = profile_facts(profile)
    if not facts or scope == OTHER:
        return None
    lead = ("사용자가 저장한 '우리 집 정보'입니다(본인 이야기)." if scope == SELF else
            "사용자가 저장한 '우리 집 정보'입니다. 질문이 본인 이야기인지 분명하지 않으니 '본인 기준이라면'처럼 조건부로만 쓰세요.")
    return (
        f"{lead} " + " / ".join(facts) + ". "
        "documents 에 그 사실과 관련된 조건(예: 독거노인, 65세 이상, 기초생활수급자, 기준중위소득·가구원 수)이 **실제로 적혀 있을 때만** "
        "'저장하신 정보로는 ○○ 조건과 관련이 있어요'처럼 연결하세요. 받을 수 있다고 단정하지 말고, 나머지 조건(소득·재산·거주 등)은 확인이 필요하다고 하세요. "
        "함께 사는 사람 수를 정책의 '○인 가구 기준'이라고 단정하거나 금액을 계산하지 마세요(가구원 수는 기관 기준으로 따로 정해질 수 있음). "
        "문서에 관련 조건이 없으면 이 정보를 언급하지 마세요. 질문에서 새로 말한 사실이 저장된 정보보다 우선입니다. "
        "저장된 사실(함께 사는 형태·사람 수·나이·수급 상태)은 다시 묻지 마세요. "
        "질문한 제도를 이미 받고 있다고 저장돼 있으면(예: 기초연금을 묻는데 '기초연금 받음'이 저장됨) 먼저 "
        "'저장하신 정보에는 이미 ○○를 받고 계신다고 되어 있어요'라고 알리고, 그다음에 제도 설명을 이어 가세요."
    )
