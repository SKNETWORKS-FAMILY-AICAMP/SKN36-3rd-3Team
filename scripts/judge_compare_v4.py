"""판정 단계만 두 모델로 비교한다 (검색 결과를 고정한 채 같은 판정 입력을 여러 번 넣는다).

왜: 새 검증 문항 재측정에서 판정 결과가 실행마다 흔들렸다(문서 번호 누락 형식 오류, 시설 수납 기준·영아 기저귀 오채택,
인용 이어 붙이기). 흔들림이 판정 모델 때문인지 지시문 때문인지 가리려고, 검색·장부 조회는 LLM 없이 한 번만 돌려
판정 입력을 고정하고 판정만 모델별로 반복한다 (Codex 권장, 2026-11-29).

- 검색어: 앞선 측정 결과 파일(--query-from)의 search_query 를 그대로 쓴다 (의도 확인 LLM 을 다시 부르지 않음).
- 판정: 서비스와 같은 함수(_judge_v3)를 부른다. 형식 오류 재질문도 서비스와 같이 동작한다.
- 기록: 형식 오류·재질문·판정 결과, 정답(지역·전국) 유지, 조심해야 할 문서(다른 지역·방해·오독 사례 절) 채택.

  HF_HUB_OFFLINE=1 uv run --no-project --python 3.12 --with "sentence-transformers==6.2.0" --with qdrant-client \
      --with langchain-openai --with python-dotenv --with langgraph --with neo4j python -I scripts/judge_compare_v4.py \
      data/eval/v4/final_questions_draft.jsonl --data-dir <청크 폴더> --manifest data/eval/v4/manifests/v4-eval-0.4_r1.json \
      --qdrant-collection welfare_chunks_v3_6efc3b7671b3 --graph-env-prefix NEO4J_V3 \
      --query-from data/eval/v4/results/<앞선 결과>.json --qids F001 F002 --models gpt-4.1-mini gpt-4.1 --repeats 3 \
      --max-calls 60 --out data/eval/v4/results/<이름>.json
"""
from __future__ import annotations

import argparse
import collections
import datetime
import hashlib
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from eval_v4_relevance import chat_region  # noqa: E402
from eval_v4_retrieval import file_sha256, read_jsonl  # noqa: E402

# 달러 / 100만 토큰 (입력, 출력). 2026-11 기준 공개 가격으로 적은 추정값
PRICES = {"gpt-4.1-mini": (0.4, 1.6), "gpt-4.1": (2.0, 8.0)}
# 이번 재측정에서 오독된 안내서 절 (이용자 혜택이 아닌데 근거로 쓰임)
MISREAD_SECTIONS = {
    "elderly_welfare_2026_vol2_p0421_01": "장기요양기관 비급여·실비 수납 기준 (기저귀 실비를 지원으로 오독)",
    "elderly_welfare_2026_vol2_p0060_01": "노인의료복지시설 입소자 비용 수납 (기저귀 위생재료비 추가 수납)",
    "welfare_services_2026_p0122_01": "저소득층 기저귀·조제분유 지원 (영아 대상)",
    "elderly_welfare_2026_vol1_p0243_02": "경로우대 추진연혁 (1982년 시내버스 무료 기록)",
}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="판정 단계만 모델별 반복 비교")
    ap.add_argument("files", type=Path, nargs="+")
    ap.add_argument("--data-dir", type=Path, required=True)
    ap.add_argument("--manifest", type=Path, required=True)
    ap.add_argument("--qdrant-collection", required=True)
    ap.add_argument("--qdrant-url", default="http://localhost:6333")
    ap.add_argument("--graph-env-prefix")
    ap.add_argument("--query-from", type=Path, required=True, help="search_query 를 가져올 앞선 측정 결과")
    ap.add_argument("--qids", nargs="+", required=True)
    ap.add_argument("--models", nargs="+", required=True)
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--fallback-model", help="기본 판정이 형식·내용 문제로 실패했을 때만 쓰는 상위 판정 모델 (서비스 결정 C)")
    ap.add_argument("--max-calls", type=int, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--prepare-only", action="store_true", help="LLM 없이 판정 입력 고정까지만 확인하고 끝낸다 (결과 파일 없음)")
    args = ap.parse_args()
    if args.out.exists():
        raise SystemExit(f"[중단] 결과 파일이 이미 있습니다: {args.out}")
    unknown = [m for m in [*args.models, *([args.fallback_model] if args.fallback_model else [])] if m not in PRICES]
    if unknown:
        raise SystemExit(f"[중단] 가격을 모르는 모델: {unknown}")
    # 판정은 형식 오류 때 한 번 더 물으므로 판정 1회당 최대 2번 + 모델별 사전 점검 1번
    per_judgement = 3 if args.fallback_model else 2   # 기본 판정 2번(형식 오류 재질문) + 상위 판정 1번
    worst = len(args.qids) * len(args.models) * args.repeats * per_judgement + len(args.models) + bool(args.fallback_model)
    if worst > args.max_calls:
        raise SystemExit(f"[중단] 최대 호출 {worst}회가 상한 {args.max_calls}을 넘습니다.")

    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    frozen = {e["file"]: e["sha256"] for e in manifest["files"]}
    rows = {}
    for path in args.files:
        if frozen.get(path.name) != file_sha256(path):
            raise SystemExit(f"[중단] 고정 기록과 다른 파일입니다: {path.name}")
        rows.update({r["qid"]: r for r in read_jsonl(path)})
    prior = {q["qid"]: q for q in json.loads(args.query_from.read_text(encoding="utf-8"))["per_question"]}
    missing = [q for q in args.qids if q not in rows or not (prior.get(q) or {}).get("search_query")]
    if missing:
        raise SystemExit(f"[중단] 문항 또는 앞선 검색어가 없음: {missing}")
    data_version = json.loads((args.data_dir / "release_manifest.json").read_text(encoding="utf-8"))["data_version"]

    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    from langchain_core.messages import HumanMessage, SystemMessage
    from src.generation.llm import get_llm

    from src.agents import welfare_retrieval_v3 as v3
    from src.agents.evidence_check import EVIDENCE_PROMPT_V3, _judge_v3
    from src.retrieval import grouped_search
    from src.retrieval.config import load_settings

    settings = load_settings({"RAG_RETRIEVAL_MODE": "v3", "QDRANT_COLLECTION": args.qdrant_collection,
                              "RAG_DATA_VERSION": data_version, "QDRANT_URL": args.qdrant_url})
    lookup = None
    if args.graph_env_prefix:
        import os
        from src.retrieval.graph_v3 import GraphLookup, load_graph_settings
        lookup = GraphLookup(load_graph_settings(data_version, os.environ, prefix=args.graph_env_prefix))
    known = grouped_search.known_region_keys(settings)
    index = v3.region_index_loader(lambda: known)

    def search(question, selection, **kwargs):
        return grouped_search.search_grouped(question, selection, settings=settings, exact=True, **kwargs)

    retrieve = v3.make_grouped_retrieval_node(search, region_keys=lambda: known)
    enrich = v3.make_graph_enrich_node(lookup)

    # 1) 판정 입력 고정 (LLM 없음)
    fixed = {}
    for qid in args.qids:
        q = rows[qid]
        state = {"question": q["question"], "session_id": None, "region": chat_region(q["region"]), "history": [],
                 "search_query": prior[qid]["search_query"]}
        state["conversation_region"] = v3.replay_conversation_region([], state["region"], index())
        state.update(retrieve(state))
        state.update(enrich(state))
        captured = []

        def capture(system_text, user_text, _c=captured):
            _c.append(user_text)
            raise RuntimeError("capture only")
        try:
            _judge_v3(state, state["retrieval_result"], state["retrieved_docs"], capture)
        except Exception:
            pass
        if not captured:
            raise SystemExit(f"[중단] {qid}: 판정 입력을 만들지 못함 (검색 결과 없음?)")
        fixed[qid] = (state, hashlib.sha256(captured[0].encode("utf-8")).hexdigest())
        print(f"{qid} 판정 입력 고정: 문서 {len(json.loads(captured[0])['documents'])}개, sha {fixed[qid][1][:12]}", flush=True)

    if args.prepare_only:
        print("판정 입력 고정만 확인했습니다 (LLM 호출 없음, 결과 파일 없음).")
        return

    # 2) 모델별 반복
    usage = {m: collections.Counter() for m in args.models}
    fb_key = f"{args.fallback_model} (fallback)" if args.fallback_model else None
    fallback = None
    if args.fallback_model:
        usage[fb_key] = collections.Counter()
        fb_llm = get_llm(args.fallback_model)

        def count_fb(response):
            meta = getattr(response, "usage_metadata", None) or {}
            usage[fb_key]["input"] += int(meta.get("input_tokens") or 0)
            usage[fb_key]["output"] += int(meta.get("output_tokens") or 0)
            usage[fb_key]["calls"] += 1
        try:
            count_fb(fb_llm.invoke([HumanMessage(content="확인용입니다. '확인'이라고만 답하세요.")]))
        except Exception as exc:
            raise SystemExit(f"[중단] {args.fallback_model} 호출이 되지 않습니다 ({type(exc).__name__}). 결과 파일은 만들지 않았습니다.")

        def fallback(system_text, user_text):
            response = fb_llm.invoke([SystemMessage(content=system_text), HumanMessage(content=user_text)])
            count_fb(response)
            return str(response.content).strip()
    runs = []
    started = time.time()
    for model in args.models:
        llm = get_llm(model)   # 서비스와 같은 설정 (제한 시간·재시도)

        def count(response, m=model):
            meta = getattr(response, "usage_metadata", None) or {}
            usage[m]["input"] += int(meta.get("input_tokens") or 0)
            usage[m]["output"] += int(meta.get("output_tokens") or 0)
            usage[m]["calls"] += 1
        try:
            count(llm.invoke([HumanMessage(content="확인용입니다. '확인'이라고만 답하세요.")]))
        except Exception as exc:
            raise SystemExit(f"[중단] {model} 호출이 되지 않습니다 ({type(exc).__name__}). 결과 파일은 만들지 않았습니다.")
        seen_inputs = set()

        def judge(system_text, user_text, _llm=llm, _seen=seen_inputs):
            assert system_text == EVIDENCE_PROMPT_V3
            _seen.add(hashlib.sha256(user_text.encode("utf-8")).hexdigest())
            response = _llm.invoke([SystemMessage(content=system_text), HumanMessage(content=user_text)])
            count(response)
            return str(response.content).strip()

        for qid in args.qids:
            q, (state, sha) = rows[qid], fixed[qid]
            exp = q["expected"]
            gold_local, gold_nat = set(exp.get("local_policy_ids") or []), set(exp.get("national_section_ids") or [])
            watch = {i: "다른 지역(must_not)" for i in exp.get("must_not_ids") or []}
            watch.update({i: "방해 정책(distractor)" for i in exp.get("distractor_ids") or []})
            watch.update(MISREAD_SECTIONS)
            for rep in range(1, args.repeats + 1):
                before = usage[model]["calls"]
                out = _judge_v3(state, state["retrieval_result"], state["retrieved_docs"], judge, fallback,
                                (model, args.fallback_model))
                rel = (out.get("retrieval_result") or {}).get("relevance") or {}
                kept = [d.get("parent_id") or d.get("policy_id") for d in out.get("retrieved_docs") or []] \
                    if rel.get("status") == "judged" else []
                runs.append({
                    "model": model, "qid": qid, "repeat": rep, "input_sha256": sha,
                    "verdict": out.get("evidence_verdict"), "relevance_status": rel.get("status"),
                    "fallback": rel.get("fallback"), "judge_model": rel.get("judge_model"),
                    "failure_reason": rel.get("reason"), "retried": bool(rel.get("retried")),
                    "format_errors": [a["error"] for a in (rel.get("attempts") or rel.get("retried") or [])],
                    "quote_mismatch": rel.get("quote_mismatch"), "kept": kept,
                    "gold_local_kept": bool(gold_local & set(kept)) if gold_local else None,
                    "gold_national_kept": bool(gold_nat & set(kept)) if gold_nat else None,
                    "watch_kept": {i: watch[i] for i in kept if i in watch},
                    "calls": usage[model]["calls"] - before,
                })
                r = runs[-1]
                print(f"{model:<13} {qid} #{rep} {str(r['verdict']):<12} {str(r['failure_reason'] or ''):<14} "
                      f"상위판정 {(r['fallback'] or {}).get('result', '-'):<8} "
                      f"재질문 {r['retried']!s:<5} 지역 {r['gold_local_kept']} 전국 {r['gold_national_kept']} "
                      f"주의 {list(r['watch_kept'])}", flush=True)
        if len(seen_inputs) != len(args.qids):
            raise SystemExit(f"[중단] {model}: 판정 입력이 문항 수와 다름 (고정 실패)")

    summary = {}
    for model in args.models:
        rs = [r for r in runs if r["model"] == model]
        pin, pout = PRICES[model]
        u = usage[model]
        loc = [r for r in rs if r["gold_local_kept"] is not None]
        nat = [r for r in rs if r["gold_national_kept"] is not None]
        summary[model] = {
            "judgements": len(rs),
            "failed": sum(r["relevance_status"] == "failed" for r in rs),
            "failed_reasons": dict(collections.Counter(r["failure_reason"] for r in rs if r["failure_reason"])),
            "retried_then_ok": sum(r["retried"] for r in rs),
            "fallback_used": dict(collections.Counter((r["fallback"] or {}).get("result") for r in rs if r["fallback"])),
            "gold_local_kept": f"{sum(r['gold_local_kept'] for r in loc)}/{len(loc)}",
            "gold_national_kept": f"{sum(r['gold_national_kept'] for r in nat)}/{len(nat)}",
            "watch_kept_runs": sum(bool(r["watch_kept"]) for r in rs),
            "watch_kept": dict(collections.Counter(i for r in rs for i in r["watch_kept"])),
            "usage": {**u, "estimated_usd": round(u["input"] / 1e6 * pin + u["output"] / 1e6 * pout, 4)},
        }
    if fb_key:
        pin, pout = PRICES[args.fallback_model]
        u = usage[fb_key]
        summary[fb_key] = {"usage": {**u, "estimated_usd": round(u["input"] / 1e6 * pin + u["output"] / 1e6 * pout, 4)}}
    report = {
        "what": "판정 단계만 모델별 반복 비교 (검색·장부 결과 고정). 개발용 진단이며 공식 성능 아님",
        "manifest": {"name": manifest["name"], "revision": manifest["revision"]}, "data_version": data_version,
        "query_from": str(args.query_from), "repeats": args.repeats, "fallback_model": args.fallback_model,
        "prices_per_m": {m: PRICES[m] for m in [*args.models, *([args.fallback_model] if args.fallback_model else [])]},
        "measured_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "code_sha256": {"script": file_sha256(Path(__file__)),
                        "evidence_check": file_sha256(ROOT / "src/agents/evidence_check.py"),
                        "welfare_retrieval_v3": file_sha256(ROOT / "src/agents/welfare_retrieval_v3.py")},
        "seconds": round(time.time() - started, 1),
        "summary": summary, "runs": runs,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print("\n요약:", json.dumps(summary, ensure_ascii=False, indent=1))
    print("결과 저장:", args.out)


if __name__ == "__main__":
    main()
