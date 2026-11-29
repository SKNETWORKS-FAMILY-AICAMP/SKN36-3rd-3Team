"""'우리 집 정보'(가구 정보)를 검색어에 붙이면 맞는 지역 정책을 더 잘 찾는가 — 무료 실험 (LLM 없음, 검색만).

평가용 인물(data/eval/v4/personas.json)의 가구 정보를 사용자가 미리 저장해 둔 프로필이라고 가정한다.
  A 원래 질문            B 원래 질문 + 가구 정보
  C 가구 말을 뺀 질문     D 뺀 질문 + 가구 정보   ← "말로 안 해도 저장된 정보로 찾아 주는가"
P3(부모 대신 알아보는 자녀)는 '내 정보를 쓰면 안 되는' 대조군이라 B·D 를 재지 않고, 붙이면 얼마나 나빠지는지만 따로 본다.

고른 지역 정책 묶음 안의 정책 단위 순위(서비스의 지역 묶음과 같은 뜻 비교 검색)로 hit@1/3/5 를 잰다.

  uv run --no-project --python 3.12 --with "sentence-transformers==6.2.0" --with numpy python -I scripts/eval_household_profile.py \
      --vec-dir data/embeddings/nationwide_2026_11_26_6efc3b7671b3 --data-dir data/rag/nationwide_v3 \
      --out data/eval/v4/results/household_profile_experiment_r1.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from eval_need_tags import hits, ranked_local  # noqa: E402
from eval_v4_retrieval import Index, read_jsonl  # noqa: E402

FILES = ("life_questions_draft.jsonl", "life_variants_draft.jsonl", "final_questions_draft.jsonl",
         "final2_questions_draft.jsonl", "regression_r3_122.jsonl")
# 사용자가 저장해 둘 법한 가구 정보 (인물 설명에서 가구에 관한 사실만, 실험 전에 고정)
PROFILE = {
    "P1": "혼자 사는 80대 어르신",
    "P4": "혼자 사는 70대 어르신",
    "P2": "70대 노인 부부 가구",
    "P5": "70대 노인 부부 가구, 배우자 치매 걱정",
    "P6": "손주를 키우는 70대 조손가정",
}
CONTROL = "P3"   # 부모 대신 알아보는 자녀: 질문 속 사람이 본인이 아님
CONTROL_PROFILE = "혼자 사는 50대"   # 자녀 본인의 정보라고 가정 (붙이면 안 되는 예)
# 질문 속 가구 말 (C·D 용으로 뺄 말). 실험 전에 고정.
HOUSEHOLD_WORDS = re.compile(r"혼자\s*(?:사는데|살아서|사니까|사는|살아|살고)\s*[,.]?\s*|홀로\s*사는\s*|영감이\s*|집사람이\s*|우리\s*부부[가는]?\s*")


def with_profile(question: str, profile: str) -> str:
    return f"{question} ({profile})"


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

    seen, qs = set(), []
    for name in FILES:
        for r in read_jsonl(args.eval_dir / name):
            exp = r.get("expected") or {}
            if r.get("eval_type") != "retrieval" or exp.get("local_case") != "has_policy" or r.get("history"):
                continue
            pid = r.get("persona_id")
            if pid not in PROFILE and pid != CONTROL:
                continue
            key = (r["question"], r["region"]["sido"], r["region"]["sigungu"])
            if key in seen:
                continue
            seen.add(key)
            qs.append(r)

    emb = json.loads((args.vec_dir / "embedding_info.json").read_text(encoding="utf-8"))["embedding"]
    from sentence_transformers import SentenceTransformer
    model = SentenceTransformer(emb["model"], revision=emb["revision"], device="cpu")
    ix = Index(args.vec_dir, args.data_dir)

    variants = []
    for r in qs:
        q = r["question"].strip()
        stripped = HOUSEHOLD_WORDS.sub("", q).strip() or q
        prof = PROFILE.get(r["persona_id"], CONTROL_PROFILE)
        variants.append({"A": q, "B": with_profile(q, prof), "C": stripped, "D": with_profile(stripped, prof)})
    texts = [v[k] for v in variants for k in "ABCD"]
    vecs = model.encode(texts, normalize_embeddings=True)

    rows = []
    for n, (r, v) in enumerate(zip(qs, variants)):
        key = f"{r['region']['sido']}|{r['region']['sigungu']}"
        pool = [i for i in np.where(ix.is_policy)[0] if key in ix.keys[i]]
        gold = set(r["expected"]["local_policy_ids"])
        row = {"qid": r["qid"], "persona": r["persona_id"], "question": v["A"], "stripped": v["C"],
               "had_household_words": v["A"] != v["C"]}
        for j, k in enumerate("ABCD"):
            s = ix.vec @ vecs[n * 4 + j]
            row[k] = hits(ranked_local(ix, s, pool, {}), gold)
        rows.append(row)

    def summary(sub):
        return {"n": len(sub), **{k: {m: sum(x[k][m] for x in sub) for m in ("hit@1", "hit@3", "hit@5")} for k in "ABCD"}}

    groups = {
        "프로필 대상(P1·P2·P4·P5)": [x for x in rows if x["persona"] != CONTROL],
        "그중 질문에 가구 말이 있던 것": [x for x in rows if x["persona"] != CONTROL and x["had_household_words"]],
        "대조군 P3(붙이면 안 되는 경우)": [x for x in rows if x["persona"] == CONTROL],
    }
    result = {"note": "검색만, LLM 없음. 지역 정책 묶음 안 정책 단위 순위. 평가 문항은 개발에 쓴 문항이라 독립 검증 아님.",
              "profiles": PROFILE, "control_profile": CONTROL_PROFILE, "summary": {g: summary(s) for g, s in groups.items()}, "rows": rows}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    labels = {"A": "원래 질문", "B": "원래+가구 정보", "C": "가구 말 뺀 질문", "D": "뺀 질문+가구 정보"}
    for g, sm in result["summary"].items():
        print(f"\n[{g}] n={sm['n']}")
        for k in "ABCD":
            h = sm[k]
            print(f"  {k} {labels[k]:14s} hit@1 {h['hit@1']:2d}  hit@3 {h['hit@3']:2d}  hit@5 {h['hit@5']:2d}")
    changed = [x for x in rows if x["persona"] != CONTROL and (x["A"] != x["B"] or x["C"] != x["D"])]
    print("\n바뀐 문항:")
    for x in changed:
        print(f"  {x['qid']} {x['persona']} A{int(x['A']['hit@1'])}{int(x['A']['hit@3'])} B{int(x['B']['hit@1'])}{int(x['B']['hit@3'])}"
              f" C{int(x['C']['hit@1'])}{int(x['C']['hit@3'])} D{int(x['D']['hit@1'])}{int(x['D']['hit@3'])} | {x['question'][:40]}")
    print("→", args.out)


if __name__ == "__main__":
    main()
