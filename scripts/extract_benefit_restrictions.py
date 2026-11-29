"""pipeline ④(작게): 정책 원문에서 '다른 지원과 함께 받기 제한' 문장을 LLM 으로 찾는다.

규칙으로 후보만 넓게 고르고(무료), 판단과 문장 경계는 LLM(gpt-4.1-mini)이 한다. 형식은 JSON 스키마로 고정(strict).
결과는 원문 그대로의 문장만 쓴다: 문장이 원문 칸에 글자 그대로 없거나, 겹치는 지원 이름이 그 문장 안에 없으면 버린다.
정책끼리 자동으로 잇지 않는다(이름이 비슷한 다른 정책과 잘못 이으면 틀린 안내가 됨). Neo4j 적재는 따로 승인.

  # 미리보기 (호출 없음): 후보 수·예상 비용
  uv run --no-project --python 3.12 --with openai --with python-dotenv --with tiktoken python -X utf8 scripts/extract_benefit_restrictions.py --dry-run
  # 서버용 파일 만들기 (LLM 없음)
  ... --build-accepted full
  # 시험 30건 (비용 발생)
  ... --execute --run-id pilot --offset 0 --limit 30
  # 나머지
  ... --execute --run-id rest --offset 30
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import time
from pathlib import Path

EXTRACTION_VERSION = "restrict-0.2"  # 0.1 시험 30건 대조 뒤: N년 이내 지원받은 자 유형, 이름 규칙, 긴 문장·중복 정리
MODEL = "gpt-4.1-mini"
PRICE = (0.40, 1.60)  # 1백만 토큰당 달러 (추정치)
SEED = 20261129
FIELDS = ("target_text", "selection_criteria_text", "benefit_text", "application_text")
FIELD_KO = {"target_text": "지원 대상", "selection_criteria_text": "선정 기준", "benefit_text": "지원 내용", "application_text": "신청 방법"}
# 후보만 넓게 고른다 (놓치지 않는 쪽). 실제 판단은 LLM.
BROAD = re.compile(r"중복|동시\s*(?:지원|수급|신청)|병행|감액|(?:지급|지원|수급|수혜)\s*받(?:는|고 있는|은)\s*(?:자|사람|분|가구|경우)|유사\s*(?:사업|서비스)|타\s*(?:사업|기관|지자체)")
KINDS = ("중복 불가", "받는 사람 제외", "감액", "기타")
QUOTE_MAX = 200  # 이보다 긴 인용은 표·여러 항목이 섞인 경우가 많아 화면에 보이지 않게 버림

SYSTEM = """너는 한국 복지정책 원문에서 '다른 지원과 함께 받을 수 없거나 제한되는 조건'만 찾아 원문 그대로 옮기는 담당이다.
받을 수 있다/없다를 판단하지 않는다. 원문에 없는 내용은 만들지 않는다.

[찾는 것] 이 정책을 받으려는 사람이 **다른 지원·사업·수당·급여**를 이미 받고 있거나 받은 적이 있으면
- 함께 받을 수 없음 (예: "보훈예우수당과 중복 불가", "타 사업 중복지원 대상자 제외")
- 대상에서 빠짐 (예: "참전명예수당을 지급받는 사람은 제외", "유사 서비스를 받는 자 제외")
- 금액이 줄어듦 (예: "기초연금 수급자는 감액")
- 일정 기간 안에 다른 법령·사업으로 같은 종류 지원을 받았으면 빠짐 (예: "5년 이내 「의료급여법」에 따라 지원받은 자 제외")
[찾지 않는 것]
- 다른 지원과 상관없는 일반 제외 (시설 입소자, 소득 기준 초과, 나이 미달 등)
- 같은 지원 안에서의 횟수·인원 제한 (예: "한 세대 2명 이상이어도 중복지원 불가", "연 1회")
- 신청 절차, 서류

[출력 규칙]
- quote: 원문 칸에서 **글자 하나 바꾸지 않고 그대로 복사한 연속된 부분**. 띄어쓰기·기호·오타도 그대로. 제한의 대상(다른 지원 이름)과 제한 말(중복 불가·제외·감액 등)이 함께 들어가게 자른다. 요약·이어 붙이기 금지.
- field: quote 를 가져온 칸 (target_text / selection_criteria_text / benefit_text / application_text)
- other_benefit: quote 안에서 **함께 받을 수 없는 그 지원·사업의 이름**을 quote 글자 그대로. 자격 조건(예: '기초연금수급자로서 …')을 이름으로 적지 않는다. 이름이 없고 '타 사업', '유사 서비스'처럼 적혀 있으면 그 말 그대로.
- quote 는 짧게: 제한 하나를 담은 문장·구절만 (표 전체나 여러 항목을 이어 붙이지 않음).
- kind: "중복 불가" / "받는 사람 제외" / "감액" / "기타"
- 같은 내용이 여러 칸에 반복되면 한 번만 (가장 완전한 칸).
- 해당하는 것이 없으면 has_restriction=false, restrictions=[].
"""

SCHEMA = {
    "name": "benefit_restrictions",
    "strict": True,
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "required": ["has_restriction", "restrictions"],
        "properties": {
            "has_restriction": {"type": "boolean"},
            "restrictions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["field", "quote", "other_benefit", "kind"],
                    "properties": {
                        "field": {"type": "string", "enum": list(FIELDS)},
                        "quote": {"type": "string"},
                        "other_benefit": {"type": "string"},
                        "kind": {"type": "string", "enum": list(KINDS)},
                    },
                },
            },
        },
    },
}


def load_policies(data_dir: Path) -> tuple[str, list[dict]]:
    version = json.loads((data_dir / "release_manifest.json").read_text(encoding="utf-8"))["data_version"]
    rows = [json.loads(l) for l in (data_dir / "policy_metadata_input.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    return version, rows


def candidates(rows: list[dict]) -> list[dict]:
    """후보를 정책 ID 순으로 고른 뒤 고정 시드로 섞는다 (시험 30건 = 앞 30건, 같은 데이터면 늘 같음)."""
    cands = sorted((r for r in rows if any(BROAD.search(r.get(f) or "") for f in FIELDS)), key=lambda r: r["policy_id"])
    random.Random(SEED).shuffle(cands)
    return cands


def source_hash(r: dict) -> str:
    return hashlib.sha256("\n".join(r.get(f) or "" for f in FIELDS).encode("utf-8")).hexdigest()[:16]


def user_text(r: dict) -> str:
    return json.dumps({"title": r.get("title"), **{f: r.get(f) or "" for f in FIELDS}}, ensure_ascii=False)


def prompt_hash() -> str:
    return hashlib.sha256((EXTRACTION_VERSION + SYSTEM + json.dumps(SCHEMA, ensure_ascii=False)).encode("utf-8")).hexdigest()[:12]


def check(r: dict, content: dict) -> tuple[list[dict], list[str]]:
    """원문 그대로인 항목만 남긴다. 버린 까닭을 함께 돌려준다."""
    kept, dropped = [], []
    seen = set()
    for it in content.get("restrictions") or []:
        field, quote, other = it.get("field"), it.get("quote") or "", it.get("other_benefit") or ""
        src = r.get(field) or ""
        if field not in FIELDS or not quote.strip() or quote not in src:
            dropped.append(f"원문에 글자 그대로 없음: {quote[:40]!r}")
            continue
        if other and other not in quote:
            dropped.append(f"지원 이름이 문장 안에 없음: {other[:20]!r}")
            continue
        if it.get("kind") not in KINDS:
            dropped.append("종류 값 이상")
            continue
        if len(quote) > QUOTE_MAX:
            dropped.append(f"인용이 너무 김({len(quote)}자)")
            continue
        # 같은 문장이 두 칸에 반복되면 하나만 (앞의 ※·*·- 기호와 띄어쓰기는 무시하고 비교)
        key = re.sub(r"[\s※*\-·•]+", "", quote)
        if key in seen:
            continue
        seen.add(key)
        kept.append({"field": field, "quote": quote, "other_benefit": other, "kind": it["kind"]})
    return kept, dropped


def count_tokens(text: str) -> int:
    try:
        import tiktoken
        return len(tiktoken.get_encoding("o200k_base").encode(text))
    except Exception:
        return len(text)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default="data/rag/nationwide_v3")
    ap.add_argument("--out-dir", default="data/derived/benefit_restrictions")
    ap.add_argument("--run-id", default="pilot")
    ap.add_argument("--offset", type=int, default=0)
    ap.add_argument("--limit", type=int, default=0, help="0 이면 offset 뒤 전부")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--execute", action="store_true")
    g.add_argument("--build-accepted", metavar="RUN_ID", help="검사 통과 결과로 서버용 accepted.jsonl 만들기 (LLM 없음)")
    args = ap.parse_args()

    version, rows = load_policies(Path(args.data_dir))
    if args.build_accepted:
        print("→", build_accepted(Path(args.out_dir), version, args.build_accepted, Path(args.data_dir)))
        return
    cands = candidates(rows)
    batch = cands[args.offset: args.offset + args.limit] if args.limit else cands[args.offset:]
    inp = sum(count_tokens(SYSTEM) + count_tokens(user_text(r)) + 300 for r in batch)
    out = 250 * len(batch)
    print(f"후보 {len(cands)}건 중 이번 {len(batch)}건 (offset {args.offset}) | 입력 약 {inp:,} 토큰 → 약 ${inp / 1e6 * PRICE[0] + out / 1e6 * PRICE[1]:.3f}"
          f" | 프롬프트 지문 {prompt_hash()} | 통신 재시도 없음")
    if args.dry_run:
        return

    from dotenv import load_dotenv
    from openai import OpenAI
    load_dotenv()
    if not os.getenv("OPENAI_API_KEY"):
        raise SystemExit("OPENAI_API_KEY 가 없습니다.")
    client = OpenAI(timeout=60, max_retries=0)
    run_dir = Path(args.out_dir) / version / args.run_id
    if run_dir.exists():
        raise SystemExit(f"{run_dir} 가 이미 있습니다 (덮어쓰기 방지).")
    run_dir.mkdir(parents=True)
    meta = {"extraction_version": EXTRACTION_VERSION, "model": MODEL, "prompt_hash": prompt_hash(), "run_id": args.run_id, "data_version": version}
    used_in = used_out = 0
    failures, done = [], 0
    with (run_dir / "results.jsonl").open("w", encoding="utf-8", newline="\n") as fo, \
            (run_dir / "raw_responses.jsonl").open("w", encoding="utf-8", newline="\n") as fr:
        try:
            for r in batch:
                t0 = time.time()
                raw = {"policy_id": r["policy_id"]}
                content: dict = {}
                try:
                    resp = client.chat.completions.create(
                        model=MODEL, temperature=0,
                        messages=[{"role": "system", "content": SYSTEM}, {"role": "user", "content": user_text(r)}],
                        response_format={"type": "json_schema", "json_schema": SCHEMA},
                    )
                    text = resp.choices[0].message.content or ""
                    used_in += resp.usage.prompt_tokens
                    used_out += resp.usage.completion_tokens
                    raw.update(text=text, usage={"in": resp.usage.prompt_tokens, "out": resp.usage.completion_tokens})
                    content = json.loads(text)
                except Exception as exc:  # 오류 본문은 키 일부가 섞일 수 있어 종류·상태 코드만
                    code = getattr(exc, "status_code", None)
                    err = type(exc).__name__ + (f" (status {code})" if code else "")
                    failures.append({"policy_id": r["policy_id"], "error": err})
                    raw["error"] = err
                kept, dropped = check(r, content)
                fo.write(json.dumps({"policy_id": r["policy_id"], "title": r.get("title"), "source_hash": source_hash(r), **meta,
                                     "llm_has_restriction": content.get("has_restriction"), "restrictions": kept, "dropped": dropped,
                                     "failed": "error" in raw}, ensure_ascii=False) + "\n")
                raw["seconds"] = round(time.time() - t0, 2)
                fr.write(json.dumps(raw, ensure_ascii=False) + "\n")
                fo.flush()
                fr.flush()
                done += 1
                print(f"  {r['policy_id']} 제한 {len(kept)}개" + (f" (버림 {len(dropped)})" if dropped else "") + (" 실패" if "error" in raw else ""))
        finally:
            summary = {**meta, "offset": args.offset, "planned": len(batch), "completed": done, "failures": failures,
                       "input_tokens": used_in, "output_tokens": used_out,
                       "cost_usd": round(used_in / 1e6 * PRICE[0] + used_out / 1e6 * PRICE[1], 4)}
            (run_dir / "run_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print("끝:", json.dumps({k: summary[k] for k in ("completed", "input_tokens", "output_tokens", "cost_usd")}), "실패", len(failures), "→", run_dir)



# 예외·단서가 뒤따르거나 다른 항목을 번호로 가리키는 인용은 문맥 없이 보이면 틀린 안내가 될 수 있어 숨긴다 (Codex 검토)
EXCEPTION_NEAR = re.compile(r"예외|다만|허용|가능하나|하나\s|추천서|단,|단\s")
SELF_EXCEPTION = re.compile(r"원칙")
ITEM_REFERENCE = re.compile(r"[①-⑳]")
CONTEXT_AFTER = 120
# 같은 정책의 네 원문 칸 어디에든 예외·단서가 있으면 그 정책의 제한 상자를 통째로 숨긴다 (예외가 다른 칸에 있을 수 있어서)
POLICY_EXCEPTION = re.compile(r"예외|다만|허용|가능하나|(?:은|는)\s*신[청정]\s*가능|에\s*한해\s*(?:지원|가능)|원칙")


def accept_reason(src: str, quote: str) -> str | None:
    """화면에 보여도 되는지. 안 되면 까닭을 돌려준다."""
    flat_src, flat_q = re.sub(r"\s+", " ", src), re.sub(r"\s+", " ", quote)
    i = flat_src.find(flat_q)
    if i < 0:
        return "지금 원문에 없음"
    if SELF_EXCEPTION.search(flat_q):
        return "'원칙' 표현: 예외가 따로 있을 수 있음"
    if ITEM_REFERENCE.search(flat_q):
        return "다른 항목을 번호로 가리킴(문맥 없이 이해 불가)"
    after = flat_src[i + len(flat_q): i + len(flat_q) + CONTEXT_AFTER]
    if EXCEPTION_NEAR.search(after):
        return "바로 뒤에 예외·단서가 있음"
    return None


def build_accepted(out_dir: Path, version: str, run_id: str, data_dir: Path) -> Path:
    """검사를 통과한 결과만 모아 서버가 읽는 파일(accepted.jsonl)을 만든다. LLM 을 부르지 않는다.

    결과를 그대로 복사하지 않고 **지금 원문으로 다시 검사**한다: 데이터 버전, 원문 지문(source_hash), 인용이 원문 칸에 있는지,
    예외·단서 문맥. 이 검사는 '문장이 원문에 있고 문맥상 위험 신호가 없음'까지이며, 제한 해석이 맞는지(의미 검토)는 별도다.
    """
    run_dir = out_dir / version / run_id
    _, policies = load_policies(data_dir)
    by_id = {p["policy_id"]: p for p in policies}
    rows = [json.loads(l) for l in (run_dir / "results.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    target = out_dir / version / "accepted.jsonl"
    stats = {"policies_in": len(rows), "policies_out": 0, "quotes_in": 0, "quotes_out": 0, "dropped": {}}
    with target.open("w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            p = by_id.get(r["policy_id"])
            if r.get("failed") or not r.get("restrictions") or p is None:
                continue
            if r.get("data_version") != version or r.get("source_hash") != source_hash(p):
                stats["dropped"]["버전·원문 지문 다름"] = stats["dropped"].get("버전·원문 지문 다름", 0) + len(r["restrictions"])
                continue
            if any(POLICY_EXCEPTION.search(p.get(fld) or "") for fld in FIELDS):
                key = "정책 원문 어딘가에 예외·단서 (정책 통째 숨김)"
                stats["dropped"][key] = stats["dropped"].get(key, 0) + len(r["restrictions"])
                stats["quotes_in"] += len(r["restrictions"])
                continue
            kept = []
            for x in r["restrictions"]:
                stats["quotes_in"] += 1
                why = accept_reason(p.get(x["field"]) or "", x["quote"])
                if why:
                    stats["dropped"][why] = stats["dropped"].get(why, 0) + 1
                    continue
                kept.append({"field": x["field"], "quote": x["quote"], "kind": x["kind"]})
            if not kept:
                continue
            stats["policies_out"] += 1
            stats["quotes_out"] += len(kept)
            f.write(json.dumps({"policy_id": r["policy_id"], "data_version": version, "source_hash": r["source_hash"],
                                "extraction_version": r["extraction_version"], "prompt_hash": r["prompt_hash"], "run_id": run_id,
                                "restrictions": kept}, ensure_ascii=False) + "\n")
    summary = {"data_version": version, "run_id": run_id, **stats,
               "note": "자동 검사(원문 존재·버전·지문·예외 문맥) 통과분. 제한 해석이 맞는지 사람이 전부 검토한 것은 아님(시험 30건만 대조). "
                       "원문 데이터 승인과 이 추출 결과의 승인은 별개."}
    (out_dir / version / "accepted_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: summary[k] for k in ("policies_out", "quotes_in", "quotes_out", "dropped")}, ensure_ascii=False))
    return target

if __name__ == "__main__":
    main()
