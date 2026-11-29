"""전국 안내서 검색에서 뺄 절 목록(검색 설정)을 만든다. 데이터 파일은 고치지 않는다.

왜: 색인·연락처 목록·빈 서식·기관 운영자용 절이 노인 질문의 전국 후보 상위를 차지해, 정작 답이 되는 절이 밀려났다
(2026-11-28 진단, docs/4차_RAG_전체흐름_및_구축명세.md). 승인·적재된 데이터는 그대로 두고, 검색 단계에서만 빼는 목록이다.

1차 기준 (제목만 보지 않고 내용을 읽어 확인한 종류만):
  index_list        색인·목록 (가나다순 서비스 목록, 서식 목록)
  blank_form        빈 서식·양식 (신청서·대장·보고서 양식 등. 제목 끝 부분에 '서식'이 있는 절을 모두 읽어 확인)
  operator_admin    기관 운영·공무원용 행정사항 (위탁·장부·후원금·실적보고·건축허가 등)
  facility_standard 기관 설치용 시설 및 인력기준
  history           제목이 '연혁'·'추진연혁'뿐인 절 (2026-11-29 추가). 옛 제도 기록이라 현재 혜택처럼 읽혔다
                    (경로우대 추진연혁의 '1982년 시내버스 무료'를 지금 혜택으로 안내함, 새 검증 문항 F012).
                    '목적 및 연혁'처럼 다른 내용이 섞인 절은 빼지 않는다.
남기는 것:
  - 결식 우려 노인 무료급식의 행정사항(elderly_welfare_2026_vol1_p0230_01): '저소득층이 아니어도 필요하면
    경로식당·도시락배달 제공'이라는 이용자 정보가 있다.
  - 기관 연락처 목록 2개: 빼도 정답이 밀려나던 문항은 0건이었고, 빼면 전화번호를 묻는 질문 5개 중 4개에서
    번호 목록을 못 찾았다 (2026-11-28 측정). 그래서 남긴다.
보류(이번에 빼지 않음): 2026년 주요사업 변경내용 표, 근거법령, 추진배경, 부록(옴 예방 안내서 등), 수혜기준.

실행
  python scripts/build_national_exclusions.py --data-dir <청크 폴더> --eval-dir data/eval/v4 \
      --out src/retrieval/national_exclusions.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

INDEX_IDS = {"welfare_services_2026_p0368_01": "가나다순 서비스 목록", "basic_pension_2026_p0243_01": "서식 목록"}
KEEP_IDS = {
    "elderly_welfare_2026_vol1_p0230_01": "결식노인 행정사항: 저소득층이 아니어도 필요하면 경로식당·도시락배달 제공 (이용자 정보)",
    "welfare_services_2026_p0380_01": "주요기관 연락처: 전화번호 질문에 필요 (빼도 정답이 밀려나지 않았음)",
    "basic_pension_2026_p0308_01": "국민연금공단 지사 연락처: 전화번호 질문에 필요",
}
REASONS = {
    "index_list": "색인·목록 (답변 근거가 아님)",
    "blank_form": "빈 서식·양식",
    "operator_admin": "기관 운영·공무원용 행정사항",
    "facility_standard": "기관 설치용 시설 및 인력기준",
    "history": "옛 제도 연혁 (현재 혜택이 아님)",
}
HISTORY_HEADING = re.compile(r"^(?:\d+\.\s*)?(?:추진\s*)?연혁$")


def canonical_sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def reason_of(section_id: str, last_heading: str) -> str | None:
    if section_id in KEEP_IDS:
        return None
    if section_id in INDEX_IDS:
        return "index_list"
    if "서식" in last_heading:
        return "blank_form"
    if "행정사항" in last_heading:
        return "operator_admin"
    if "시설 및 인력기준" in last_heading:
        return "facility_standard"
    if HISTORY_HEADING.match(last_heading.strip()):
        return "history"
    return None


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="전국 안내서 검색 제외 목록 만들기")
    ap.add_argument("--data-dir", type=Path, required=True)
    ap.add_argument("--eval-dir", type=Path, required=True, help="평가 정답 절이 목록에 들어가지 않았는지 확인할 폴더")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    data_version = json.loads((args.data_dir / "release_manifest.json").read_text(encoding="utf-8"))["data_version"]
    guideline = args.data_dir / "guideline_chunks.jsonl"
    heads: dict[str, str] = {}
    with open(guideline, encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            heads.setdefault(r["section_id"], r["text"].split("\n")[0].replace("목차: ", "").strip())
    for sid in [*INDEX_IDS, *KEEP_IDS]:
        if sid not in heads:
            print(f"[중단] 데이터에 없는 절입니다: {sid}")
            return 1

    entries = []
    for sid, head in heads.items():
        reason = reason_of(sid, head.split(">")[-1])
        if reason:
            entries.append({"section_id": sid, "reason": reason, "heading": head[-90:]})

    gold = set()
    for path in sorted(args.eval_dir.glob("*.jsonl")):
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    gold |= set((json.loads(line).get("expected") or {}).get("national_section_ids") or [])
    clash = sorted(gold & {e["section_id"] for e in entries})
    if clash:
        print(f"[중단] 평가 정답 절이 제외 목록에 들어갔습니다: {clash}")
        return 1

    out = {
        "what": "전국 안내서 검색(national 묶음)에서 빼는 절. 데이터는 고치지 않고 검색 단계에서만 뺀다.",
        "data_version": data_version,
        "guideline_chunks_sha256": hashlib.sha256(guideline.read_bytes()).hexdigest(),
        "built_by": "scripts/build_national_exclusions.py",
        "reasons": REASONS,
        "kept_on_purpose": KEEP_IDS,
        "entries_sha256": canonical_sha(entries),
        "entries": entries,
    }
    args.out.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    counts: dict[str, int] = {}
    for e in entries:
        counts[e["reason"]] = counts.get(e["reason"], 0) + 1
    print(f"제외 목록: {args.out} — 전체 절 {len(heads)}개 중 {len(entries)}개 {counts}")
    print(f"평가 정답 절 {len(gold)}개와 겹침 없음. entries_sha256 {out['entries_sha256'][:12]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
