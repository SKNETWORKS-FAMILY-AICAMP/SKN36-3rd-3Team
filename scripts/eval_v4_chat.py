"""4차(v3) 채팅 전체 흐름 소규모 측정: 의도 확인 → 묶음별 검색 → 근거 판정 → 답변을 실제 LLM 으로 돌린다.

검색은 실제 Qdrant(전수 비교), LLM 은 .env 의 키로 실제 호출한다(키는 출력하지 않는다). 대화 기록 DB 는 쓰지 않고,
평가 문항에 정해 둔 이전 대화(history)를 그대로 넣는다. 자동 채점은 최소한만 하고 답변 원문을 남겨 사람이 본다.

대화별 지역 기억(채팅 API 와 같은 방식, 기본): 이전 대화를 LLM·검색 없이 다시 훑어 실제 서버였다면 남겼을 지역 기록을 만들어
함께 넣는다 (welfare_retrieval_v3.replay_conversation_region). --region-memory history 를 주면 예전처럼 대화 글에서 지역을 찾는다.

자동으로 보는 것
- 답변 상태(answer_status), 의도 확인 결과와 검색어
- 정답 정책이 답변 출처에 들어갔는가 (정책 있는 검색 문항)
- 나이 제한이 있는 정책이 출처에 들어갔을 때 답변에 나이가 나오는가
- 정책 없는 지역에서 지역 정책이 출처에 들어갔는가

실행 예
  HF_HUB_OFFLINE=1 uv run --no-project --python 3.12 --with "sentence-transformers==6.2.0" --with qdrant-client \
      --with langchain-openai --with python-dotenv --with langgraph python -I scripts/eval_v4_chat.py \
      --data-dir <청크 폴더> --manifest data/eval/v4/manifests/v4-eval-0.1_r1.json \
      --qdrant-collection welfare_chunks_v3_6efc3b7671b3 --out data/eval/v4/results/<이름>.json \
      --qids L003 L006 ... data/eval/v4/life_questions_draft.jsonl data/eval/v4/life_variants_draft.jsonl
"""
from __future__ import annotations

import argparse
import collections
import datetime
import hashlib
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from eval_v4_relevance import PRICE_PER_M, chat_region  # noqa: E402
from eval_v4_retrieval import file_sha256, read_jsonl  # noqa: E402

# 상위 판정 모델 가격 (달러 / 100만 토큰, 입력·출력). 2026-11 공개 가격 기준 추정
FALLBACK_PRICES = {"gpt-4.1": {"input": 2.0, "output": 8.0}}

AGE_LIMIT = re.compile(r"(?:만\s*)?\d{2}\s*[~∼-]\s*\d{2}\s*세|\d{2}\s*세\s*이하|중장년")


def mentions_title(answer: str, title: str | None) -> bool:
    """답변이 그 사업을 언급했는가. 제목 앞 8글자(띄어쓰기 무시)로 본다."""
    head = re.sub(r"\s+", "", str(title or ""))[:8]
    return bool(head) and head in re.sub(r"\s+", "", answer)


def breakdown(rows: list[dict], key) -> dict:
    """묶음별 건수와 핵심 지표 (분모를 함께 적는다)."""
    out: dict = {}
    for r in rows:
        g = out.setdefault(str(key(r)), collections.Counter())
        g["questions"] += 1
        for name in ("gold_in_sources", "national_gold_in_candidates", "national_gold_kept"):
            if name in r:
                g[name + "_n"] += 1
                g[name] += int(bool(r[name]))
        if "local_in_sources_when_none" in r:
            g["no_policy_n"] += 1
            g["no_local_when_none"] += int(not r["local_in_sources_when_none"])
    return {k: dict(v) for k, v in sorted(out.items())}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="4차 채팅 전체 흐름 소규모 측정 — 실제 LLM 호출")
    ap.add_argument("--data-dir", type=Path, required=True)
    ap.add_argument("--manifest", type=Path, required=True)
    ap.add_argument("--qdrant-collection", required=True)
    ap.add_argument("--qdrant-url", default="http://localhost:6333")
    ap.add_argument("--qids", nargs="+", required=True)
    ap.add_argument("--max-calls", type=int, default=60)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--graph-env-prefix", help="장부(Neo4j) 조회를 켤 때 접속 정보 환경 변수 앞부분 (예: NEO4J_V3). 없으면 장부를 쓰지 않음")
    ap.add_argument("--judge-fallback-model", choices=sorted(FALLBACK_PRICES),
                    help="근거 판정이 형식·내용 문제로 실패했을 때만 한 번 쓰는 상위 판정 모델 (서비스 기본: gpt-4.1). 없으면 쓰지 않음")
    ap.add_argument("--region-memory", choices=("record", "history"), default="record",
                    help="record: 채팅 API 처럼 대화별 지역 기록을 넣음(기본) / history: 예전처럼 대화 글에서 지역을 찾음")
    ap.add_argument("files", type=Path, nargs="+")
    args = ap.parse_args()
    if args.out.exists():
        raise SystemExit(f"[중단] 결과 파일이 이미 있습니다 (덮어쓰지 않음): {args.out}")
    # 문항당 최대 4회(의도·판정·판정 형식 오류 재시도·답변) + 상위 판정 1회(켰을 때) + 사전 점검(모델마다 1회)
    per_q = 5 if args.judge_fallback_model else 4
    worst = len(args.qids) * per_q + (2 if args.judge_fallback_model else 1)
    if worst > args.max_calls:
        raise SystemExit(f"[중단] 문항 {len(args.qids)}개 x 최대 {per_q}회 + 사전 점검이 호출 상한 {args.max_calls}을 넘습니다.")

    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    frozen = {e["file"]: e["sha256"] for e in manifest["files"]}
    rows = {}
    for path in args.files:
        if frozen.get(path.name) != file_sha256(path):
            raise SystemExit(f"[중단] 고정 기록과 다른 파일입니다: {path.name}")
        rows.update({r["qid"]: r for r in read_jsonl(path)})
    missing = [q for q in args.qids if q not in rows]
    if missing:
        raise SystemExit(f"[중단] 없는 문항: {missing}")
    data_version = json.loads((args.data_dir / "release_manifest.json").read_text(encoding="utf-8"))["data_version"]

    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    from langchain_core.messages import HumanMessage, SystemMessage

    from src.agents import graph as graph_module
    from src.agents import welfare_retrieval_v3 as v3
    from src.agents import intent_check
    from src.agents.evidence_check import EVIDENCE_PROMPT_V3 as evidence_prompt
    from src.generation.llm import get_llm
    from src.retrieval import grouped_search
    from src.retrieval.config import load_settings

    settings = load_settings({"RAG_RETRIEVAL_MODE": "v3", "QDRANT_COLLECTION": args.qdrant_collection,
                              "RAG_DATA_VERSION": data_version, "QDRANT_URL": args.qdrant_url})
    llm = get_llm()
    # 사전 점검: 키가 무효이거나 연결이 안 되면 의도 확인이 조용히 '되묻기'로 떨어져 엉터리 결과가 저장된다(2026-11-29 실제 발생).
    # 아주 짧은 호출 한 번으로 먼저 확인하고, 실패하면 결과 파일을 만들지 않고 멈춘다.
    usage = collections.Counter()
    current: list[dict] = []

    def count_usage(response) -> None:
        meta = getattr(response, "usage_metadata", None) or {}
        usage["input"] += int(meta.get("input_tokens") or 0)
        usage["output"] += int(meta.get("output_tokens") or 0)
        usage["calls"] += 1

    try:
        count_usage(llm.invoke([HumanMessage(content="확인용입니다. '확인'이라고만 답하세요.")]))
        usage["preflight_calls"] += 1   # 사전 점검도 호출 수·토큰·비용에 넣는다 (Codex 검토)
    except Exception as exc:
        raise SystemExit(f"[중단] LLM 호출이 되지 않습니다 ({type(exc).__name__}). API 키·연결을 확인하세요. 결과 파일은 만들지 않았습니다.")

    def llm_call(system_text: str, user_text: str) -> str:
        response = llm.invoke([SystemMessage(content=system_text), HumanMessage(content=user_text)])
        count_usage(response)
        stage = ("evidence" if system_text == evidence_prompt else "intent" if system_text == intent_check.INTENT_PROMPT
                 else "answer")
        current.append({"stage": stage, "chars_in": len(system_text) + len(user_text)})
        if stage == "answer":
            current[-1]["answer_input"] = user_text   # 나이 제한이 답변 입력에 실제 들어갔는지 보려고 남긴다
        return str(response.content).strip()

    intent_check.call_llm = llm_call   # 의도 확인도 같은 호출 함수를 쓰게 해 사용량을 함께 센다

    def search(question, selection, **kwargs):
        return grouped_search.search_grouped(question, selection, settings=settings, exact=True, **kwargs)

    graph_lookup = None
    if args.graph_env_prefix:
        # 장부(Neo4j) 조회를 켠다. 예: NEO4J_V3 → .env 의 NEO4J_V3_URI 등 (전환 전 v3 전용 Neo4j 시험)
        import os
        from src.retrieval.graph_v3 import GraphLookup, load_graph_settings
        graph_lookup = GraphLookup(load_graph_settings(data_version, os.environ, prefix=args.graph_env_prefix))
    known_keys = grouped_search.known_region_keys(settings)   # 데이터의 지역 이름 목록. 그래프와 기록 다시 만들기가 같은 것을 쓴다
    region_index = v3.region_index_loader(lambda: known_keys)
    fallback_call = None
    if args.judge_fallback_model:
        fb_llm = get_llm(args.judge_fallback_model)   # 서비스와 같은 설정 (제한 시간·재시도)

        def count_fallback(response):
            meta = getattr(response, "usage_metadata", None) or {}
            usage["fallback_input"] += int(meta.get("input_tokens") or 0)
            usage["fallback_output"] += int(meta.get("output_tokens") or 0)
            usage["fallback_calls"] += 1
        try:
            count_fallback(fb_llm.invoke([HumanMessage(content="확인용입니다. '확인'이라고만 답하세요.")]))
            usage["fallback_preflight_calls"] += 1
        except Exception as exc:
            raise SystemExit(f"[중단] 상위 판정 모델 호출이 되지 않습니다 ({type(exc).__name__}). 결과 파일은 만들지 않았습니다.")

        def fallback_call(system_text: str, user_text: str) -> str:
            response = fb_llm.invoke([SystemMessage(content=system_text), HumanMessage(content=user_text)])
            count_fallback(response)
            current.append({"stage": "evidence_fallback", "chars_in": len(system_text) + len(user_text)})
            return str(response.content).strip()
    graph = graph_module.build_graph(grouped_search=search, llm_call=llm_call, graph_lookup=graph_lookup,
                                     judge_fallback_call=fallback_call,
                                     judge_models=(getattr(llm, "model_name", None), args.judge_fallback_model),
                                     region_keys=lambda: known_keys)

    per_question = []
    started = time.time()
    for qid in args.qids:
        q = rows[qid]
        current.clear()
        history = [{"role": t["role"], "content": t["text"]} for t in q.get("history") or []]
        state = {"question": q["question"], "session_id": None, "region": chat_region(q["region"]), "history": history}
        conv = None
        if args.region_memory == "record":
            conv = v3.replay_conversation_region(history, state["region"], region_index())
            state["conversation_region"] = conv
        out = graph.invoke(state)
        exp = q["expected"]
        result = out.get("retrieval_result") or {}
        sources = [s.get("parent_id") for s in out.get("sources") or []]
        kept_titles = [d.get("title") for d in out.get("retrieved_docs") or []]
        answer_inputs = [c["answer_input"] for c in current if c.get("answer_input")]
        rec = {
            "qid": qid, "group_id": q.get("group_id"), "regression_overlap": q.get("regression_overlap"),
            "kind": q.get("variant_kind") or "base", "limit_type": q.get("limit_type"), "eval_type": q["eval_type"],
            "status": q["label"]["status"], "question": q["question"], "history": history, "region": q["region"],
            "intent": out.get("intent"), "search_query": out.get("search_query"),
            "search_region": (result.get("selection") or {}), "choices": out.get("choices"),
            "conversation_region_input": ({**conv, "region": list(conv["region"]) if conv.get("region") else None}
                                          if conv else None),
            "answer_status": out.get("answer_status"), "safety_status": out.get("safety_status"),
            "evidence_verdict": out.get("evidence_verdict"), "relevance": result.get("relevance"),
            "sources": sources, "kept_titles": kept_titles, "answer": out.get("answer"),
            "llm_stages": [c["stage"] for c in current],
            "llm_error": out.get("llm_error"),
            "judge_fallback": (result.get("relevance") or {}).get("fallback"),   # 상위 판정 모델을 썼으면 그 까닭과 결과   # LLM 호출 자체가 실패한 단계 (있으면 그 문항은 성능 측정에서 빼고 봐야 함)
            "graph": result.get("graph"),
            "official_docs": sum(1 for d in out.get("retrieved_docs") or [] if d.get("official")),
        }
        # 전국 안내서 검색 설정이 실제로 켜졌는가 (제외 목록 applied, 순위 방식 vector+keyword) — 평가 필수 확인 항목
        ginfo = result.get("grouped_info") or {}
        if ginfo:
            rec["national_rank"] = ginfo.get("national_rank")
            rec["national_exclusions"] = ginfo.get("national_exclusions")
        cands = result.get("candidates_before_relevance") or []
        section_of = lambda c: str(c.get("chunk_id") or "").split("::")[1] if "::" in str(c.get("chunk_id") or "") else None
        rec["national_candidates"] = [section_of(c) for c in cands if c.get("evidence_group") == "national"]
        rec["national_kept"] = [section_of(c) for c in cands if c.get("evidence_group") == "national" and c.get("kept")]
        # 판정이 관련 있다고 했지만 인용이 원문과 맞지 않아 뺀 문서 (원인 진단용)
        rec["quote_dropped"] = [{k: c.get(k) for k in ("chunk_id", "evidence_group", "why", "quote_unverified")}
                                for c in cands if c.get("dropped")]
        nat_gold = set(exp.get("national_section_ids") or [])
        if q["eval_type"] == "retrieval" and nat_gold and rec["intent"] == "search":
            rec["national_gold_in_candidates"] = bool(nat_gold & set(rec["national_candidates"]))
            rec["national_gold_kept"] = bool(nat_gold & set(rec["national_kept"]))
        if q["eval_type"] == "retrieval":
            gold = set(exp.get("local_policy_ids") or [])
            if exp.get("local_case") == "has_policy":
                rec["gold_in_sources"] = bool(gold & set(sources))
            else:
                rec["local_in_sources_when_none"] = [s for s in sources if str(s).startswith("local:")]
        age_docs = [d.get("title") for d in out.get("retrieved_docs") or [] if AGE_LIMIT.search(str(d.get("text") or ""))]
        if age_docs:
            rec["age_limited_docs"] = age_docs
            rec["age_limit_in_answer_input"] = any(AGE_LIMIT.search(x) for x in answer_inputs)
            answer_text = str(out.get("answer") or "")
            # 나이 제한 사업을 답변에서 아예 언급하지 않았다면 나이를 밝힐 일도 없다 (해당 없음).
            rec["age_limited_doc_mentioned"] = any(mentions_title(answer_text, t) for t in age_docs)
            rec["age_limit_in_answer"] = bool(AGE_LIMIT.search(answer_text))
        per_question.append(rec)
        print(f"{qid:<5} {str(rec['intent']):<8} {str(rec['answer_status']):<15} 판정 {str(rec['evidence_verdict']):<12} "
              f"호출 {rec['llm_stages']} | {q['question'][:26]}", flush=True)

    cost = usage["input"] / 1e6 * PRICE_PER_M["input"] + usage["output"] / 1e6 * PRICE_PER_M["output"]
    if args.judge_fallback_model:
        fp = FALLBACK_PRICES[args.judge_fallback_model]
        cost += usage["fallback_input"] / 1e6 * fp["input"] + usage["fallback_output"] / 1e6 * fp["output"]
    has = [r for r in per_question if "gold_in_sources" in r]
    none = [r for r in per_question if "local_in_sources_when_none" in r]
    age = [r for r in per_question if "age_limited_docs" in r and r["age_limited_doc_mentioned"]]
    age_na = [r["qid"] for r in per_question if "age_limited_docs" in r and not r["age_limited_doc_mentioned"]]
    nat = [r for r in per_question if "national_gold_in_candidates" in r]
    setup_bad = [r["qid"] for r in per_question if r.get("national_rank") is not None and (
        (r.get("national_rank") or {}).get("method") != "vector+keyword"
        or (r.get("national_exclusions") or {}).get("status") != "applied")]
    report = {
        "what": "4차 채팅 전체 흐름 소규모 측정 (의도 확인·묶음별 검색·근거 판정·답변, 실제 LLM). 공식 성능 아님. 답변은 사람이 확인해야 함",
        "manifest": {"name": manifest["name"], "revision": manifest["revision"]}, "data_version": data_version,
        "collection": args.qdrant_collection, "model": getattr(llm, "model_name", None),
        "region_memory": args.region_memory,
        "region_memory_note": ("고정된 이전 대화로 만든 평가 입력. 모든 사용자 말을 검색한 차례로 가정해 기록을 다시 만듦. "
                               "실제 세션의 저장·유실·화면 변경 검증과는 별개" if args.region_memory == "record"
                               else "예전 방식: 대화 글에서 고른 지역을 찾음 (채팅 API 와 다름)"),
        "measured_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "code_sha256": {"script": file_sha256(Path(__file__)),
                        # 판정·의도 지시문이 바뀌면 결과를 같은 조건으로 비교할 수 없으므로 지문을 남긴다
                        "evidence_prompt": hashlib.sha256(evidence_prompt.encode("utf-8")).hexdigest(),
                        "intent_prompt": hashlib.sha256(intent_check.INTENT_PROMPT.encode("utf-8")).hexdigest(),
                        "evidence_check": file_sha256(ROOT / "src/agents/evidence_check.py"),
                        "welfare_retrieval_v3": file_sha256(ROOT / "src/agents/welfare_retrieval_v3.py")},
        "usage": {**usage, "estimated_usd": round(cost, 4), "price_basis": PRICE_PER_M,
                  "judge_fallback_model": args.judge_fallback_model,
                  "fallback_price_basis": FALLBACK_PRICES.get(args.judge_fallback_model or ""), "seconds": round(time.time() - started, 1)},
        "summary": {
            "questions": len(per_question),
            "answer_status": dict(collections.Counter(str(r["answer_status"]) for r in per_question)),
            "gold_in_sources": f"{sum(r['gold_in_sources'] for r in has)}/{len(has)}",
            "no_local_when_none": f"{sum(not r['local_in_sources_when_none'] for r in none)}/{len(none)}",
            "age_limit_in_answer": f"{sum(r['age_limit_in_answer'] for r in age)}/{len(age)}",
            "age_limit_not_applicable": age_na,
            "national_gold_in_candidates": f"{sum(r['national_gold_in_candidates'] for r in nat)}/{len(nat)}",
            "national_gold_kept_after_judge": f"{sum(r['national_gold_kept'] for r in nat)}/{len(nat)}",
            "national_setup_not_applied": setup_bad,   # 비어 있어야 한다 (제외 목록·낱말 검색이 꺼진 문항)
            # 비어 있어야 한다. 실행 중 LLM 호출이 실패한 문항 (사전 점검 뒤 끊긴 경우)
            # 비어 있어야 한다. 상위 판정 모델 장애(판정은 '확인 어려움'으로 끝남)도 포함
            "llm_errors": {r["qid"]: r.get("llm_error") or (r.get("judge_fallback") or {}).get("error")
                           for r in per_question
                           if r.get("llm_error") or (r.get("judge_fallback") or {}).get("result") == "llm_error"},
            "judge_fallback_used": {r["qid"]: r["judge_fallback"] for r in per_question if r.get("judge_fallback")},
            # 새 검증용(final): 주제가 적어 전체 점수로 일반화하지 않는다. 주제별, 3차 회귀 겹침 있음/없음으로 나눠 본다.
            "by_group": breakdown(per_question, lambda r: r.get("group_id")),
            "by_regression_overlap": breakdown(
                [r for r in per_question if r.get("regression_overlap") is not None],
                lambda r: "overlap" if r["regression_overlap"] else "no_overlap"),
        },
        "per_question": per_question,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=1, allow_nan=False) + "\n", encoding="utf-8", newline="\n")
    print("\n요약:", json.dumps(report["summary"], ensure_ascii=False))
    print("사용량:", json.dumps(report["usage"], ensure_ascii=False))
    print("결과 저장:", args.out)


if __name__ == "__main__":
    main()
