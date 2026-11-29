"""N1(단순 조건) 표본 30건을 고른다. LLM 을 쓰지 않고, 같은 데이터면 늘 같은 30건이 나온다.

정책의 '지원 대상'(target_text)과 '선정 기준'(selection_criteria_text) 원문을 보고 유형별로 나눈 뒤
유형마다 정해진 수만큼 고정 시드로 뽑는다. 정답표(gold)는 이 표본을 사람이 읽고 만든다.

  uv run --no-project --python 3.12 python -X utf8 scripts/n1_select_sample.py \
      --data-dir data/rag/nationwide_v3 --out data/graph_n1/sample_v1/sample_policies.jsonl
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
from pathlib import Path

SEED = 20261129
MAX_CHARS = 1500  # 정답표를 사람이 손으로 만들 수 있는 길이로 제한 (긴 정책은 이번 표본에서 뺌, 한계로 기록)

# 꼭 넣는 정책: 예전에 답변이 틀렸거나 안내서 예시로 쓰는 정책
FIXED = {
    "local:WLF00000891": "fixed_g003",  # 사망 참전유공자 배우자 복지수당 (본인/배우자 혼동 G003)
    "local:WLF00006717": "fixed_guide",  # 광주시 노인 목욕 및 이·미용권 지원 (전환 안내서 예시)
}

# 유형은 위에서부터 먼저 맞는 하나로만 정한다
STRATA = [
    ("complex", 5, lambda t: re.search(r"또는|중 하나|어느 하나", t) and re.search(r"제외|다만|단[,\s]", t)),
    ("family", 3, lambda t: re.search(r"배우자|유족|유가족|자녀|손자녀|부양", t)),
    ("income", 6, lambda t: re.search(r"수급자|차상위|중위소득", t)),
    ("target_group", 5, lambda t: re.search(r"장애|보훈|국가유공|참전|한부모|조손|독거|치매", t)),
    ("age_simple", 7, lambda t: re.search(r"\d+\s*세", t)),
    ("none", 2, lambda t: True),
]


def source_text(m: dict) -> str:
    return f"{m.get('target_text') or ''}\n{m.get('selection_criteria_text') or ''}"


def source_hash(m: dict) -> str:
    return hashlib.sha256(source_text(m).encode("utf-8")).hexdigest()[:16]


def stratum(text: str) -> str:
    for name, _, match in STRATA:
        if match(text):
            return name
    return "none"


def select(meta: list[dict]) -> list[dict]:
    by_id = {m["policy_id"]: m for m in meta}
    picked = [(by_id[pid], why) for pid, why in FIXED.items()]
    pool: dict[str, list[dict]] = {name: [] for name, _, _ in STRATA}
    for m in meta:
        if m["policy_id"] in FIXED:
            continue
        text = source_text(m)
        if len(text) > MAX_CHARS or not text.strip():
            continue
        if "노년" not in (m.get("life_stage_tags") or []):  # 이 서비스는 어르신 대상
            continue
        pool[stratum(text)].append(m)
    rng = random.Random(SEED)
    for name, count, _ in STRATA:
        candidates = sorted(pool[name], key=lambda m: m["policy_id"])
        picked += [(m, name) for m in rng.sample(candidates, min(count, len(candidates)))]
    return [
        {
            "policy_id": m["policy_id"],
            "title": m.get("title"),
            "stratum": why,
            "source_hash": source_hash(m),
            "target_text": m.get("target_text") or "",
            "selection_criteria_text": m.get("selection_criteria_text") or "",
            "life_stage_tags": m.get("life_stage_tags") or [],
            "target_group_tags": m.get("target_group_tags") or [],
        }
        for m, why in picked
    ]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default="data/rag/nationwide_v3")
    ap.add_argument("--out", default="data/graph_n1/sample_v1/sample_policies.jsonl")
    args = ap.parse_args()
    data_dir = Path(args.data_dir)
    manifest = json.loads((data_dir / "release_manifest.json").read_text(encoding="utf-8"))
    meta = [json.loads(l) for l in (data_dir / "policy_metadata_input.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    rows = select(meta)
    version = manifest.get("data_version") or manifest.get("version")
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps({"data_version": version, **r}, ensure_ascii=False) + "\n")
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["stratum"]] = counts.get(r["stratum"], 0) + 1
    print(f"표본 {len(rows)}건 → {out} (데이터 버전 {version})", counts)


if __name__ == "__main__":
    main()
