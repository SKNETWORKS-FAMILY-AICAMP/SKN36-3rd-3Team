"""pipeline ① '생활 문제 ↔ 정책' 무료 실험: 정책에 이미 붙은 need_tags 를 검색 순위에 섞으면 나아지는가.

LLM 을 쓰지 않는다. 검색 모델(KURE-v1)은 이 PC 에서 돌고, 벡터 파일만 읽는다(DB 에 쓰지 않음).

비교 (모두 '고른 지역 정책' 묶음 안에서 순위만 바꿈, 정책 단위 상위 5개)
  base    : 뜻 비교 점수만 (scripts/eval_v4_retrieval.py 의 split 과 같은 방식)
  rule+w  : 질문에서 낱말 규칙으로 고른 도움 종류(need)가 정책 태그에 있으면 점수 +w
  oracle+w: 문항에 적힌 정답 도움 종류를 대입한 참고 비교 (규칙이 완벽할 때를 흉내, 엄밀한 상한은 아님)

주의
- 지역 정책 묶음은 서비스에서도 뜻 비교(벡터) 검색이라 base 와 같은 방식이다(낱말 BM25 섞기는 전국 안내서 묶음에만).
  다만 여기서는 벡터 파일 전수 비교, 서비스는 Qdrant 질의라 극히 드물게 순위가 다를 수 있다.
- 태그는 2,243개 정책 중 일부에만 있고 needs_review(검토 전) 상태다. 정답 정책에 태그가 없으면 태그를 섞을수록 밀릴 수 있다.
- 가중치 w 는 tune 문항으로만 고르고, 나머지 문항(holdout·final·final2)은 그 값으로 한 번만 잰다.
  나머지 문항도 이미 개발에 쓴 세트라 독립된 최종 검증은 아니다.

  uv run --no-project --python 3.12 --with "sentence-transformers==6.2.0" --with numpy python -I scripts/eval_need_tags.py \
      --vec-dir data/embeddings/nationwide_2026_11_26_6efc3b7671b3 --data-dir data/rag/nationwide_v3 \
      --out data/eval/v4/results/need_tags_experiment_r1.json
"""
from __future__ import annotations

import argparse
import collections
import json
import re
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from eval_v4_retrieval import Index, read_jsonl, search_text  # noqa: E402

FILES = ("life_questions_draft.jsonl", "life_variants_draft.jsonl", "final_questions_draft.jsonl", "final2_questions_draft.jsonl")
WEIGHTS = (0.01, 0.02, 0.03, 0.05, 0.08)
TOP = 5

# 질문 낱말 → 도움 종류. 이 실험을 위해 처음 정한 규칙이며 문항을 보고 고치지 않는다(과적합 방지).
NEED_RULES = {
    "meal_support": r"밥|식사|도시락|반찬|배고|끼니|급식|굶",
    "medical_care": r"병원|치료|의료|진료|수술|아프|아파|틀니|의치|검진|접종|안경|보청기|약값|약을|약 ",
    "financial_support": r"생활비|수당|지원금|용돈|형편|돈이|돈을|돈 |가난|연금|살기 힘",
    "housing": r"집이|집을|집 |주거|수리|이사|월세|전세|도배|장판|화장실",
    "mobility": r"다리|걷|휠체어|이동|교통|택시|버스|외출|보행|거동",
    "energy_support": r"난방|전기|가스|연탄|기름|보일러|냉방|더위|추위|추워|더워",
    "hygiene": r"목욕|이발|미용|머리 깎|빨래|기저귀|위생|씻",
    "dementia_care": r"치매|깜빡|기억",
    "mental_health": r"우울|외로|외롭|마음|불안|잠을 못",
    "daily_care": r"돌봄|돌봐|간병|도와줄|요양|혼자서는",
    "safety": r"안전|넘어|응급|위험",
    "social_participation": r"경로당|여가|모임|친구|배우",
    "employment": r"일자리|일하|취업|일거리",
}


def rule_needs(question: str) -> set[str]:
    return {need for need, pat in NEED_RULES.items() if re.search(pat, question)}


def ranked_local(ix: Index, s: np.ndarray, pool: list[int], boost: dict[str, float]) -> list[str]:
    """정책마다 가장 높은 청크 점수 + (태그가 맞으면 boost) 로 정렬한 정책 ID 목록."""
    best: dict[str, float] = {}
    for i in pool:
        pid = ix.item[i]
        if pid not in best or s[i] > best[pid]:
            best[pid] = float(s[i])
    scored = {pid: v + boost.get(pid, 0.0) for pid, v in best.items()}
    return sorted(scored, key=lambda p: -scored[p])[:TOP]


def hits(ranked: list[str], gold: set[str]) -> dict:
    return {f"hit@{k}": bool(gold & set(ranked[:k])) for k in (1, 3, 5)}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--vec-dir", type=Path, required=True)
    ap.add_argument("--data-dir", type=Path, required=True)
    ap.add_argument("--eval-dir", type=Path, default=Path("data/eval/v4"))
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    if args.out.exists():
        raise SystemExit(f"[중단] 결과 파일이 이미 있습니다: {args.out}")

    questions = []
    for name in FILES:
        for r in read_jsonl(args.eval_dir / name):
            if r.get("eval_type") == "retrieval" and r["expected"].get("local_case") == "has_policy" and r.get("need"):
                questions.append({**r, "_file": name})
    emb = json.loads((args.vec_dir / "embedding_info.json").read_text(encoding="utf-8"))["embedding"]
    from sentence_transformers import SentenceTransformer
    model = SentenceTransformer(emb["model"], revision=emb["revision"], device="cpu")
    ix = Index(args.vec_dir, args.data_dir)

    # 정책별 need_tags (청크 메타데이터)
    tags: dict[str, set[str]] = collections.defaultdict(set)
    for r in read_jsonl(args.data_dir / "policy_chunks.jsonl"):
        tags[r["policy_id"]] |= set(r["metadata"].get("need_tags") or [])

    qv = model.encode([search_text(r).replace("\n", " ") for r in questions], normalize_embeddings=True)
    rows = []
    for r, v in zip(questions, qv):
        s = ix.vec @ v
        key = f"{r['region']['sido']}|{r['region']['sigungu']}"
        pool = [i for i in np.where(ix.is_policy)[0] if key in ix.keys[i]]
        gold = set(r["expected"]["local_policy_ids"])
        pool_pids = {ix.item[i] for i in pool}
        predicted = rule_needs(r["question"])
        row = {
            "qid": r["qid"], "file": r["_file"], "split": r["split"], "question": r["question"], "need": r["need"],
            "rule_needs": sorted(predicted), "rule_correct": r["need"] in predicted,
            "gold_tagged_with_need": any(r["need"] in tags[g] for g in gold),
            "base": hits(ranked_local(ix, s, pool, {}), gold),
        }
        for w in WEIGHTS:
            rb = {p: w for p in pool_pids if tags[p] & predicted}
            ob = {p: w for p in pool_pids if r["need"] in tags[p]}
            row[f"rule+{w}"] = hits(ranked_local(ix, s, pool, rb), gold)
            row[f"oracle+{w}"] = hits(ranked_local(ix, s, pool, ob), gold)
        rows.append(row)

    def summary(sub: list[dict]) -> dict:
        out = {"n": len(sub)}
        for m in ["base"] + [f"{kind}+{w}" for kind in ("rule", "oracle") for w in WEIGHTS]:
            out[m] = {k: sum(x[m][k] for x in sub) for k in ("hit@1", "hit@3", "hit@5")}
        return out

    groups = {"tune": [x for x in rows if x["split"] == "tune"], "others(holdout·final·final2)": [x for x in rows if x["split"] != "tune"]}
    result = {
        "note": "검색만, LLM 없음. 고른 지역 정책 묶음 안 정책 단위 순위(서비스의 지역 묶음도 벡터 검색). oracle 은 정답 need 대입 참고 비교. others 도 개발에 쓴 문항.",
        "weights": WEIGHTS, "need_rules": NEED_RULES,
        "coverage": {
            "questions": len(rows),
            "rule_correct": sum(x["rule_correct"] for x in rows),
            "gold_policy_tagged_with_need": sum(x["gold_tagged_with_need"] for x in rows),
            "policies_with_any_tag": sum(1 for t in tags.values() if t), "policies": len(tags),
        },
        "summary": {g: summary(sub) for g, sub in groups.items()},
        "rows": rows,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")

    cov = result["coverage"]
    print(f"문항 {cov['questions']} | 규칙이 정답 도움 종류를 맞힘 {cov['rule_correct']} | 정답 정책에 그 태그가 있음 {cov['gold_policy_tagged_with_need']}"
          f" | 태그 있는 정책 {cov['policies_with_any_tag']}/{cov['policies']}")
    for g, sm in result["summary"].items():
        print(f"\n[{g}] n={sm['n']}")
        for m in ["base"] + [f"{kind}+{w}" for kind in ("rule", "oracle") for w in WEIGHTS]:
            h = sm[m]
            print(f"  {m:12s} hit@1 {h['hit@1']:2d}  hit@3 {h['hit@3']:2d}  hit@5 {h['hit@5']:2d}")
    print("→", args.out)


if __name__ == "__main__":
    main()
