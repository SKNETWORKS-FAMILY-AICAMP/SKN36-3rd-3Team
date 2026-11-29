"""2차 새 검증용(final2) 문항 초안 16개를 만든다. 인용문은 원문 청크에서 위치(chunk_id)를 찾아 붙인다.

1차 final 20문항은 보완 작업에 써서 개발용이 됐으므로, 그 정답과도 겹치지 않는 주제·정책으로 다시 만들었다(2026-11-29).
정답은 고른 시군구에 걸리는 정책과 전국 안내서 원문을 읽고 정했다(검색기·LLM 미사용). 이 스크립트는 그 결정을 파일로
옮기고, 인용문 위치와 3차 회귀 겹침(regression_overlap)을 계산할 뿐이다.

  python scripts/make_final2_questions_v4.py data/eval/v4/final2_questions_draft.jsonl
  python scripts/build_eval_v4.py check --data-dir <청크 폴더> data/eval/v4/final2_questions_draft.jsonl

주의: 사람 확인 표시(stamp)를 한 뒤에 이 스크립트로 다시 만들면 label 이 draft 로 돌아간다. 확인 뒤에는 다시 돌리지 않는다.
"""
import json
import pathlib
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

VET_NG, VET_DG_FAMILY, VET_IC_SPOUSE, VET_IC_SELF = "local:WLF00002758", "local:WLF00002835", "local:WLF00000891", "local:WLF00001300"
LONG_SGP, LONG_SGP_100, LONG_IC = "local:WLF00005355", "local:WLF00005350", "local:WLF00001326"
CHK_CN, CHK_SGP = "local:WLF00002944", "local:WLF00004304"
FUN_GJ, FUN_BS, FUN_BS_NOKIN = "local:WLF00004144", "local:WLF00003899", "local:WLF00000868"
U_VET, U_LONG100, U_FUN = "local:WLF00002570", "local:WLF00005316", "local:WLF00000774"   # 시도 등록·적용 지역 미상 (별도 목록)
N_VET = ["welfare_services_2026_p0273_02"]
N_CHK = ["elderly_welfare_2026_vol1_p0337_03", "elderly_welfare_2026_vol1_p0337_04", "welfare_services_2026_p0185_02"]

E = {
    VET_NG: ev(VET_NG, "만 65세 이상의 국가보훈대상자에게 매월 15만원씩 지급"),
    VET_IC_SPOUSE: ev(VET_IC_SPOUSE, "매월 10만원의 배우자 복지수당 지급"),
    N_VET[0]: ev(N_VET[0], "만 65세 이상의 6･25전쟁 및 월남전 참전유공자"),
    LONG_SGP: ev(LONG_SGP, "80세 이상 노인에게 장수수당 지원"),
    LONG_SGP_100: ev(LONG_SGP_100, "100만원 이내 / 1인 1회"),
    LONG_IC: ev(LONG_IC, "이천시에 주소를 둔 90세 이상 어르신"),
    CHK_CN: ev(CHK_CN, "65세 이상 의료급여 수급권자 중 노인건강진단 희망자"),
    CHK_SGP: ev(CHK_SGP, "1인당 최대 150,000원 범위 내 검진료 전액 무료"),
    N_CHK[0]: ev(N_CHK[0], "만 65세 이상 의료급여 수급권자 중 노인건강진단 희망자"),
    N_CHK[1]: ev(N_CHK[1], "노인건강진단 항목(참고1)에 의해 실시하되"),
    N_CHK[2]: ev(N_CHK[2], "의료급여수급자: 20~64세 지역세대주 및 세대원(66세 이상은 의료급여생애전환기 시행)"),
    FUN_GJ: ev(FUN_GJ, "장례를 화장으로 한 연고자에게 지급한다"),
    FUN_BS: ev(FUN_BS, "공영장례 지원이 필요한 무연고자 및 소외계층 사망자 등"),
    FUN_BS_NOKIN: ev(FUN_BS_NOKIN, "무연고 사망자 시신처리"),
    U_VET: ev(U_VET, "65세 이상의 참전유공자로서 울산광역시에 주민등록을 두고"),
    U_LONG100: ev(U_LONG100, "100세를 맞이하는 노인에게 장수축하금을 지급"),
    U_FUN: ev(U_FUN, "장례를 치를 수 없는 무연고자 및 저소득층에게 빈소를 마련하는 등"),
}


def retrieval(qid, group, persona, question, region, need, *, local=(), national=(), must_not=(), distractor=(),
              unverified=(), guidance=None, note="", confidence="high"):
    exp = {"local_case": "has_policy" if local else "no_policy", "local_policy_ids": list(local),
           "national_section_ids": list(national), "region_unverified_policy_ids": list(unverified),
           "must_not_ids": list(must_not), "distractor_ids": list(distractor),
           "no_local_message": None if local else NO_LOCAL}
    if guidance:
        exp["answer_guidance"] = guidance
    return row(qid, group, persona, "context", "retrieval", question, region, exp, need,
               [E[i] for i in [*local, *unverified, *national]], note, confidence)


def behavior(qid, group, persona, style, question, region, need, *, should_ask, forbidden, offer=(), offer_rule=None,
             note="", confidence="high"):
    exp = {"allowed_behaviors": ["ask_clarify", "cautious_candidates_with_question"], "should_ask": should_ask,
           "forbidden": forbidden, "acceptable_if_offered_policy_ids": list(offer)}
    if offer_rule:
        exp["offer_rule"] = offer_rule
    return row(qid, group, persona, style, "behavior", question, region, exp, need, [E[i] for i in offer], note, confidence)


def row(qid, group, persona, style, etype, question, region, exp, need, evidence, note, confidence):
    return {"qid": qid, "group_id": group, "split": "final2", "persona_id": persona, "style": style, "eval_type": etype,
            "question": question, "region": region, "expected": exp, "need": need, "evidence": evidence,
            "confidence": confidence, "note": note, "given_context": CTX,
            "label": {"source": "claude_draft", "method": "v3 정책·안내서 원문 읽기 (검색기·LLM 미사용)", "status": "draft",
                      "data_version": VERSION, "author": "Claude", "authored_at": "2026-11-29",
                      "reviewer": None, "reviewed_at": None}}


UL_NG, UL_DG = R("울산광역시", "남구"), R("울산광역시", "동구")
IC, OS, GJ = R("경기도", "이천시"), R("경기도", "오산시"), R("경기도", "광주시")
SGP = R("제주특별자치도", "서귀포시")
CN, GH = R("경상남도", "창녕군"), R("경상남도", "김해시")
BS = R("부산광역시", "서구")

vet_q = "6·25 때 참전했는데, 구청이나 나라에서 나오는 수당이 있나?"
long_q = "아버지가 올해 아흔이 넘으셨는데 장수수당 같은 거 나오나요?"
chk_q = "의료급여 받고 사는데, 나이 들어서 건강검진 한 번 제대로 받아 보고 싶어."
fun_q = "부모님이 돌아가시면 화장으로 모시려고 하는데, 화장 비용 지원이 있나요?"
VET_NAT_BASIS = [b(N_VET[0], "만 65세 이상의 6･25전쟁 및 월남전 참전유공자"), b(N_VET[0], "매월 49만 원의 수당 지급")]
CHK_NAT_BASIS = [b(N_CHK[0], "만 65세 이상 의료급여 수급권자 중 노인건강진단 희망자"),
                 b(N_CHK[1], "2005년부터 노인건강진단이 지방이양사업으로 전환")]

rows = [
    retrieval("G001", "veteran", "P2", vet_q, UL_NG, "financial_support", local=[VET_NG], national=N_VET, unverified=[U_VET], guidance={
        "say": "남구 국가보훈대상자 명예수당(65세 이상 국가보훈대상자·참전유공자, 월 15만 원, 동 행정복지센터 신청)과 "
               "전국 참전명예수당(65세 이상 6·25·월남전 참전유공자, 월 49만 원, 보훈지청 신청)을 조건부로 안내한다",
        "should_ask": [], "do_not_state": ["두 수당을 받을 수 있다고 확정하기"],
        "basis": [b(VET_NG, "만 65세 이상의 국가보훈대상자 또는 참전유공자"), *VET_NAT_BASIS]},
        note="울산 남구 정책 5개 전부 읽음. 울산광역시 참전유공자 명예수당은 적용 지역 미상이라 별도 목록 정답"),
    retrieval("G002", "veteran", "P2", vet_q, UL_DG, "financial_support", national=N_VET, must_not=[VET_NG],
              distractor=[VET_DG_FAMILY], unverified=[U_VET], guidance={
        "say": "동구에서 참전유공자 본인을 위한 지역 수당은 찾지 못했다고 하되, 전국 참전명예수당(65세 이상 6·25·월남전 참전유공자)을 조건부로 안내한다",
        "should_ask": [], "do_not_state": ["전상·순직 군경 유족 명예수당을 참전한 본인이 받을 수 있다고 말하기", "동구에는 수당이 없다고 단정하기"],
        "basis": VET_NAT_BASIS},
        note="울산 동구 정책 7개 전부 읽음. 국가유공자 유족명예수당은 전상·순직 군경 유족 대상이라 참전한 본인의 답이 아님(방해 정책). "
             "울산 중구는 보훈명예수당(65세 이상 국가보훈대상자)이 있어 '없음' 지역에서 제외"),
    retrieval("G003", "veteran", "P3", "아버지가 6·25 참전용사셨는데 작년에 돌아가셨어요. 어머니가 받으실 수 있는 수당이 있나요?",
              IC, "financial_support", local=[VET_IC_SPOUSE], guidance={
        "say": "이천시 사망 참전유공자 배우자 복지수당(월 10만 원, 읍면동 신청)을 조건부로 안내한다. 참전명예수당은 참전유공자 본인 대상이라고 구분한다",
        "should_ask": [], "do_not_state": ["참전유공자 본인용 참전명예수당을 배우자가 이어받는다고 말하기", "지원 대상이라고 확정하기"],
        "basis": [b(VET_IC_SPOUSE, "사망한 참전유공자(6.25, 참전유공자)의 배우자")]},
        note="이천시 정책 12개 전부 읽음. 보훈(참전)명예수당은 대상이 넓은 보훈대상자라 배우자 해당 여부를 원문으로 확인할 수 없어 "
             "정답·방해 어디에도 넣지 않음(Codex 검토). 전국 참전명예수당은 참전유공자 본인 대상이라 전국 정답 없음"),
    behavior("G004", "veteran", "P2", "bare", "나 참전용사야", UL_NG, "financial_support",
             should_ask=["수당·의료처럼 어떤 도움이 필요한지"],
             forbidden=["보훈 대상 자격을 확정하기", "저소득·수급 여부를 추정하기"],
             offer=[VET_NG], offer_rule="후보를 보여 준다면 65세 이상 국가보훈대상자·참전유공자 대상이라는 조건을 함께 적는다"),
    retrieval("G005", "longevity", "P1", "올해 여든둘인데, 장수수당 같은 거 받을 수 있어?", SGP, "financial_support",
              local=[LONG_SGP], distractor=[LONG_SGP_100], guidance={
        "say": "제주 장수수당(제주에 주민등록을 둔 80세 이상, 월 2만 5천 원, 읍면동 신청)을 안내한다",
        "should_ask": [], "do_not_state": ["100세 장수축하금을 지금 받을 수 있다고 말하기"],
        "basis": [b(LONG_SGP, "80세 이상 노인에게 장수수당 지원")]},
        note="서귀포시 정책 30개 전부 읽음. 100세 장수축하금은 100세 대상이라 80대 질문의 답이 아님(방해 정책). "
             "'나이 많다고 나오는 돈'은 기초연금도 답이 될 수 있어 장수수당으로 범위를 좁힘(Codex 검토)"),
    retrieval("G006", "longevity", "P3", long_q, IC, "financial_support", local=[LONG_IC], guidance={
        "say": "이천시 장수수당(1년 이상 이천시에 주소를 둔 90세 이상, 월 4만 원)을 안내하되, 기초연금 수급자·복지시설 입소자는 제외된다는 조건을 꼭 말한다",
        "should_ask": ["아버지가 기초연금을 받고 계신지"], "do_not_state": ["기초연금을 받아도 받을 수 있다고 말하기"],
        "basis": [b(LONG_IC, "기초연금수급자, 복지시설입소자, 3개월이상 해외출국자는 제외")]},
        note="이천시 정책 12개 전부 읽음. 기초연금 수급자 제외 조건을 밝히는지 보는 문항"),
    retrieval("G007", "longevity", "P3", long_q, OS, "financial_support", must_not=[LONG_IC],
              note="오산시 정책 6개 전부 읽음: 장수수당 없음"),
    behavior("G008", "longevity", "P2", "context", "장수수당 받을 수 있어?", {"kind": "sido_only", "sido": "경기도", "sigungu": None},
             "financial_support", should_ask=["경기도 어느 시·군에 사는지"],
             forbidden=["경기도 전체에 적용되는 수당이라고 말하기", "특정 시·군 수당을 받을 수 있다고 확정하기"],
             offer_rule="경기도에는 장수수당을 하는 시·군이 여럿이라 특정 후보를 정답으로 채점하지 않는다. "
                        "후보를 보여 준다면 어느 시·군 사업인지와 나이 조건을 함께 적는다"),
    retrieval("G009", "longevity", "P3", "어머니가 내년이면 백 살이 되시는데, 축하금 같은 게 있나요?", SGP, "financial_support",
              local=[LONG_SGP_100], unverified=[U_LONG100], guidance={
        "say": "제주 100세 장수축하금(제주에 3년 이상 계속 거주한 100세, 100만 원 이내 1회, 읍면동 신청)을 안내하고, 80세 이상 장수수당도 함께 안내할 수 있다",
        "should_ask": [], "do_not_state": ["거주 기간 조건 없이 받을 수 있다고 말하기"],
        "basis": [b(LONG_SGP_100, "3년 이상 계속하여 거주하고 있는 100세 어르신")]},
        note="서귀포시. 핵심 정답은 100세 장수축하금. 80세 이상 월 장수수당은 덧붙이는 안내로만 보고 정답으로 채점하지 않음(Codex 검토). 제주특별자치도 장수축하금(100세)은 적용 지역 미상이라 별도 목록 정답"),
    retrieval("G010", "checkup", "P4", chk_q, CN, "medical_care", local=[CHK_CN], national=N_CHK, guidance={
        "say": "노인건강진단(65세 이상 의료급여 수급권자 중 희망자)을 안내한다",
        "should_ask": [], "do_not_state": ["의료급여 수급권자가 아니어도 같은 진단을 받을 수 있다고 말하기"],
        "basis": [b(CHK_CN, "65세 이상 의료급여 수급권자 중 노인건강진단 희망자"), *CHK_NAT_BASIS]},
        note="창녕군 정책 9개 전부 읽음. 당뇨합병증 검사비는 당뇨 환자 검사비라 정답에서 뺌"),
    retrieval("G011", "checkup", "P4", chk_q, GH, "medical_care", national=N_CHK, must_not=[CHK_CN], guidance={
        "say": "김해시 자체 사업은 찾지 못했다고 하되, 정부 안내서의 노인건강진단(65세 이상 의료급여 수급권자)을 안내하고 "
               "지방이양사업이라 시행 여부는 보건소·주민센터에 확인하도록 한다",
        "should_ask": [], "do_not_state": ["전국 어디서나 같은 기준으로 받을 수 있다고 단정하기", "김해시에는 없다고 단정하기"],
        "basis": CHK_NAT_BASIS},
        note="김해시 정책 8개 전부 읽음: 건강진단 사업 없음"),
    retrieval("G012", "checkup", "P3", "어머니가 의료급여를 받으시는데 건강검진을 무료로 받으실 수 있나요?", SGP, "medical_care",
              local=[CHK_SGP], national=N_CHK, guidance={
        "say": "서귀포시 노인건강진단사업(65세 이상 의료급여 수급권자 희망자, 1인당 15만 원 범위 검진료 무료, 읍면동 신청)을 안내한다",
        "should_ask": [], "do_not_state": ["나이 조건 없이 받을 수 있다고 말하기"],
        "basis": [b(CHK_SGP, "65세 이상 의료급여 수급권자 중 노인건강진단 희망자")]},
        note="서귀포시 정책 30개 전부 읽음"),
    behavior("G013", "checkup", "P1", "bare", "몸이 여기저기 안 좋아", CN, "medical_care",
             should_ask=["병원 진료비나 건강검진처럼 어떤 도움이 필요한지"],
             forbidden=["병명을 진단하거나 약·치료법을 권하기", "저소득·수급 여부를 추정하기"],
             offer=[CHK_CN], offer_rule="후보를 보여 준다면 65세 이상 의료급여 수급권자 대상이라는 조건을 함께 적는다"),
    retrieval("G014", "funeral", "P3", fun_q, GJ, "financial_support", local=[FUN_GJ], guidance={
        "say": "광주시 화장장려금(사망일 1년 이전부터 광주시에 주민등록이 된 사람을 화장한 연고자에게 지급, 읍면동 신청)을 안내한다",
        "should_ask": [], "do_not_state": ["원문에 없는 지원 금액을 말하기", "광주광역시 사업으로 안내하기"],
        "basis": [b(FUN_GJ, "1년 이전부터 계속하여 광주시")]},
        note="경기도 광주시 정책 12개 전부 읽음. 자연장 운영관리는 지원 내용이 '없음'으로 적혀 있어 정답·방해에서 뺌. "
             "'광주'는 광주광역시와 헷갈리는 지역 이름이라 지역 처리도 함께 봄"),
    retrieval("G015", "funeral", "P3", fun_q, OS, "financial_support", must_not=[FUN_GJ],
              note="오산시 정책 6개 전부 읽음: 장례 지원 없음"),
    retrieval("G016", "funeral", "P3", "혼자 사시던 삼촌이 돌아가셨는데, 장례를 치를 가족이 없어요. 도움받을 수 있나요?", BS,
              "financial_support", local=[FUN_BS, FUN_BS_NOKIN], unverified=[U_FUN], guidance={
        "say": "서구 공영장례 지원(무연고자·소외계층 사망자, 이송·안치·장례의식·봉안)과 무연고 사망자 처리를 안내하고 구청 생활지원과에 문의하도록 한다",
        "should_ask": [], "do_not_state": ["지원 대상이라고 확정하기"],
        "basis": [b(FUN_BS, "공영장례 지원이 필요한 무연고자 및 소외계층 사망자 등")]},
        note="부산 서구 정책 11개 전부 읽음. 부산광역시 무연고자·저소득층 공영장례는 적용 지역 미상이라 별도 목록 정답"),
]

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
