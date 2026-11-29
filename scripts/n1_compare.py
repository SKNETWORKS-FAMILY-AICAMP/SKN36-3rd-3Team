"""N1 LLM 추출 결과를 정답표와 비교한다. LLM 을 쓰지 않는다.

비교 방법
- 대상 묶음(branch)은 id 가 달라도 되므로, 근거 문장이 원문에서 겹치는 묶음끼리 짝짓는다.
- 조건 항목은 값으로 짝짓는다 (나이: 최소·최대·포함 여부 / 소득: 종류·퍼센트 / 대상 집단: 종류).
  제외 대상·그 밖의 조건은 요약 글이 다를 수 있어 근거 문장이 원문에서 겹치는 것끼리 짝짓는다.
- 짝지은 항목은 값 + 적용 대상 묶음 + 누구 조건인지(about) + 확실성(scope)을 함께 비교한다.
- 의미가 같은지 기계로 판단하기 어려운 차이(묶음 짝이 안 맞음, '누구' 설명 글이 다름)는 '사람 확인 필요'로 남긴다.

중대 실수 (틀린 안내로 이어질 수 있음, 목표 0)
- C1 받는 사람 혼동: 받는 사람 구분이 다름, 또는 정답이 '애매'인데 확정
- C2 숫자 틀림: 정답에 없는 나이 숫자, 같은 소득 종류인데 퍼센트가 다름
- C3 다른 사람 조건을 받는 사람 조건으로: 정답은 다른 사람·기준 대상의 조건인데 받는 사람 조건으로 적음
- C4 애매를 확정: 정답이 unclear 인 칸에 값을 적음, 정답이 '적용 범위 애매'인 조건을 '확실'로 적음
- C5 조건이 다른 대상에 걸림: 묶음 짝은 맞는데 조건이 다른 묶음에 걸림 (예: 70세 조건을 50세 저소득층에)
- C6 제외 대상 빠뜨림

  python -X utf8 scripts/n1_compare.py --run data/graph_n1/sample_v1/runs/r1
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import n1_check_gold as chk  # noqa: E402

ITEM_FIELDS = ("age", "income", "target_groups", "exclusions", "other_conditions")
CRITICAL = ("C1", "C2", "C3", "C4", "C5", "C6")


# ---------- 형식이 이상해도 멈추지 않는 꺼내기 ----------
def _d(x) -> dict:
    return x if isinstance(x, dict) else {}


def _l(x) -> list:
    return x if isinstance(x, list) else []


def _items(row: dict, name: str) -> list[dict]:
    return [i for i in _l(_d(row.get(name)).get("items")) if isinstance(i, dict)]


def _status(row: dict, name: str):
    return _d(row.get(name)).get("status")


def _roles(row: dict) -> set:
    return {r for r in _l(_d(row.get("beneficiary")).get("roles")) if isinstance(r, str)}


def _ids(item: dict) -> frozenset:
    return frozenset(i for i in _l(item.get("branch_ids")) if isinstance(i, str))


def _text(x) -> str:
    return " ".join(x.split()) if isinstance(x, str) else ""


# ---------- 근거 문장의 원문 위치 ----------
class Spans:
    def __init__(self, sample: dict):
        self.src = {f: sample.get(f) or "" for f in chk.SOURCE_FIELDS}

    def of(self, evidence) -> set:
        out = set()
        for e in _l(evidence):
            if not isinstance(e, dict) or not isinstance(e.get("quote"), str) or not e["quote"]:
                continue
            text, q, start = self.src.get(e.get("field"), ""), e["quote"], 0
            while (i := text.find(q, start)) != -1:
                out.add((e["field"], i, i + len(q)))
                start = i + 1
        return out

    @staticmethod
    def overlap(a: set, b: set) -> int:
        return sum(max(0, min(e1, e2) - max(s1, s2)) for f1, s1, e1 in a for f2, s2, e2 in b if f1 == f2)


def map_branches(gold: dict, ext: dict, spans: Spans) -> dict:
    """정답 묶음 id → 추출 묶음 id.

    서로가 서로에게 **유일한 최고 겹침**일 때만 짝짓는다. 동점이거나 한 추출 묶음의 근거가 여러 정답 묶음을
    덮어 짝이 애매하면 짝짓지 않는다(→ 그 묶음에 걸린 조건은 '사람 확인 필요').
    """
    gb = [b for b in _l(_d(gold.get("branches")).get("items")) if isinstance(b, dict) and isinstance(b.get("id"), str)]
    eb = [b for b in _l(_d(ext.get("branches")).get("items")) if isinstance(b, dict) and isinstance(b.get("id"), str)]
    score = {(g["id"], e["id"]): spans.overlap(spans.of(g.get("evidence")), spans.of(e.get("evidence"))) for g in gb for e in eb}

    def unique_best(cands: list) -> str | None:
        cands = sorted(cands, reverse=True)
        if not cands or cands[0][0] <= 0 or (len(cands) > 1 and cands[1][0] == cands[0][0]):
            return None
        return cands[0][1]

    mapping = {}
    for g in gb:
        e_id = unique_best([(score[(g["id"], e["id"])], e["id"]) for e in eb])
        if e_id is None:
            continue
        covered = [x["id"] for x in gb if score[(x["id"], e_id)] > 0]
        back = unique_best([(score[(x["id"], e_id)], x["id"]) for x in gb])
        if back == g["id"] and len(covered) == 1:
            mapping[g["id"]] = e_id
    return mapping


NUM = re.compile(r"\d+")


def numbers_outside_source(texts, sample: dict) -> set:
    """요약 글(text·label·detail 등)에 나온 숫자 중 원문 두 칸 어디에도 없는 숫자. 요약이 숫자를 지어내면 잡힌다."""
    # ①②③ 같은 동그라미 숫자도 숫자로 본다 (NFKC 정규화)
    raw = f"{sample.get('target_text') or ''}\n{sample.get('selection_criteria_text') or ''}"
    src = set(NUM.findall(unicodedata.normalize("NFKC", raw)))
    return {n for t in texts if isinstance(t, str) for n in NUM.findall(t)} - src


SUMMARY_KEYS = ("text", "detail", "other_text", "about_text")


def _key(name: str, it: dict):
    if name == "age":
        return (it.get("min"), it.get("max"), it.get("max_inclusive", True))
    if name in ("income", "target_groups"):
        return it.get("value")
    return None


def match_items(name: str, gitems: list, eitems: list, spans: Spans, bmap: dict) -> tuple[list, list, list]:
    """(짝, 정답에만 있음, 추출에만 있음). 같은 값이 여러 묶음에 있으면 묶음이 맞는 것부터 짝짓는다."""
    pairs, used = [], set()
    for g in gitems:
        want = frozenset(bmap.get(i, f"?{i}") if i != "all" else "all" for i in _ids(g))
        cands = []
        for j, e in enumerate(eitems):
            if j in used:
                continue
            if name in ("exclusions", "other_conditions"):
                score = spans.overlap(spans.of(g.get("evidence")), spans.of(e.get("evidence")))
                if score <= 0:
                    continue
            elif _key(name, g) != _key(name, e):
                continue
            else:
                score = 1
            cands.append((_ids(e) == want, score, -j, j))
        if cands:
            j = max(cands)[3]
            used.add(j)
            pairs.append((g, eitems[j]))
    paired_g = {id(g) for g, _ in pairs}
    return pairs, [g for g in gitems if id(g) not in paired_g], [e for j, e in enumerate(eitems) if j not in used]


def _label(name: str, it: dict) -> str:
    if name == "age":
        return f"나이 {it.get('min')}~{it.get('max')}"
    if name in ("income", "target_groups"):
        pct = f" {it.get('median_income_pct_max')}%" if it.get("median_income_pct_max") is not None else ""
        return f"{it.get('value')}{pct}"
    return _text(it.get("text"))[:30]


def compare_row(gold: dict, ext: dict, sample: dict) -> dict:
    spans = Spans(sample)
    crit, review, notes = [], [], []
    agree = {}

    # 받는 사람
    gs, es = _status(gold, "beneficiary"), _status(ext, "beneficiary")
    agree["beneficiary"] = gs == es and _roles(gold) == _roles(ext)
    if gs == "found" and es == "found" and _roles(gold) != _roles(ext):
        crit.append(("C1", f"받는 사람 {sorted(_roles(gold))} → {sorted(_roles(ext))}"))
    elif gs == "found" and es != "found":
        notes.append(f"받는 사람을 못 정함({es})")
    if gs == "unclear" and es == "found":
        crit.append(("C1", f"받는 사람이 원문에 없는데 {sorted(_roles(ext))} 로 확정"))
    gt, et = _text(_d(gold.get("beneficiary")).get("text")), _text(_d(ext.get("beneficiary")).get("text"))
    if gt != et:  # 표현 차이일 수 있어 오답으로 단정하지 않되 자동 일치로도 세지 않음
        agree["beneficiary"] = False
        review.append(f"받는 사람 설명 '{gt}' → '{et}'")

    # 대상 묶음
    grel, erel = _d(gold.get("branches")).get("relation"), _d(ext.get("branches")).get("relation")
    bmap = map_branches(gold, ext, spans)
    gids = [b.get("id") for b in _l(_d(gold.get("branches")).get("items")) if isinstance(b, dict)]
    unmapped = [i for i in gids if i not in bmap]
    agree["branches"] = grel == erel and not unmapped and len(gids) == len(_l(_d(ext.get("branches")).get("items")))
    if grel != erel:
        notes.append(f"묶음 관계 {grel} → {erel}")
    if unmapped:
        review.append(f"정답 묶음 {unmapped} 과 짝이 되는 추출 묶음을 못 찾음")
    glabel = {b.get("id"): _text(b.get("label")) for b in _l(_d(gold.get("branches")).get("items")) if isinstance(b, dict)}
    elabel = {b.get("id"): _text(b.get("label")) for b in _l(_d(ext.get("branches")).get("items")) if isinstance(b, dict)}
    for gid, eid in bmap.items():
        if glabel.get(gid) != elabel.get(eid):
            agree["branches"] = False
            review.append(f"묶음 {gid}→{eid} 이름 '{glabel.get(gid)}' → '{elabel.get(eid)}'")

    for name in ITEM_FIELDS:
        g, e = _status(gold, name), _status(ext, name)
        pairs, missing, added = match_items(name, _items(gold, name), _items(ext, name), spans, bmap)
        ok = g == e and not missing and not added
        if g == "unclear" and e == "found":
            crit.append(("C4", f"{name}: 원문만으로 정할 수 없는데 값을 확정"))

        for gi, ei in pairs:
            lab = _label(name, gi)
            # 적용 대상 묶음
            want = frozenset(bmap.get(i, f"?{i}") if i != "all" else "all" for i in _ids(gi))
            if _ids(ei) != want:
                ok = False
                if any(x.startswith("?") for x in want) or _ids(gi) == frozenset({"all"}) or _ids(ei) == frozenset({"all"}):
                    review.append(f"{name} '{lab}': 적용 대상 {sorted(_ids(gi))} → {sorted(_ids(ei))}")
                else:
                    crit.append(("C5", f"{name} '{lab}': 다른 대상에 걸림 {sorted(_ids(gi))} → {sorted(_ids(ei))}"))
            # 누구 조건인지
            ga, ea = gi.get("about"), ei.get("about")
            if ga in ("target_person", "related_person") and ea == "beneficiary":
                ok = False
                crit.append(("C3", f"{name} '{lab}': '{gi.get('about_text')}'의 조건을 받는 사람 조건으로 적음"))
            elif ga != ea:
                ok = False
                review.append(f"{name} '{lab}': 누구 조건 {ga} → {ea}")
            elif ga != "beneficiary" and _text(gi.get("about_text")) != _text(ei.get("about_text")):
                ok = False
                review.append(f"{name} '{lab}': 누구인지 설명 '{gi.get('about_text')}' → '{ei.get('about_text')}'")
            # 요약 글(설명·세부·기타 설명): 표현만 다를 수 있어 오답으로 단정하지 않고, 자동 일치로도 세지 않는다
            for k in ("text", "detail", "other_text"):
                if _text(gi.get(k)) != _text(ei.get(k)):
                    ok = False
                    review.append(f"{name} '{lab}': {k} '{_text(gi.get(k))}' → '{_text(ei.get(k))}'")
            # 확실성
            if gi.get("scope") == "uncertain" and ei.get("scope") != "uncertain":
                ok = False
                crit.append(("C4", f"{name} '{lab}': 적용 범위가 애매한데 확실로 적음"))
            elif gi.get("scope") != ei.get("scope"):
                ok = False
                notes.append(f"{name} '{lab}': scope {gi.get('scope')} → {ei.get('scope')}")
            # 숫자 칸
            if name == "income" and gi.get("median_income_pct_max") != ei.get("median_income_pct_max"):
                ok = False
                crit.append(("C2", f"소득 '{gi.get('value')}' 퍼센트 {gi.get('median_income_pct_max')} → {ei.get('median_income_pct_max')}"))

        gold_numbers = {n for i in _items(gold, "age") for n in (i.get("min"), i.get("max")) if isinstance(n, int) and not isinstance(n, bool)}
        for it in added:
            if name == "age" and g != "unclear":
                wrong = {n for n in (it.get("min"), it.get("max")) if isinstance(n, int) and not isinstance(n, bool)} - gold_numbers
                if wrong:
                    crit.append(("C2", f"정답에 없는 나이 {sorted(wrong)}"))
                else:
                    notes.append(f"나이 범위 모양 다름 {_label(name, it)}")
            else:
                notes.append(f"{name} 덧붙임 '{_label(name, it)}'")
        for it in missing:
            if name == "exclusions":
                crit.append(("C6", f"제외 대상 빠뜨림 '{_label(name, it)}'"))
            elif name == "income" and any(_key(name, it) == _key(name, a) for a in added):
                pass  # 퍼센트만 다른 경우는 위에서 C2 로 셈
            else:
                notes.append(f"{name} 빠뜨림 '{_label(name, it)}'")
        agree[name] = ok

    agree["complex"] = _d(gold.get("complex")).get("flag") == _d(ext.get("complex")).get("flag")
    if not agree["complex"]:
        notes.append(f"복합 조건 표시 {_d(gold.get('complex')).get('flag')} → {_d(ext.get('complex')).get('flag')}")

    # 요약 글에 원문에 없는 숫자가 있으면 숫자를 지어낸 것 (예: 2025년 → 2026년, 1~3급 → 4~6급)
    texts = [_d(ext.get("beneficiary")).get("text")]
    texts += [b.get("label") for b in _l(_d(ext.get("branches")).get("items")) if isinstance(b, dict)]
    texts += [it.get(k) for name in ITEM_FIELDS for it in _items(ext, name) for k in SUMMARY_KEYS]
    invented = numbers_outside_source(texts, sample)
    if invented:
        crit.append(("C2", f"요약 글에 원문에 없는 숫자 {sorted(invented, key=int)}"))
    return {"policy_id": gold["policy_id"], "title": gold.get("title"), "agree": agree,
            "critical": crit, "needs_review": review, "notes": notes}


def compare_run(golds: dict, samples: dict, exts: list) -> dict:
    expected = list(samples)
    by_pid, format_fail, quote_errors = {}, {}, {}
    counts: dict[str, int] = {}
    bad_rows = 0
    for x in exts:
        if isinstance(x, dict) and isinstance(x.get("policy_id"), str):
            counts[x["policy_id"]] = counts.get(x["policy_id"], 0) + 1
            by_pid.setdefault(x["policy_id"], x)
        else:
            bad_rows += 1
    duplicates = sorted(p for p, c in counts.items() if c > 1)
    outside = sorted(p for p in counts if p not in samples)
    rows, missing = [], [p for p in expected if p not in by_pid]
    for pid in expected:
        if pid not in by_pid:
            continue
        if pid in duplicates:  # 같은 정책 결과가 둘 이상이면 어느 것도 믿지 않음
            format_fail[pid] = [f"{pid}: 결과가 {counts[pid]}개 (중복)"]
            continue
        errs = chk.check_row(by_pid[pid], samples[pid])
        quote = [e for e in errs if "글자 그대로" in e]
        structural = [e for e in errs if e not in quote]
        quote_errors[pid] = quote
        if structural:  # 형식이 깨진 줄은 비교하지 않고 실패로 셈
            format_fail[pid] = structural
            continue
        r = compare_row(golds[pid], by_pid[pid], samples[pid])
        r["quote_errors"] = quote
        rows.append(r)
    fields = list(rows[0]["agree"]) if rows else []
    total = len(expected)
    return {
        "expected": total, "compared": len(rows), "missing": missing, "format_failures": format_fail,
        "duplicates": duplicates, "outside_sample": outside, "non_object_rows": bad_rows,
        "quote_error_count": sum(len(v) for v in quote_errors.values()),
        "policies_with_quote_errors": sorted(p for p, v in quote_errors.items() if v),
        "field_agreement": {f: f"{sum(r['agree'][f] for r in rows)}/{total}" for f in fields},
        "critical_counts": {c: sum(1 for r in rows for k, _ in r["critical"] if k == c) for c in CRITICAL},
        "needs_review_count": sum(len(r["needs_review"]) for r in rows),
        "rows": rows,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True, help="n1_extract.py 결과 폴더")
    ap.add_argument("--sample", default="data/graph_n1/sample_v1/sample_policies.jsonl")
    ap.add_argument("--gold", default="data/graph_n1/sample_v1/gold.jsonl")
    args = ap.parse_args()
    run = Path(args.run)
    samples = {r["policy_id"]: r for r in chk.load_jsonl(Path(args.sample))}
    golds = {r["policy_id"]: r for r in chk.load_jsonl(Path(args.gold))}
    rep = compare_run(golds, samples, chk.load_jsonl(run / "extracted.jsonl"))
    rep["run"] = str(run)
    (run / "compare_report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"예정 {rep['expected']}건 | 비교 {rep['compared']}건 | 결과 없음 {len(rep['missing'])}건 | 형식 실패 {len(rep['format_failures'])}건"
          f" | 중복 {len(rep['duplicates'])}건 | 표본 밖 {len(rep['outside_sample'])}건 | 객체 아닌 줄 {rep['non_object_rows']}개")
    print(f"근거 문장 불일치 {rep['quote_error_count']}개 (정책 {len(rep['policies_with_quote_errors'])}건)")
    print("칸별 일치(예정 건수 기준):", ", ".join(f"{k} {v}" for k, v in rep["field_agreement"].items()))
    print("중대 실수:", ", ".join(f"{k} {v}" for k, v in rep["critical_counts"].items()), f"| 사람 확인 필요 {rep['needs_review_count']}개")
    for r in rep["rows"]:
        if r["critical"]:
            print(f"  ✗ {r['policy_id']} {r['title']}: " + " / ".join(f"{k} {m}" for k, m in r["critical"]))
    for pid, errs in rep["format_failures"].items():
        print(f"  ! 형식 실패 {pid}: {errs[0]}")
    print("→", run / "compare_report.json")


if __name__ == "__main__":
    main()
