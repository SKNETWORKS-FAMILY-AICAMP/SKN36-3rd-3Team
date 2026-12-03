from uuid import UUID
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class ChatRegion(BaseModel):
    kind: Literal["nationwide", "region"] = "nationwide"
    sido_name: str | None = Field(default=None, max_length=30)
    sigungu_name: str | None = Field(default=None, max_length=30)

    @model_validator(mode="after")
    def validate_location(self):
        if self.kind == "region" and not (self.sido_name or "").strip():
            raise ValueError("지역 선택 시 sido_name은 필수입니다.")
        if self.kind == "nationwide" and (self.sido_name or self.sigungu_name):
            raise ValueError("전국 선택에는 sido_name/sigungu_name을 입력하지 마세요.")
        return self


class ChatProfile(BaseModel):
    """'우리 집 정보' (사용자가 미리 입력, 모두 선택). 검색·판정에는 쓰지 않고 의도 확인·답변의 조건 설명에만 쓴다.
    서버는 이 값을 따로 저장하지 않는다(다만 이 값을 참고한 답변 글은 대화 기록에 남을 수 있음)."""
    model_config = {"extra": "forbid"}
    household: Literal["alone", "elderly_couple", "with_family", "with_grandchild"] | None = None
    household_size: int | None = Field(default=None, ge=1, le=10)
    birth_year: int | None = Field(default=None, ge=1900, le=2100)
    income_statuses: list[Literal["basic_livelihood", "near_poverty", "basic_pension", "none", "unknown"]] = Field(default_factory=list, max_length=5)

    @model_validator(mode="after")
    def no_contradictions(self):
        import datetime as _dt
        if self.birth_year is not None and self.birth_year > _dt.date.today().year:
            raise ValueError("출생연도는 올해까지입니다.")
        if self.household == "alone" and self.household_size not in (None, 1):
            raise ValueError("혼자 사는 경우 함께 사는 사람 수는 1명입니다.")
        if self.household == "elderly_couple" and self.household_size not in (None, 2):
            raise ValueError("노인 부부만 사는 경우 함께 사는 사람 수는 2명입니다.")
        if self.household in ("with_family", "with_grandchild") and self.household_size == 1:
            raise ValueError("함께 사는 가족이 있으면 1명일 수 없습니다.")
        statuses = set(self.income_statuses)
        if len(statuses) != len(self.income_statuses):
            raise ValueError("수급 상태가 겹칩니다.")
        if statuses & {"none", "unknown"} and len(statuses) > 1:
            raise ValueError("'해당 없음'·'모름'은 다른 수급 상태와 함께 고를 수 없습니다.")
        return self


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000, description="사용자 질문")
    session_id: UUID | None = Field(default=None, description="이전 대화를 이어갈 때 사용하는 세션 ID")
    region: ChatRegion | None = Field(default=None, description="선택 지역. 생략하면 기존 전국 검색과 동일")
    # 4차: 앞 응답에서 받은 대화별 확정 지역 기록을 그대로 돌려보낸다. 서버가 다시 검사하므로 형식이 틀리면 쓰지 않을 뿐 오류로 막지 않는다.
    conversation_region: dict[str, Any] | None = Field(default=None, description="앞 응답의 conversation_region 그대로")
    use_saved_profile: bool = Field(default=True, description="False skips stored profile lookup")
    profile: ChatProfile | None = Field(default=None, description="Deprecated: ignored; profile is retrieved from Django session", deprecated=True)

    @field_validator("conversation_region", mode="before")
    @classmethod
    def drop_unusable_record(cls, value: Any) -> Any:
        if value is None:
            return None
        if not isinstance(value, dict) or len(value) > 10 or len(str(value)) > 600:
            return None   # 쓸 수 없는 기록은 '기록 없음'으로 본다 (서버가 상황에 따라 지역을 다시 묻는다)
        return value


class ChatResponse(BaseModel):
    session_id: UUID
    answer: str
    sources: list[dict[str, Any]] = Field(default_factory=list)
    safety_status: str = "normal"
    answer_status: str
    choices: list[Any] = Field(default_factory=list)
    # 4차(v3): 시도에 등록됐지만 적용 지역이 확인되지 않은 정책. 답변 근거가 아닌 별도 목록.
    region_unverified: list[dict[str, Any]] = Field(default_factory=list)
    # 4차(v3): 신청 정보 장부(Neo4j) 사용 여부. ok / incomplete / unavailable(부분 응답) / disabled, 3차는 None.
    graph_status: str | None = None
    # 지역 선택 없이 답했을 때(최종 검색 지역 none) True. 화면은 '지역 고르기' 버튼을 보여 준다.
    region_hint: bool = False
    # 답변이 '우리 집 정보'를 참고했으면 True (다른 사람 이야기·정보 없음이면 False)
    profile_used: bool = False
    profile_status: Literal["loaded", "not_found", "disabled", "unavailable", "skipped_safety"] | None = None
    # 대화별 확정 지역 처리. keep(그대로) / set(바꿈) / clear(따로 고른 지역 없음). 기억 기능이 꺼진 경로는 None.
    # (3차 검색 모드에서도 값은 오지만 지역을 바꾸지 않으므로 늘 '따로 고른 지역 없음'이다.)
    conversation_region_action: Literal["keep", "set", "clear"] | None = None
    # set/clear 일 때 화면이 다음 요청에 돌려보낼 기록. keep 이면 화면은 갖고 있던 기록을 그대로 둔다.
    conversation_region: dict[str, Any] | None = None
