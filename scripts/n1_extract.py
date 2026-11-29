"""N1 단순 조건을 LLM 으로 추출한다 (표본 시험용).

기본은 **호출하지 않는 미리보기**(--dry-run)다. 실제 호출은 --execute 를 줄 때만 하며, 비용이 든다.
LLM 은 내용 칸(beneficiary~complex)만 채우고, 정책 ID·데이터 버전·원문 지문은 스크립트가 붙인다.
결과는 정답표와 같은 형식이라 scripts/n1_check_gold.py 로 그대로 검사하고 scripts/n1_compare.py 로 비교한다.

  # 미리보기: 입력 크기와 예상 비용만 계산
  uv run --no-project --python 3.12 --with tiktoken python -X utf8 scripts/n1_extract.py --dry-run
  # 실제 실행 (비용 발생)
  uv run --no-project --python 3.12 --with langchain-openai --with python-dotenv --with tiktoken \
      python -X utf8 scripts/n1_extract.py --execute --run-id r1
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

EXTRACTION_VERSION = "n1-extract-0.1"
SCHEMA_VERSION = "n1-gold-0.2"
DEFAULT_MODEL = "gpt-4.1-mini"
# 1백만 토큰당 달러 (gpt-4.1-mini 공개 가격 기준 추정치. 실제 청구는 OpenAI 사용량 화면 기준)
PRICE = {"gpt-4.1-mini": (0.40, 1.60), "gpt-4.1": (2.00, 8.00)}
CONTENT_KEYS = ("beneficiary", "branches", "age", "income", "target_groups", "exclusions", "other_conditions", "complex")

SYSTEM = """너는 한국 복지정책 원문에서 "누가 받을 수 있나" 조건을 옮겨 적는 정리 담당이다.
받을 수 있다/없다를 판단하지 않는다. 원문에 적힌 조건을 빠짐없이, 원문에 없는 내용은 더하지 않고 옮긴다.

입력: 정책 제목, 지원 대상(target_text), 선정 기준(selection_criteria_text). **두 칸을 모두 읽는다.** 두 칸 표현이 다르면 둘 다 근거로 남긴다.

[근거 규칙: 가장 중요]
- 값마다 evidence: [{"field": "target_text" 또는 "selection_criteria_text", "quote": "..."}] 를 붙인다.
- quote 는 원문에서 **글자 하나 바꾸지 않고 그대로 복사한 연속된 부분**이다. 띄어쓰기·기호·오타도 그대로. 요약·띄어쓰기 수정·줄바꿈 넘기기 금지. 짧아도 된다.
- text·label 은 사람이 읽기 쉬운 짧은 요약이다(원문 그대로일 필요 없음).

[상태] 각 칸의 status:
- "found": 원문에 있고 값을 정함 → items 에 값과 근거
- "not_stated": 두 칸에 적혀 있지 않음 → items: []
- "unclear": 조건이 있는 것 같지만 값을 정할 수 없음 → items: [] 와 이유 note (예: "노인"만 있고 나이 숫자 없음)
원문에 없는 값을 추측해 found 로 만들지 않는다.

[칸]
- beneficiary: 실제로 혜택을 받는 사람. {"status", "roles": [...], "text", "evidence"}. roles 는 "본인","배우자","유족","자녀","보호자","가구" 중에서. 받는 사람이 안 적혀 있으면 status "unclear", roles [], note.
- branches: 대상 묶음. {"relation": "single"|"one_of"|"priority"|"unclear", "items": [{"id": "b1", "label", "evidence"}]}. 대상이 하나면 {"relation": "single", "items": []}. 여러 대상 중 하나면 one_of, 1순위·2순위면 priority, 목록끼리 관계(그리고/또는)가 원문에 없으면 unclear.
- age: items [{"min": 정수|null, "max": 정수|null, "max_inclusive": true|false, ...공통}]. "만"은 무시. "N세 미만"은 max=N, max_inclusive=false. "20세~79세"는 min 20, max 79.
- income: items [{"value", ...공통}]. value 는 "기초생활수급자","의료급여수급자","차상위","기준중위소득","저소득(기준 미기재)","기타" 중에서. 기준중위소득은 "median_income_pct_max": 정수 필수. 기타는 "other_text" 필수.
- target_groups: items [{"value", "detail"(선택), ...공통}]. value 는 "장애인","국가유공자","국가보훈대상자","참전유공자","한부모·조손","독거","1인가구","위기가구","농업인","기타" 중에서(기타는 other_text 필수).
- exclusions: 제외되는 **사람**. items [{"text", ...공통}]. 지원하지 않는 비용 항목(간병비 등)은 넣지 않는다.
- other_conditions: 거주지·거주 기간·질환·신청 시기·사업 연도·선정 절차 등 그 밖의 조건. items [{"text", ...공통}].
- complex: {"flag": true|false, "reasons": [...], "evidence": [...]}. 여러 대상 중 하나, 우선순위, "다만 ~인 경우" 같은 단서, 특정 연도에 묶인 조건이 있으면 true. 단순 제외 목록만 있으면 false.

[공통 칸] age·income·target_groups·exclusions·other_conditions 의 items 항목마다 반드시 (branches·beneficiary·complex 에는 쓰지 않음):
- "branch_ids": 이 조건이 걸리는 대상 묶음 id 목록. 모든 대상에 걸리면 ["all"].
- "about": "beneficiary"(받는 사람의 조건) | "target_person"(지원 기준이 되는 사람의 조건. 받는 사람이 유족·보호자여도 이 사람 기준) | "related_person"(그 밖의 사람. 예: 사망한 배우자)
- "about_text": about 이 beneficiary 가 아니면 누구인지 글로 (예: "사망한 배우자")
- "scope": "certain" | "uncertain"(원문상 이 묶음에 걸리는지 애매)
- "evidence"
받는 사람이 둘 이상(예: 본인과 유족, 장애인과 보호자)이면, 각 조건이 누구 조건인지 branch_ids 나 about 으로 밝힌다.

[출력] 아래 키만 가진 JSON 객체 하나: beneficiary, branches, age, income, target_groups, exclusions, other_conditions, complex. 다른 글은 쓰지 않는다.

[형식 예시: 지어낸 정책]
입력 지원 대상: "OO군에 1년 이상 거주한 70세 이상 어르신 또는 등록장애인(시설 입소자 제외)"
{"beneficiary": {"status": "found", "roles": ["본인"], "text": "70세 이상 어르신 또는 등록장애인", "evidence": [{"field": "target_text", "quote": "70세 이상 어르신 또는 등록장애인"}]},
 "branches": {"relation": "one_of", "items": [{"id": "b1", "label": "70세 이상 어르신", "evidence": [{"field": "target_text", "quote": "70세 이상 어르신"}]}, {"id": "b2", "label": "등록장애인", "evidence": [{"field": "target_text", "quote": "등록장애인"}]}]},
 "age": {"status": "found", "items": [{"min": 70, "max": null, "max_inclusive": true, "branch_ids": ["b1"], "about": "beneficiary", "scope": "certain", "evidence": [{"field": "target_text", "quote": "70세 이상 어르신"}]}]},
 "income": {"status": "not_stated", "items": []},
 "target_groups": {"status": "found", "items": [{"value": "장애인", "branch_ids": ["b2"], "about": "beneficiary", "scope": "certain", "evidence": [{"field": "target_text", "quote": "등록장애인"}]}]},
 "exclusions": {"status": "found", "items": [{"text": "시설 입소자", "branch_ids": ["all"], "about": "beneficiary", "scope": "certain", "evidence": [{"field": "target_text", "quote": "시설 입소자 제외"}]}]},
 "other_conditions": {"status": "found", "items": [{"text": "OO군 1년 이상 거주", "branch_ids": ["all"], "about": "beneficiary", "scope": "certain", "evidence": [{"field": "target_text", "quote": "OO군에 1년 이상 거주한"}]}]},
 "complex": {"flag": true, "reasons": ["여러 대상 중 하나"], "evidence": [{"field": "target_text", "quote": "70세 이상 어르신 또는 등록장애인"}]}}
"""


def user_text(sample: dict) -> str:
    return json.dumps({"title": sample.get("title"), "target_text": sample.get("target_text") or "",
                       "selection_criteria_text": sample.get("selection_criteria_text") or ""}, ensure_ascii=False)


def prompt_hash() -> str:
    return hashlib.sha256((EXTRACTION_VERSION + SYSTEM).encode("utf-8")).hexdigest()[:12]


def count_tokens(text: str) -> int:
    try:
        import tiktoken
        return len(tiktoken.get_encoding("o200k_base").encode(text))
    except Exception:  # tiktoken 이 없으면 대략 계산 (한국어는 글자당 약 1토큰)
        return len(text)


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def preflight(sample_path: Path, gold_path: Path) -> dict:
    """첫 호출 전에 표본·정답표가 검사를 통과하고 모두 사람 검토를 마쳤는지 확인한다. 실패하면 멈춘다."""
    import n1_check_gold as chk
    samples, golds = chk.load_jsonl(sample_path), chk.load_jsonl(gold_path)
    errors = chk.check(golds, samples)
    unreviewed = [g.get("policy_id") for g in golds if (g.get("review") or {}).get("status") != "reviewed"]
    if errors or unreviewed:
        raise SystemExit(f"실행 전 검사 실패: 정답표 문제 {len(errors)}개, 검토 안 된 정책 {len(unreviewed)}건")
    return {"policies": len(samples), "sample_sha256": sha256_file(sample_path), "gold_sha256": sha256_file(gold_path),
            "data_version": samples[0]["data_version"]}


def safe_error(exc: BaseException) -> str:
    """오류 내용 글에는 키 일부가 섞일 수 있어 종류와 상태 코드만 남긴다."""
    code = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    return type(exc).__name__ + (f" (status {code})" if code else "")


def wrap(sample: dict, content: dict, meta: dict) -> dict:
    row = {"policy_id": sample["policy_id"], "title": sample.get("title"), "data_version": sample["data_version"],
           "source_hash": sample["source_hash"], "gold_version": SCHEMA_VERSION}
    for k in CONTENT_KEYS:
        row[k] = content.get(k)
    row["review"] = {"status": "llm_extracted", "reviewer": None, "reviewed_hash": None, "note": None, "extraction": meta}
    return row


def estimate(samples: list[dict], gold_path: Path, model: str) -> dict:
    inp = sum(count_tokens(SYSTEM) + count_tokens(user_text(s)) + 20 for s in samples)
    out = 0
    if gold_path.exists():  # 정답표 크기를 출력 크기의 대용으로 사용
        for l in gold_path.read_text(encoding="utf-8").splitlines():
            if l.strip():
                g = json.loads(l)
                out += count_tokens(json.dumps({k: g.get(k) for k in CONTENT_KEYS}, ensure_ascii=False))
    pin, pout = PRICE.get(model, PRICE[DEFAULT_MODEL])
    return {"calls": len(samples), "input_tokens": inp, "output_tokens_est": out,
            "cost_usd_est": round(inp / 1e6 * pin + out / 1e6 * pout, 4), "model": model}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", default="data/graph_n1/sample_v1/sample_policies.jsonl")
    ap.add_argument("--gold", default="data/graph_n1/sample_v1/gold.jsonl")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--run-id", default="r1")
    ap.add_argument("--out-dir", default="data/graph_n1/sample_v1/runs")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--execute", action="store_true")
    args = ap.parse_args()

    sample_path, gold_path = Path(args.sample), Path(args.gold)
    inputs = preflight(sample_path, gold_path)  # 호출 전에 정답표·표본 검사 (미리보기에서도 확인)
    samples = [json.loads(l) for l in sample_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    est = estimate(samples, gold_path, args.model)
    print("미리보기:", json.dumps(est, ensure_ascii=False), "| 프롬프트 지문", prompt_hash(), "| 통신 재시도 없음(정책당 요청 1회)")
    if args.dry_run:
        return

    from dotenv import load_dotenv
    from langchain_core.messages import HumanMessage, SystemMessage
    from langchain_openai import ChatOpenAI

    load_dotenv()
    if not os.getenv("OPENAI_API_KEY"):
        raise SystemExit("OPENAI_API_KEY 가 없습니다 (.env 확인).")
    settings = {"model": args.model, "temperature": 0, "timeout_seconds": 60, "max_retries": 0, "response_format": "json_object"}
    llm = ChatOpenAI(model=args.model, temperature=0, timeout=60, max_retries=0).bind(response_format={"type": "json_object"})
    out_dir = Path(args.out_dir) / args.run_id
    if out_dir.exists():
        raise SystemExit(f"{out_dir} 가 이미 있습니다. 다른 --run-id 를 쓰세요 (덮어쓰기 방지).")
    out_dir.mkdir(parents=True)
    meta = {"extraction_version": EXTRACTION_VERSION, "model": args.model, "prompt_hash": prompt_hash(), "run_id": args.run_id}
    pin, pout = PRICE.get(args.model, PRICE[DEFAULT_MODEL])
    usage_in = usage_out = 0
    failures: list[dict] = []
    done = 0
    # 정책마다 바로 저장한다 (중간에 멈춰도 이미 낸 비용의 결과가 남도록)
    with (out_dir / "extracted.jsonl").open("w", encoding="utf-8", newline="\n") as fx, \
            (out_dir / "raw_responses.jsonl").open("w", encoding="utf-8", newline="\n") as fr:
        try:
            for s in samples:
                t0 = time.time()
                content, raw = {}, {"policy_id": s["policy_id"]}
                try:
                    res = llm.invoke([SystemMessage(content=SYSTEM), HumanMessage(content=user_text(s))])
                    text = res.content if isinstance(res.content, str) else str(res.content)
                    um = dict(getattr(res, "usage_metadata", None) or {})
                    usage_in += um.get("input_tokens", 0)
                    usage_out += um.get("output_tokens", 0)
                    raw.update(text=text, usage=um)
                    content = json.loads(text)
                    if not isinstance(content, dict):
                        raise ValueError("JSON 객체가 아님")
                except Exception as exc:  # 실패도 기록하고 다음 정책으로
                    failures.append({"policy_id": s["policy_id"], "error": safe_error(exc)})
                    raw["error"] = safe_error(exc)
                    content = {}
                raw["seconds"] = round(time.time() - t0, 2)
                fr.write(json.dumps(raw, ensure_ascii=False) + "\n")
                fx.write(json.dumps(wrap(s, content, meta), ensure_ascii=False) + "\n")
                fr.flush()
                fx.flush()
                done += 1
                print(f"  {s['policy_id']} {'실패' if not content else '완료'}")
        finally:
            summary = {**meta, "settings": settings, "inputs": inputs, "planned_calls": len(samples), "completed_calls": done,
                       "failures": failures, "input_tokens": usage_in, "output_tokens": usage_out,
                       "cost_usd": round(usage_in / 1e6 * pin + usage_out / 1e6 * pout, 4), "estimate_before_run": est}
            (out_dir / "run_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print("끝:", json.dumps({k: summary[k] for k in ("completed_calls", "input_tokens", "output_tokens", "cost_usd")}, ensure_ascii=False),
          "실패", len(failures), "→", out_dir)


if __name__ == "__main__":
    main()
