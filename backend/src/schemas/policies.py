
from typing import Literal
from pydantic import BaseModel, Field, ConfigDict
from pydantic.alias_generators import to_camel


class UIModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )


class RegionSelection(UIModel):
    kind: Literal["nationwide", "region"] = "nationwide"
    sido_name: str | None = None
    sigungu_name: str | None = None


class AskRequest(UIModel):
    question: str = Field(min_length=1, max_length=300)
    region: RegionSelection = Field(
        default_factory=RegionSelection
    )


class Badge(UIModel):
    label: str
    tone: Literal["warn", "info", "ok"] = "info"


class PolicyItem(UIModel):
    kind: Literal["policy"] = "policy"
    policy_id: str
    title: str
    sido_name: str | None = None
    sigungu_name: str | None = None
    snippet: str = ""
    badges: list[Badge] = Field(default_factory=list)
    themes: list[str] = Field(default_factory=list)
    # 4차(v3)에서만 채운다. applies_to 는 적용 지역 키("시도|시군구") 목록.
    applies_to: list[str] = Field(default_factory=list)
    scope_status: str | None = None
    # 적용 지역이 확인되지 않은 자료가 등록된 시도. 적용 지역이 아니다.
    registered_sido: str | None = None


class GuidelineItem(UIModel):
    kind: Literal["guideline"] = "guideline"
    document_id: str
    document_title: str
    section_title: str | None = None
    page_start: int = 0
    page_end: int = 0
    page_exact: bool = False
    approval: Literal["approved", "pending"] = "pending"
    snippet: str = ""
    badges: list[Badge] = Field(default_factory=list)
    source_url: str | None = None


class ScopeNotice(UIModel):
    reason: Literal[
        "unsupported_region", "preparing_region"
    ]
    message: str


class Fallback(UIModel):
    reason: Literal["no_results", "low_score"]
    message: str


class AskResult(UIModel):
    is_example: bool = False
    question: str
    region: RegionSelection
    scope_notice: ScopeNotice | None = None
    answer: str
    items: list[PolicyItem | GuidelineItem] = Field(
        default_factory=list
    )
    reference_candidates: list[GuidelineItem] = Field(
        default_factory=list
    )
    # 4차(v3): 시도에 등록됐지만 적용 지역이 확인되지 않은 정책. 검색 결과(items)와 섞지 않는 별도 목록.
    region_unverified: list[PolicyItem] = Field(
        default_factory=list
    )
    fallback: Fallback | None = None


class Contact(UIModel):
    label: str
    tel: str


class RelatedForm(UIModel):
    name: str
    url: str


class BenefitRestriction(UIModel):
    """함께 받기·다시 받기 제한 문장 (원문 그대로). field 는 원문 칸 이름, kind 는 중복 불가/받는 사람 제외/감액/기타."""
    field: str
    quote: str
    kind: str


class Highlights(UIModel):
    who: str | None = None
    what: str | None = None
    how: str | None = None


class PolicyDetail(UIModel):
    is_example: bool = False
    policy_id: str
    title: str
    summary: str | None = None
    sido_name: str | None = None
    sigungu_name: str | None = None
    badges: list[Badge] = Field(default_factory=list)
    highlights: Highlights = Field(default_factory=Highlights)
    key_figure: str | None = None
    target_text: str | None = None
    selection_criteria_text: str | None = None
    benefit_text: str | None = None
    application_text: str | None = None
    department: str | None = None
    contacts: list[Contact] = Field(default_factory=list)
    contact_note: str | None = None
    related_forms: list[RelatedForm] = Field(default_factory=list)
    source_url: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    sources: list[GuidelineItem] = Field(default_factory=list)
    reference_candidates: list[GuidelineItem] = Field(
        default_factory=list
    )
    # 4차(v3)에서만 채운다.
    applies_to: list[str] = Field(default_factory=list)
    scope_status: str | None = None
    registered_sido: str | None = None
    # 여러 조각으로 나뉜 본문을 정확히 이어 붙이지 못해 본문 칸을 비운 경우
    body_incomplete: bool = False
    # 4차: 다른 지원과 함께 받기·다시 받기 제한 문장 (LLM 추출 + 원문 대조 통과분, 원문 그대로)
    benefit_restrictions: list[BenefitRestriction] = Field(default_factory=list)
