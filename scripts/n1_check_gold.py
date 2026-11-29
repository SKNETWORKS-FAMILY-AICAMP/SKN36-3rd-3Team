"""N1 정답표(또는 LLM 추출 결과)의 형식과 근거 문장을 검사한다. LLM 을 쓰지 않는다.

검사 내용
- 표본과 정답표의 정책이 정확히 같은가, 데이터 버전·정답표 버전이 맞는가
- 표본 원문으로 지문(source_hash)을 다시 계산해 표본·정답표 모두와 맞는가 (원문이 바뀌면 걸림)
- 칸마다 상태(found / not_stated / unclear)와 값이 맞물리는가
  (found 는 값과 근거가 있어야 하고, not_stated·unclear 는 값이 없어야 함)
- 근거 문장(quote)이 원문 칸에 **글자 그대로** 들어 있는가 (띄어쓰기·숨은 줄바꿈까지)
- 값의 종류(숫자·정해진 목록), 대상 묶음(branch) 참조가 맞는가
- 검토 완료(reviewed) 줄은 검토자와 검토 당시 내용 지문(reviewed_hash)이 맞는가

  python -X utf8 scripts/n1_check_gold.py --sample data/graph_n1/sample_v1/sample_policies.jsonl \
      --gold data/graph_n1/sample_v1/gold.jsonl
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

GOLD_VERSION = "n1-gold-0.2"
STATUSES = {"found", "not_stated", "unclear"}
SOURCE_FIELDS = ("target_text", "selection_criteria_text")
ROLES = {"본인", "배우자", "유족", "자녀", "보호자", "가구"}
INCOME = {"기초생활수급자", "의료급여수급자", "차상위", "기준중위소득", "저소득(기준 미기재)", "기타"}
GROUPS = {"장애인", "국가유공자", "국가보훈대상자", "참전유공자", "한부모·조손", "독거", "1인가구", "위기가구", "농업인", "기타"}
RELATIONS = {"single", "one_of", "priority", "unclear"}
SCOPES = {"certain", "uncertain"}
# beneficiary: 받는 사람에 대한 조건 / target_person: 지원 기준이 되는 사람(받는 사람이 유족·보호자여도 이 사람 기준)
# related_person: 그 밖의 다른 사람(사망한 배우자 등)
ABOUTS = {"beneficiary", "target_person", "related_person"}
ITEM_FIELDS = ("age", "income", "target_groups", "exclusions", "other_conditions")
REVIEW_STATUSES = {"draft_claude", "reviewed", "llm_extracted"}  # llm_extracted: n1_extract.py 결과 (사람 검토 전)
COMMON_KEYS = {"branch_ids", "scope", "about", "about_text", "evidence"}
ITEM_KEYS = {
    "age": COMMON_KEYS | {"min", "max", "max_inclusive"},
    "income": COMMON_KEYS | {"value", "detail", "other_text", "median_income_pct_max"},
    "target_groups": COMMON_KEYS | {"value", "detail", "other_text"},
    "exclusions": COMMON_KEYS | {"text"},
    "other_conditions": COMMON_KEYS | {"text"},
}


def _one_of(x, allowed) -> bool:
    """목록·객체 같은 값이 와도 멈추지 않고 '아님'으로 판단한다."""
    return isinstance(x, str) and x in allowed


def _text(x) -> bool:
    return isinstance(x, str) and bool(x.strip())


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def source_hash(sample: dict) -> str:
    """n1_select_sample.source_hash 와 같은 계산 (두 칸 원문을 줄바꿈으로 이어 SHA-256 앞 16자)."""
    text = f"{sample.get('target_text') or ''}\n{sample.get('selection_criteria_text') or ''}"
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def content_hash(gold: dict) -> str:
    """검토 당시 내용 지문: review 칸을 뺀 나머지 전체."""
    body = {k: v for k, v in gold.items() if k != "review"}
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def _is_num(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


class Checker:
    def __init__(self, sample: dict):
        self.sample = sample
        self.source = {f: sample.get(f) or "" for f in SOURCE_FIELDS}
        self.errors: list[str] = []
        self.multi_role = False  # 받는 사람 구분이 둘 이상인가 (beneficiary 검사에서 정함)

    def err(self, where: str, msg: str) -> None:
        self.errors.append(f"{where}: {msg}")

    def evidence(self, evidence, where: str, required: bool = True) -> None:
        if not isinstance(evidence, list):
            self.err(where, "근거(evidence)가 목록이 아님")
            return
        if required and not evidence:
            self.err(where, "근거 문장이 없음")
        for e in evidence:
            if not isinstance(e, dict):
                self.err(where, f"근거 항목 형식이 이상함 → {e!r}")
                continue
            field, quote = e.get("field"), e.get("quote")
            if field not in SOURCE_FIELDS:
                self.err(where, f"근거 칸 이름이 이상함 ({field!r})")
            elif not isinstance(quote, str) or not quote:
                self.err(where, f"근거 문장이 글자가 아님 → {quote!r}")
            elif quote not in self.source[field]:
                self.err(where, f"근거 문장이 원문에 글자 그대로 없음 → {quote!r}")

    def common(self, item: dict, where: str, branch_ids: set[str]) -> None:
        ids = item.get("branch_ids")
        if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids):
            self.err(where, "branch_ids 가 없거나 이상함 (전체면 ['all'])")
        elif ids != ["all"] and not set(ids) <= branch_ids:
            self.err(where, f"없는 대상 묶음을 가리킴 {sorted(set(ids) - branch_ids)}")
        if not _one_of(item.get("scope"), SCOPES):
            self.err(where, f"scope 가 이상함 ({item.get('scope')!r})")
        about = item.get("about")
        if not _one_of(about, ABOUTS):
            self.err(where, f"about 이 이상함 ({about!r})")
        elif about != "beneficiary" and not _text(item.get("about_text")):
            self.err(where, "받는 사람이 아닌 사람에 대한 조건인데 누구인지(about_text)가 글로 적혀 있지 않음")
        if "about_text" in item and not _text(item.get("about_text")):
            self.err(where, f"about_text 가 글자가 아님 → {item.get('about_text')!r}")
        if self.multi_role and about == "beneficiary" and ids == ["all"]:
            self.err(where, "받는 사람이 여럿인데 누구 조건인지 불분명 (대상 묶음을 나누거나 about 을 target_person 으로)")
        self.evidence(item.get("evidence"), where)

    def beneficiary(self, block) -> None:
        where = "beneficiary"
        if not isinstance(block, dict) or not _one_of(block.get("status"), STATUSES):
            self.err(where, "상태가 없거나 이상함")
            return
        roles = block.get("roles")
        if not isinstance(roles, list) or not all(_one_of(r, ROLES) for r in roles):
            self.err(where, f"대상 구분이 정해진 값이 아님 → {roles!r}")
            return
        self.multi_role = len(set(roles)) > 1
        status = block["status"]
        if status == "found":
            if not roles:
                self.err(where, "found 인데 대상 구분이 비어 있음")
            if not _text(block.get("text")):
                self.err(where, "설명(text)이 없음")
            self.evidence(block.get("evidence"), where)
        elif roles:
            self.err(where, f"{status} 인데 대상 구분 값이 있음")
        if status == "unclear" and not _text(block.get("note")):
            self.err(where, "unclear 인데 이유(note)가 없음")

    def branches(self, block) -> set[str]:
        where = "branches"
        if not isinstance(block, dict) or not _one_of(block.get("relation"), RELATIONS):
            self.err(where, "relation 이 없거나 이상함")
            return set()
        items = block.get("items")
        if not isinstance(items, list):
            self.err(where, "items 가 목록이 아님")
            return set()
        if block["relation"] == "single":
            if items:
                self.err(where, "single 인데 묶음이 있음")
            return set()
        if len(items) < 2:
            self.err(where, "여러 대상인데 묶음이 2개 미만")
        ids = set()
        for i, b in enumerate(items):
            w = f"{where}[{i}]"
            if not isinstance(b, dict) or not isinstance(b.get("id"), str) or b["id"] == "all":
                self.err(w, "묶음 id 가 이상함")
                continue
            if b["id"] in ids:
                self.err(w, f"묶음 id 중복 {b['id']}")
            ids.add(b["id"])
            if not _text(b.get("label")):
                self.err(w, "묶음 설명(label)이 없음")
            self.evidence(b.get("evidence"), w)
        return ids

    def item_block(self, name: str, block, branch_ids: set[str]) -> None:
        if not isinstance(block, dict) or not _one_of(block.get("status"), STATUSES):
            self.err(name, "상태가 없거나 이상함")
            return
        status, items = block["status"], block.get("items")
        if not isinstance(items, list):
            self.err(name, "items 가 목록이 아님")
            return
        if status != "found":
            if items:
                self.err(name, f"{status} 인데 값이 있음 (확정 값은 found 에만)")
            if status == "unclear" and not _text(block.get("note")):
                self.err(name, "unclear 인데 이유(note)가 없음")
            return
        if not items:
            self.err(name, "found 인데 값이 비어 있음")
        for i, it in enumerate(items):
            w = f"{name}[{i}]"
            if not isinstance(it, dict):
                self.err(w, "항목이 객체가 아님")
                continue
            unknown = set(it) - ITEM_KEYS[name]
            if unknown:
                self.err(w, f"모르는 칸 이름 {sorted(unknown)} (오타일 수 있음)")
            for key in ("detail", "other_text"):
                if key in it and not _text(it[key]):
                    self.err(w, f"{key} 가 글자가 아님 → {it[key]!r}")
            if name == "age":
                lo, hi = it.get("min"), it.get("max")
                if (lo is not None and not _is_num(lo)) or (hi is not None and not _is_num(hi)):
                    self.err(w, f"나이는 정수여야 함 → min={lo!r}, max={hi!r}")
                elif lo is None and hi is None:
                    self.err(w, "나이 범위에 최소·최대가 모두 없음")
                elif lo is not None and hi is not None and lo > hi:
                    self.err(w, "최소 나이가 최대보다 큼")
                if not isinstance(it.get("max_inclusive"), bool):
                    self.err(w, "max_inclusive 는 참/거짓이어야 함")
            elif name in ("income", "target_groups"):
                allowed = INCOME if name == "income" else GROUPS
                if not _one_of(it.get("value"), allowed):
                    self.err(w, f"정해지지 않은 값 → {it.get('value')!r}")
                if it.get("value") == "기타" and not _text(it.get("other_text")):
                    self.err(w, "'기타' 인데 설명(other_text)이 없음")
                pct = it.get("median_income_pct_max")
                if it.get("value") == "기준중위소득" and not _is_num(pct):
                    self.err(w, "기준중위소득인데 퍼센트(median_income_pct_max)가 정수가 아님")
            else:
                if not _text(it.get("text")):
                    self.err(w, "설명(text)이 없음")
            self.common(it, w, branch_ids)

    def complex(self, block) -> None:
        if not isinstance(block, dict) or not isinstance(block.get("flag"), bool):
            self.err("complex", "flag 가 없음")
            return
        if block["flag"]:
            reasons = block.get("reasons")
            if not isinstance(reasons, list) or not reasons or not all(_text(r) for r in reasons):
                self.err("complex", "복합 조건인데 이유가 없거나 글자가 아님")
            self.evidence(block.get("evidence"), "complex")

    def review(self, gold: dict) -> None:
        rv = gold.get("review")
        if not isinstance(rv, dict) or not _one_of(rv.get("status"), REVIEW_STATUSES):
            self.err("review", "검토 상태가 없거나 이상함")
            return
        if rv["status"] == "reviewed":
            if not _text(rv.get("reviewer")):
                self.err("review", "검토 완료인데 검토자가 없음")
            if rv.get("reviewed_hash") != content_hash(gold):
                self.err("review", "검토 뒤 내용이 바뀌었거나 reviewed_hash 가 없음 (다시 검토 필요)")


def check_row(gold: dict, sample: dict, data_version: str | None = None) -> list[str]:
    pid = gold.get("policy_id")
    c = Checker(sample)
    actual = source_hash(sample)
    if sample.get("source_hash") != actual:
        c.err("source_hash", "표본 원문이 지문과 다름 (표본 파일이 바뀜)")
    if gold.get("source_hash") != actual:
        c.err("source_hash", "정답표 지문이 원문과 다름 (원문이 바뀌었을 수 있음)")
    if gold.get("gold_version") != GOLD_VERSION:
        c.err("gold_version", f"{GOLD_VERSION} 이 아님 → {gold.get('gold_version')!r}")
    expected_version = data_version or sample.get("data_version")
    if not gold.get("data_version") or gold.get("data_version") != expected_version:
        c.err("data_version", f"데이터 버전이 다름 → {gold.get('data_version')!r}")
    c.beneficiary(gold.get("beneficiary"))
    branch_ids = c.branches(gold.get("branches"))
    for name in ITEM_FIELDS:
        c.item_block(name, gold.get(name), branch_ids)
    c.complex(gold.get("complex"))
    c.review(gold)
    return [f"{pid}.{e}" for e in c.errors]


def check(gold_rows: list, sample_rows: list[dict]) -> list[str]:
    samples = {r["policy_id"]: r for r in sample_rows}
    errors: list[str] = []
    valid_rows = []
    for i, r in enumerate(gold_rows):
        if not isinstance(r, dict) or not _text(r.get("policy_id")):
            errors.append(f"정답표 {i + 1}번째 줄이 정책 객체가 아님 → {str(r)[:40]!r}")
        else:
            valid_rows.append(r)
    golds = {r["policy_id"]: r for r in valid_rows}
    if len(golds) != len(valid_rows):
        errors.append("같은 정책이 두 번 들어 있음")
    versions = {r.get("data_version") for r in sample_rows}
    if len(versions) != 1:
        errors.append(f"표본의 데이터 버전이 하나가 아님 {versions}")
    missing, extra = set(samples) - set(golds), set(golds) - set(samples)
    if missing:
        errors.append(f"표본에 있는데 정답표에 없음: {sorted(missing)}")
    if extra:
        errors.append(f"표본에 없는 정책: {sorted(extra)}")
    for pid, g in golds.items():
        if pid in samples:
            errors += check_row(g, samples[pid])
    return errors


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", default="data/graph_n1/sample_v1/sample_policies.jsonl")
    ap.add_argument("--gold", default="data/graph_n1/sample_v1/gold.jsonl")
    args = ap.parse_args()
    errors = check(load_jsonl(Path(args.gold)), load_jsonl(Path(args.sample)))
    for e in errors:
        print("✗", e)
    print("통과" if not errors else f"문제 {len(errors)}개")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
