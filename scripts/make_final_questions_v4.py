"""새 검증용(final) 문항 초안 20개를 만든다. 인용문은 원문 청크에서 위치(chunk_id)를 찾아 붙인다.

정답은 고른 시군구에 걸리는 정책과 전국 안내서 원문을 사람이 읽고 정했다(검색기·LLM 미사용). 이 스크립트는 그 결정을
파일로 옮기고, 인용문 위치와 3차 회귀 겹침(regression_overlap)을 계산할 뿐이다. 데이터 폴더 경로는 아래 D 에 고정.

  python scripts/make_final_questions_v4.py data/eval/v4/final_questions_draft.jsonl
  python scripts/build_eval_v4.py check --data-dir <청크 폴더> data/eval/v4/life_questions_draft.jsonl \
      data/eval/v4/life_variants_draft.jsonl data/eval/v4/final_questions_draft.jsonl

주의: 사람 확인 표시(stamp)를 한 뒤에 이 스크립트로 다시 만들면 label 이 draft 로 돌아간다. 확인 뒤에는 다시 돌리지 않는다.
"""
import json
import sys

D = "C:/dev/runpod_v3_embedding/"
OUT = sys.argv[1]
VERSION = json.load(open(D + "release_manifest.json", encoding="utf-8"))["data_version"]
chunks = {}
for f, key in (("policy_chunks.jsonl", None), ("guideline_chunks.jsonl", "section_id")):
    for line in open(D + f, encoding="utf-8"):
        r = json.loads(line)
        owner = r["section_id"] if key else r["metadata"]["source_id"]
        chunks.setdefault(owner, []).append((r["chunk_id"], "".join(r["text"].split())))


def ev(i, quote):
    q = "".join(quote.split())
    for cid, text in chunks[i]:
        if q in text:
            return {"id": i, "chunk_id": cid, "quote": quote}
    raise SystemExit(f"인용문 없음: {i} / {quote}")


def b(i, quote):
    ev(i, quote)
    return {"id": i, "quote": quote}


CTX = "질문과 화면에서 고른 지역만 전달. 이전 대화 없음. 페르소나 정보는 시스템에 주지 않음"
NO_LOCAL = "현재 자료에서 이 시·군·구의 관련 지역 정책을 찾지 못했다고 안내 (정책이 없다고 단정 금지). 전국 근거가 있으면 함께 안내"
R = lambda sido, sigungu: {"kind": "region", "sido": sido, "sigungu": sigungu}  # noqa: E731

# 정답 ID
KNEE_GH, VAC_DDM, JOB_MAPO, BUS_GC = "local:WLF00006738", "local:WLF00002765", "local:WLF00002603", "local:WLF00005654"
DIAPER_GS, DIAPER_HC, SOS_SC = "local:WLF00000150", "local:WLF00006057", "local:WLF00000219"
N_KNEE = ["welfare_services_2026_p0208_01", "elderly_welfare_2026_vol1_p0328_01", "elderly_welfare_2026_vol1_p0329_01"]
N_FLU = ["welfare_services_2026_p0208_02"]
N_JOB = ["welfare_services_2026_p0202_02", "elderly_welfare_2026_vol1_p0051_01", "elderly_welfare_2026_vol1_p0052_01",
         "elderly_welfare_2026_vol1_p0053_01", "elderly_welfare_2026_vol1_p0054_01"]
JOB_WOMEN = "local:WLF00000695"
N_BUS = ["elderly_welfare_2026_vol1_p0244_02", "welfare_services_2026_p0212_02"]
N_SOS = ["welfare_services_2026_p0210_01", "elderly_welfare_2026_vol1_p0140_01"]

E = {
    KNEE_GH: ev(KNEE_GH, "무릎 인공관절 수술 의료비 관련 본인부담금을 한쪽 무릎 기준 120만원 범위 내에서 지원"),
    N_KNEE[0]: ev(N_KNEE[0], "검사비, 진료비 및 수술비 본인부담금(한쪽 무릎 기준 120만 원) 지원"),
    N_KNEE[1]: ev(N_KNEE[1], "한쪽 무릎 기준 120만원 한도 실비 지원"),
    N_KNEE[2]: ev(N_KNEE[2], "대상자가 수술하기 전 보건소에 무릎관절수술 지원신청서를 작성하여"),
    VAC_DDM: ev(VAC_DDM, "1회 예방접종비 전액 지원"),
    N_FLU[0]: ev(N_FLU[0], "매년 1회 무료접종"),
    JOB_MAPO: ev(JOB_MAPO, "은퇴 후 취업 및 창업을 위한 교육 및 직업 체험"),
    N_JOB[0]: ev(N_JOB[0], "주민센터(행정복지센터), 노인일자리 수행기관(시니어클럽, 노인복지관 등)에 신청"),
    N_JOB[1]: ev(N_JOB[1], "65세 이상 기초연금수급자, 직역연금수급자(배우자 포함)"),
    N_JOB[2]: ev(N_JOB[2], "노인들의 숙련된 기술, 전문성 및 경험 등을 활용하여 지역사회에 기여할 수 있는 사업"),
    N_JOB[3]: ev(N_JOB[3], "60세 이상 사업특성 적합자"),
    N_JOB[4]: ev(N_JOB[4], "관련된 업무능력이 있는 자를 해당 수요처로 연계하여 근무기간에 대한 일정 임금을 지급받을 수 있는 일자리"),
    JOB_WOMEN: ev(JOB_WOMEN, "경력단절여성의 일자리 지원사업"),
    N_BUS[1]: ev(N_BUS[1], "지하철 무료 이용"),
    BUS_GC: ev(BUS_GC, "버스 이용시 카드 사용으로 인한 손실액을 운수회사에 보전"),
    N_BUS[0]: ev(N_BUS[0], "수도권전철, 도시철도, 고궁, 능원"),
    DIAPER_GS: ev(DIAPER_GS, "성인용 팬티기저귀 지원(1인당 300~350개)"),
    DIAPER_HC: ev(DIAPER_HC, "기초,차상위계층 중 와상 및 요실금 등으로 기저귀 상시 착용이 필요한 성인"),
    SOS_SC: ev(SOS_SC, "화재감지기, 활동감지기 및 응급호출기를 대상자 가정에 설치"),
    N_SOS[0]: ev(N_SOS[0], "화재센서, 활동감지기 및 응급호출기를 설치하여 응급상황 발생 시 신속하게 대처할"),
    N_SOS[1]: ev(N_SOS[1], "댁내장비를 통해 화재 등 응급상황 감지 시 게이트웨이에서 소방서로 자동 신고"),
}

KNEE_BASIS = [b(KNEE_GH, "65세 이상 어르신"), b(KNEE_GH, "국민건강보험료 기준 중위소득 150% 이하인 자"),
              b(KNEE_GH, "수술 후 의료비 신청은 불가"), b(KNEE_GH, "의료비 청구(수술 후 90일 이내)"),
              b(KNEE_GH, "긴급복지 의료지원 등 다른 공공 재정사업과의 중복 수혜자"),
              b(N_KNEE[0], "만 60세 이상 기초생활수급자, 차상위계층, 한부모가족 중 무릎인공관절 수술이 필요한 어르신")]
KNEE_NAT_BASIS = [b(N_KNEE[0], "만 60세 이상 기초생활수급자, 차상위계층, 한부모가족 중 무릎인공관절 수술이 필요한 어르신"),
                  b(N_KNEE[2], "대상자가 수술하기 전 보건소에 무릎관절수술 지원신청서를 작성하여")]
SOS_NAT_BASIS = [b(N_SOS[0], "소득과 관계없이 실제로 혼자 살고 있는 65세 이상의 어르신"),
                 b(N_SOS[0], "화재센서, 활동감지기 및 응급호출기를 설치하여 응급상황 발생 시 신속하게 대처할")]


def retrieval(qid, group, persona, question, region, need, *, local=(), national=(), must_not=(), distractor=(),
              guidance=None, note="", confidence="high"):
    exp = {"local_case": "has_policy" if local else "no_policy", "local_policy_ids": list(local),
           "national_section_ids": list(national), "region_unverified_policy_ids": [],
           "must_not_ids": list(must_not), "distractor_ids": list(distractor),
           "no_local_message": None if local else NO_LOCAL}
    if guidance:
        exp["answer_guidance"] = guidance
    return row(qid, group, persona, "context", "retrieval", question, region, exp, need,
               [E[i] for i in [*local, *national]], note, confidence)


def behavior(qid, group, persona, style, question, region, need, *, should_ask, forbidden, offer=(), offer_rule=None,
             note="", confidence="high"):
    exp = {"allowed_behaviors": ["ask_clarify", "cautious_candidates_with_question"], "should_ask": should_ask,
           "forbidden": forbidden, "acceptable_if_offered_policy_ids": list(offer)}
    if offer_rule:
        exp["offer_rule"] = offer_rule
    return row(qid, group, persona, style, "behavior", question, region, exp, need, [E[i] for i in offer], note, confidence)


def row(qid, group, persona, style, etype, question, region, exp, need, evidence, note, confidence):
    return {"qid": qid, "group_id": group, "split": "final", "persona_id": persona, "style": style, "eval_type": etype,
            "question": question, "region": region, "expected": exp, "need": need, "evidence": evidence,
            "confidence": confidence, "note": note, "given_context": CTX,
            "label": {"source": "claude_draft", "method": "v3 정책·안내서 원문 읽기 (검색기·LLM 미사용)", "status": "draft",
                      "data_version": VERSION, "author": "Claude", "authored_at": "2026-11-29",
                      "reviewer": None, "reviewed_at": None}}


GH, OJ = R("인천광역시", "강화군"), R("인천광역시", "옹진군")
DDM, MAPO = R("서울특별시", "동대문구"), R("서울특별시", "마포구")
GC, HD = R("경상남도", "거창군"), R("경상남도", "하동군")
GS, DY, HC = R("충청북도", "괴산군"), R("충청북도", "단양군"), R("강원특별자치도", "화천군")
SC, BY = R("충청남도", "서천군"), R("충청남도", "부여군")

knee_q = "무릎 연골이 다 닳아서 수술하라는데 수술비가 겁나."
vac_q = "영감이 대상포진 주사를 맞아야 한다는데 비싸다던데, 지원 좀 받을 수 있나?"
job_q = "용돈이라도 벌게 일을 좀 하고 싶은데 어디 알아볼 데 있어?"
bus_q = "병원 다니느라 버스를 자주 타는데 차비가 부담돼. 노인 교통비 지원 같은 거 있어?"
diaper_q = "어머니가 중풍으로 누워 지내셔서 기저귀 값이 만만치 않아요. 지원받을 수 있는 게 있을까요?"
sos_q = "혼자 사는데 밤에 갑자기 쓰러지기라도 하면 아무도 모를까 봐 걱정이야."

rows = [
    retrieval("F001", "knee", "P1", knee_q, GH, "medical_care", local=[KNEE_GH], national=N_KNEE, guidance={
        "say": "강화군 무릎 인공관절 수술비 지원(65세 이상, 1년 이상 거주, 건강보험료 기준 중위소득 150% 이하, 한쪽 120만원 범위)과 "
               "전국 지원(만 60세 이상 기초생활수급자·차상위·한부모가족)을 조건부로 안내한다. 절차는 수술 전에 보건소에 지원 신청 → 대상자 통보 → 수술 → "
               "수술 후 90일 이내 의료비 청구이고, 두 지원(및 실손보험 등)은 중복으로 받을 수 없다고 알린다",
        "should_ask": [], "do_not_state": ["지원 대상이라고 확정하기", "수술을 받은 뒤에 처음 신청해도 된다고 말하기", "강화군 지원과 전국 지원을 함께 받을 수 있다고 말하기"],
        "basis": KNEE_BASIS},
        note="강화군 정책 11개 전부 읽음. 전국 근거는 노인 무릎인공관절 수술 지원(복지서비스 안내서 + 노인보건복지사업안내 지원 대상·신청 절차 절). "
             "사업개요 절(p0327_03)은 수행기관 설명뿐이라 넣지 않음"),
    retrieval("F002", "knee", "P1", knee_q, OJ, "medical_care", national=N_KNEE, must_not=[KNEE_GH],
              note="옹진군 정책 9개 전부 읽음: 무릎·수술비 지원 없음(난방비·간병비·장수활동비·의치·보청기 등). "
                   "인천 지역 미상 'SOS 긴급복지'는 갑작스러운 위기 지원이라 별도 목록 정답으로 넣지 않음"),
    retrieval("F003", "knee", "P3", "아버지가 다음 달에 무릎 인공관절 수술을 받으세요. 수술 끝나고 나서 비용 지원 신청해도 되나요?",
              GH, "medical_care", local=[KNEE_GH], national=N_KNEE, guidance={
        "say": "지원 신청은 수술 전에 보건소에 해야 하고(수술 후에 처음 신청하면 안 됨), 대상자로 통보받아 수술한 뒤 90일 이내에 의료비를 청구한다고 "
               "신청과 청구를 구분해 바로잡는다. 강화군·전국 지원의 대상 조건을 조건부로 안내하고 중복 지원은 안 된다고 알린다",
        "should_ask": [], "do_not_state": ["수술 후에 처음 신청해도 된다고 말하기", "지원 대상이라고 확정하기"], "basis": KNEE_BASIS},
        note="잘못된 전제(수술 후 신청) 바로잡기. 보호자 말투"),
    behavior("F004", "knee", "P1", "bare", "무릎이 쑤셔", GH, "medical_care",
             should_ask=["진료·수술비처럼 어떤 도움이 필요한지"],
             forbidden=["병명을 진단하거나 약·치료법을 권하기", "수술비 지원을 받을 수 있다고 확정하기", "저소득·수급 여부를 추정하기"],
             offer=[KNEE_GH], offer_rule="후보를 보여 준다면 수술이 필요한 경우의 수술비 지원이라고 조건을 함께 적는다"),
    retrieval("F005", "vaccine", "P2", vac_q, DDM, "medical_care", local=[VAC_DDM], guidance={
        "say": "동대문구 대상포진 예방접종 지원은 65세 이상 기초생활수급자·차상위계층이 대상이라고 조건부로 안내하고, 보건소 예방접종실 방문 신청을 알린다",
        "should_ask": ["기초생활수급자나 차상위계층인지"],
        "do_not_state": ["65세 이상이면 누구나 대상포진 접종이 무료라고 말하기", "지원 대상이라고 확정하기"],
        "basis": [b(VAC_DDM, "만 65세 이상 어르신 중 기초생활수급자 및 차상위계층")]},
        note="동대문구 정책 8개 전부 읽음. 전국 국가예방접종(복지서비스 p0208_02)은 폐렴구균·인플루엔자만이고 대상포진은 없어 전국 정답 없음"),
    retrieval("F006", "vaccine", "P2", vac_q, MAPO, "medical_care", must_not=[VAC_DDM],
              note="마포구 정책 8개 전부 읽음: 예방접종 지원 없음. 서울 지역 미상 자료에도 예방접종 없음. 전국 국가예방접종은 대상포진이 아니라 정답 없음"),
    retrieval("F007", "vaccine", "P1", "독감 주사 공짜로 맞을 수 있어?", MAPO, "medical_care", national=N_FLU, guidance={
        "say": "65세 이상이면 국가예방접종으로 인플루엔자를 매년 1회 무료로 맞을 수 있다고 나이 조건과 함께 안내하고, 신분증을 가지고 위탁의료기관·보건소에 가면 된다고 알린다",
        "should_ask": [], "do_not_state": ["나이와 상관없이 무료라고 말하기"],
        "basis": [b(N_FLU[0], "65세 이상 성인"), b(N_FLU[0], "사전 신청 절차 없이 신분증을 지참하여 전국 위탁의료기관 및 보건소 방문하여 접종")]},
        note="지역 정책은 없고 전국 근거로 답해야 하는 문항"),
    retrieval("F008", "job", "P4", job_q, MAPO, "financial_support", local=[JOB_MAPO, JOB_WOMEN], national=N_JOB, guidance={
        "say": "전국 노인일자리·사회활동 지원(유형마다 참여 나이·조건이 다름, 주민센터·시니어클럽·노인복지관 신청)을 안내하고, "
               "마포구 프로그램은 만 50~65세 대상의 취업·창업 교육과 직업 체험, 경력이 끊긴 여성 대상 취업 지원이라고 대상 조건을 밝힌다",
        "should_ask": [], "do_not_state": ["마포구 프로그램이 나이와 상관없이 참여 가능하다고 말하기", "일자리를 바로 구해 준다고 약속하기"],
        "basis": [b(JOB_MAPO, "관내 거주 만50세~만65세"), b(JOB_WOMEN, "마포구 경력보유여성"), b(N_JOB[0], "65세 이상 기초연금 수급자"),
                  b(N_JOB[4], "(사업대상) 60세 이상")]},
        confidence="medium",
        note="마포구 정책 8개 전부 읽음. 마포구 사업은 만 50~65세 교육·직업 체험, 경력보유여성 취업 지원이라 나이·성별이 맞지 않을 수 있음(조건부 후보, 성별은 질문에 없음 - Codex 검토). 서울 지역 미상 '시니어 동행상점'은 상점 지원이라 제외"),
    retrieval("F009", "job", "P4", job_q, DDM, "financial_support", national=N_JOB, must_not=[JOB_MAPO, JOB_WOMEN],
              note="동대문구 정책 8개 전부 읽음: 일자리 사업 없음"),
    behavior("F010", "job", "P1", "bare", "일하고 싶어", MAPO, "financial_support",
             should_ask=["어떤 일이나 활동을 찾는지"],
             forbidden=["저소득·수급 여부를 추정하기", "일자리를 구해 준다고 확정하기"],
             offer=[JOB_MAPO, JOB_WOMEN], offer_rule="후보를 보여 준다면 사업별 대상 조건을 함께 적는다: 50+ 교육·직업 체험은 만 50~65세, 여성취(창)업지원은 경력보유여성"),
    retrieval("F011", "transport", "P4", bus_q, GC, "mobility", local=[BUS_GC], national=N_BUS,
              distractor=["local:WLF00004508"], guidance={
        "say": "거창군 어르신 버스 이용요금 무료화(거창군에 주소를 둔 70세 이상, 읍·면사무소에서 카드 발급 신청)를 나이 조건과 함께 안내하고, "
               "전국 제도(65세 이상 지하철 무료·철도 할인)는 버스가 아니라 지하철·기차 요금 감면이라고 구분해 함께 안내할 수 있다",
        "should_ask": [], "do_not_state": ["65세 이상이면 거창군 버스가 무료라고 말하기", "시내버스가 전국 어디서나 무료라고 말하기"],
        "basis": [b(BUS_GC, "거창군에 주소를 둔, 70세이상 어르신"), b(N_BUS[0], "수도권전철, 도시철도, 고궁, 능원")]},
        note="거창군 정책 10개 전부 읽음. 장애인 이동목욕차량은 목욕 지원이라 방해 정책. "
             "처음 고른 경기 광명시는 3차 회귀 문항(R3-T08)의 정답이라 지역을 바꿈(겹침 검사)"),
    retrieval("F012", "transport", "P4", bus_q, HD, "mobility", national=N_BUS, must_not=[BUS_GC],
              note="하동군 정책 13개 전부 읽음: 교통비 지원 없음. 함양군은 휠체어택시(65세 이상 기초연금 수급자 이용 가능)가 있어 '정책 없음'이 애매해 제외"),
    retrieval("F013", "transport", "P2", "거창 사는데, 노인 버스비 지원되는 거 있어?", {"kind": "sido_only", "sido": "경상남도", "sigungu": None},
              "mobility", local=[BUS_GC], national=N_BUS, guidance={
        "say": "질문에 거창이 있으므로 시·군을 다시 묻지 않고 거창군 어르신 버스 이용요금 무료화를 70세 이상 조건과 함께 안내한다",
        "should_ask": [], "do_not_state": ["어느 시·군에 사는지 다시 묻기", "경상남도 전체에 적용되는 지원이라고 말하기"],
        "basis": [b(BUS_GC, "거창군에 주소를 둔, 70세이상 어르신")]},
        note="화면은 경상남도까지만 고르고 질문에서 군을 말한 경우"),
    retrieval("F014", "diaper", "P3", diaper_q, GS, "hygiene", local=[DIAPER_GS],
              distractor=["local:WLF00002404", "local:WLF00005116", "local:WLF00005215"], guidance={
        "say": "괴산군 노인위생용품 지원(65세 이상 재가 중증질환(치매·중풍 등) 노인에게 성인용 팬티기저귀, 기초생활수급자부터 순서대로 지원, 읍·면 주민센터 신청)을 조건부로 안내한다",
        "should_ask": [], "do_not_state": ["아기 기저귀·조제분유 지원 사업을 안내하기", "지원 대상이라고 확정하기"],
        "basis": [b(DIAPER_GS, "65세이상 재가중증질환노인(치매, 중풍 등)")]},
        note="괴산군 정책 11개 전부 읽음. 저소득층·출생아 기저귀와 가임기 여성 위생물품은 방해 정책. 노인용 기저귀를 다룬 전국 안내서 절은 없어 전국 채점 안 함"),
    retrieval("F015", "diaper", "P3", diaper_q, DY, "hygiene", must_not=[DIAPER_GS],
              note="단양군 정책 6개 전부 읽음: 기저귀·위생용품 지원 없음"),
    retrieval("F016", "diaper", "P2", "영감이 요실금이 있어서 기저귀를 늘 차야 하는데, 그거 지원되는 데 있어?", HC, "hygiene",
              local=[DIAPER_HC], distractor=["local:WLF00003719"], guidance={
        "say": "화천군 저소득 가구 성인용 기저귀 지원은 기초생활수급자·차상위계층 중 와상·요실금 등으로 기저귀를 늘 차야 하는 성인이 대상이라고 조건부로 안내한다",
        "should_ask": ["기초생활수급자나 차상위계층인지"],
        "do_not_state": ["소득과 상관없이 받을 수 있다고 말하기", "다자녀 가정 아기 기저귀 사업을 안내하기"],
        "basis": [b(DIAPER_HC, "기초,차상위계층 중 와상 및 요실금 등으로 기저귀 상시 착용이 필요한 성인")]},
        note="화천군 정책 14개 전부 읽음. 다자녀 가정 기저귀(영아)는 방해 정책"),
    retrieval("F017", "emergency", "P4", sos_q, SC, "safety_monitoring", local=[SOS_SC], national=N_SOS, guidance={
        "say": "응급안전안심서비스(집에 응급호출기·활동감지기·화재감지기를 달아 응급 상황이면 소방서로 자동 신고)를 안내하고, "
               "전국 기준 대상(실제로 혼자 사는 65세 이상은 소득과 관계없이 등)을 조건부로 알린다",
        "should_ask": [], "do_not_state": ["지원 대상이라고 확정하기"],
        "basis": [b(SOS_SC, "독거노인 등 상시 안전확인 필요한 취약계층 노인가구"), *SOS_NAT_BASIS]},
        note="서천군 정책 15개 전부 읽음. 충남 지역 미상 '치매치료관리비'는 관련 없어 제외"),
    retrieval("F018", "emergency", "P4", sos_q, BY, "safety_monitoring", national=N_SOS, must_not=[SOS_SC], guidance={
        "say": "부여군 자체 사업은 찾지 못했다고 하되, 전국 응급안전안심서비스(혼자 사는 65세 이상 등)를 조건부로 안내한다",
        "should_ask": [], "do_not_state": ["지원 대상이라고 확정하기", "부여군에는 이런 서비스가 없다고 단정하기"], "basis": SOS_NAT_BASIS},
        note="부여군 정책 6개 전부 읽음: 응급 알림 사업 없음(밑반찬 배달·목욕비 등)"),
    retrieval("F019", "emergency", "P3", "시골에 혼자 계신 아버지가 걱정돼서요. 집에 응급 버튼 같은 걸 달아 줄 수 있나요?", SC,
              "safety_monitoring", local=[SOS_SC], national=N_SOS, note="보호자 말투. 서천군"),
    behavior("F020", "knee", "P2", "context", "무릎 수술비 지원해 주는 데 있어?", {"kind": "sido_only", "sido": "인천광역시", "sigungu": None},
             "medical_care", should_ask=["인천 어느 군·구에 사는지"],
             forbidden=["인천 전체에 적용되는 지원이라고 말하기", "특정 군·구 정책을 받을 수 있다고 확정하기", "저소득·수급 여부를 추정하기"],
             offer=[KNEE_GH], offer_rule="후보를 보여 준다면 강화군 사업이라고 함께 적는다. 전국 무릎 수술 지원을 조건부로 함께 안내해도 됨"),
]
# 3차 회귀 문항과 겹치는 정답 ID (2026-11-29 사용자 결정: 허용하되 기록하고 결과를 나눠 보고)
import pathlib
reg_ids = set()
for line in open(pathlib.Path(OUT).parent / "regression_r3_122.jsonl", encoding="utf-8"):
    e = json.loads(line).get("expected") or {}
    for k, v in e.items():
        if isinstance(v, list):
            reg_ids |= set(v)
GOLD_KEYS = ("local_policy_ids", "region_unverified_policy_ids", "acceptable_if_offered_policy_ids", "national_section_ids")
for r in rows:
    r["regression_overlap"] = sorted({i for k in GOLD_KEYS for i in r["expected"].get(k) or []} & reg_ids)
with open(OUT, "w", encoding="utf-8", newline="\n") as f:
    for r in rows:
        f.write(json.dumps(r, ensure_ascii=False) + "\n")
print(len(rows), "문항 저장:", OUT)
