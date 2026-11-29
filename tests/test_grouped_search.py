"""묶음별 검색(B2) 테스트. 가짜 Qdrant 로 돈다 (DB·모델 없이)."""
from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src.retrieval import grouped_search as G
from src.retrieval import region_rules as R
from src.retrieval.config import RetrievalConfigError, V3_REQUIRED_INDEXES, load_settings

DV = "nationwide_2026_11_26_6efc3b7671b3"
SETTINGS = load_settings({"RAG_RETRIEVAL_MODE": "v3", "QDRANT_COLLECTION": "c", "RAG_DATA_VERSION": DV})
VECTOR = [0.0] * 1023 + [1.0]


def point(pid, score, *, kind="policy", keys=(), sido=None, scope="candidate", chunk=1, section=None,
          version=DV, status="approved"):
    md = {"record_type": kind, "applies_to_keys": list(keys), "sido_name": sido, "scope_status": scope,
          "data_version": version, "release_status": status, "chunk_id": f"{pid}::{chunk}", "parent_id": section or pid,
          "policy_id": pid if kind == "policy" else None, "section_id": section if kind == "guideline" else None,
          "title": pid, "source_url": None}
    return SimpleNamespace(id=f"{pid}-{chunk}", score=score, payload={"page_content": f"{pid} 본문", "metadata": md})


def guide(section, score, chunk=1, keys=("national",)):
    return point(section, score, kind="guideline", keys=keys, scope=None, chunk=chunk, section=section)


class FakeQdrant:
    """dict 필터(must / must_not 의 match.value)를 payload 에 적용하고 점수순으로 돌려준다."""

    def __init__(self, points):
        self.points, self.calls = list(points), []

    def get_collection(self, name):
        return SimpleNamespace(
            config=SimpleNamespace(params=SimpleNamespace(vectors=SimpleNamespace(size=1024, distance="Cosine"))),
            payload_schema={k: SimpleNamespace(data_type="keyword") for k in V3_REQUIRED_INDEXES},
        )

    @staticmethod
    def _ok(p, flt):
        def hit(cond):
            value = p.payload["metadata"].get(cond["key"].split(".", 1)[1])
            want = cond["match"]["value"]
            return want in value if isinstance(value, list) else value == want
        return all(hit(c) for c in (flt or {}).get("must", [])) and not any(hit(c) for c in (flt or {}).get("must_not", []))

    def count(self, collection_name, count_filter=None, exact=True):
        return SimpleNamespace(count=sum(self._ok(p, count_filter) for p in self.points))

    def query_points(self, collection_name, query, query_filter=None, limit=10, offset=0, **kwargs):
        self.calls.append({"filter": query_filter, "limit": limit, "offset": offset, **kwargs})
        rows = sorted((p for p in self.points if self._ok(p, query_filter)), key=lambda p: -p.score)
        return SimpleNamespace(points=rows[offset:offset + limit])

    def scroll(self, collection_name, scroll_filter=None, limit=10, offset=None, **kwargs):
        self.scrolls = getattr(self, "scrolls", 0) + 1
        rows = [p for p in self.points if self._ok(p, scroll_filter)]
        start = offset or 0
        nxt = start + limit if start + limit < len(rows) else None
        return rows[start:start + limit], nxt


HS, GN = "강원특별자치도|횡성군", "강원특별자치도|강릉시"
BASE = [
    point("hs-meal", 0.50, keys=[HS], sido="강원특별자치도"),
    point("hs-meal", 0.45, keys=[HS], sido="강원특별자치도", chunk=2),
    point("hs-bath", 0.30, keys=[HS], sido="강원특별자치도"),
    point("gn-hair", 0.60, keys=[GN], sido="강원특별자치도"),
    point("gg-meal", 0.70, keys=["경기도|광주시"], sido="경기도"),
    point("gw-unknown", 0.40, sido="강원특별자치도", scope="unknown"),
    point("gg-unknown", 0.90, sido="경기도", scope="unknown"),
    guide("sec-a", 0.80), guide("sec-a", 0.79, 2), guide("sec-a", 0.78, 3), guide("sec-b", 0.20),
]


def run(selection, points=BASE, **kwargs):
    G._verified.clear()
    G._keyword_cache.clear()
    client = FakeQdrant(points)
    out = G.search_grouped("밥 갖다주는 데 없나?", selection, settings=SETTINGS, client=client, embed=lambda q: VECTOR, **kwargs)
    return out, client


def ids(docs):
    return [d["policy_id"] or d["section_id"] for d in docs]


class GroupTests(unittest.TestCase):
    def test_sigungu_selection_separates_groups(self):
        out, client = run(R.select_region("강원", "횡성군"))
        self.assertEqual(ids(out["local"]), ["hs-meal", "hs-bath"])           # 정책 단위로 한 번씩, 다른 지역 정책 없음
        self.assertEqual(out["local"][0]["chunk_id"], "hs-meal::1")           # 정책마다 점수가 가장 높은 청크
        self.assertEqual(ids(out["national"]), ["sec-a", "sec-b"])            # 절마다 한 칸
        self.assertEqual(out["national"][0]["chunk_ids"], ["sec-a::1", "sec-a::2"])   # 같은 절의 둘째 조각은 그 칸에 붙음
        self.assertEqual(ids(out["unverified"]), ["gw-unknown"])             # 같은 시도의 지역 미상만, 별도 목록
        self.assertEqual(out["reference"], [])
        self.assertEqual({d["evidence_group"] for d in out["local"]}, {"local"})
        self.assertEqual(out["info"]["dropped"], {})
        self.assertEqual(out["info"]["short"], [])

    def test_every_query_carries_version_and_approval_filter(self):
        _, client = run(R.select_region("강원", "횡성군"))
        self.assertEqual(len(client.calls), 4)   # 전국·지역·미상 + 조각이 하나뿐인 전국 절(sec-b) 안에서 한 번
        for call in client.calls:
            must = {(c["key"], c["match"]["value"]) for c in call["filter"]["must"]}
            self.assertIn(("metadata.data_version", DV), must)
            self.assertIn(("metadata.release_status", "approved"), must)

    def test_sido_only_returns_candidates_of_that_sido_with_their_region(self):
        out, _ = run(R.select_region("강원"))
        self.assertEqual(ids(out["local"]), ["gn-hair", "hs-meal", "hs-bath"])
        self.assertEqual(out["local"][0]["region_keys"], [GN])
        self.assertEqual(ids(out["unverified"]), ["gw-unknown"])

    def test_explicit_nationwide_gives_reference_not_local(self):
        out, _ = run(R.NATIONWIDE)
        self.assertEqual(out["local"], [])
        self.assertEqual(ids(out["reference"]), ["gg-meal", "gn-hair", "hs-meal", "hs-bath"])
        self.assertEqual(out["unverified"], [])

    def test_no_selection_gives_national_only(self):
        out, client = run(R.NO_REGION)
        self.assertEqual((out["local"], out["reference"], out["unverified"]), ([], [], []))
        self.assertEqual(len(out["national"]), 2)   # 절이 둘뿐이다 (같은 절은 한 칸)
        self.assertEqual(len(client.calls), 2)      # 전국 검색 + 둘째 조각이 함께 오지 않은 sec-b 안에서 한 번

    def test_region_without_policy_returns_empty_local(self):
        out, _ = run(R.select_region("강원", "태백시"))
        self.assertEqual(out["local"], [])
        self.assertEqual(ids(out["unverified"]), ["gw-unknown"])


class SafetyNetTests(unittest.TestCase):
    def test_keeps_fetching_until_k_policies(self):
        many = [point("big", 0.9 - i * 0.001, keys=[HS], sido="강원특별자치도", chunk=i) for i in range(70)]
        many += [point(f"p{i}", 0.5 - i * 0.01, keys=[HS], sido="강원특별자치도") for i in range(3)]
        out, client = run(R.select_region("강원", "횡성군"), points=many + [guide("sec-a", 0.1)], local_k=3)
        self.assertEqual(ids(out["local"]), ["big", "p0", "p1"])
        local_calls = [c for c in client.calls if any(m["key"] == "metadata.applies_to_keys" and m["match"]["value"] == HS for m in c["filter"]["must"])]
        # 근사 검색 첫 쪽으로 모자라면, 순서가 고정되는 전수 비교로 처음부터 다시 받는다.
        self.assertEqual([(c["offset"], c["search_params"]) for c in local_calls],
                         [(0, None), (0, {"exact": True}), (G.PAGE, {"exact": True})])

    def test_unstable_first_page_cannot_cause_duplicates_or_gaps(self):
        # 근사 검색이 쪽마다 다른 순서를 돌려주는 상황: 근사 쪽은 뒤집힌 순서, 전수 비교는 올바른 순서.
        class Unstable(FakeQdrant):
            def query_points(self, collection_name, query, query_filter=None, limit=10, offset=0, **kwargs):
                res = super().query_points(collection_name, query, query_filter, limit, offset, **kwargs)
                if not kwargs.get("search_params"):
                    res.points = list(reversed(res.points)) + res.points[:1]   # 순서가 다르고 같은 포인트가 다시 나옴
                return res
        many = [point("big", 0.9 - i * 0.001, keys=[HS], sido="강원특별자치도", chunk=i) for i in range(70)]
        many += [point(f"p{i}", 0.5 - i * 0.01, keys=[HS], sido="강원특별자치도") for i in range(3)]
        G._verified.clear()
        out = G.search_grouped("q", R.select_region("강원", "횡성군"), settings=SETTINGS,
                               client=Unstable(many + [guide("sec-a", 0.1)]), embed=lambda q: VECTOR, local_k=3)
        self.assertEqual(ids(out["local"]), ["big", "p0", "p1"])

    def test_same_point_twice_takes_one_slot(self):
        class Repeating(FakeQdrant):
            def query_points(self, *args, **kwargs):
                res = super().query_points(*args, **kwargs)
                res.points = [p for p in res.points for _ in range(2)]
                return res
        G._verified.clear()
        out = G.search_grouped("q", R.NO_REGION, settings=SETTINGS, client=Repeating(BASE), embed=lambda q: VECTOR)
        self.assertEqual([d["chunk_id"] for d in out["national"]], ["sec-a::1", "sec-b::1"])
        self.assertEqual(out["national"][0]["chunk_ids"], ["sec-a::1", "sec-a::2"])   # 같은 포인트가 두 번 와도 한 번만 붙음

    def test_successful_collection_check_is_reused(self):
        class Counting(FakeQdrant):
            checks = 0

            def get_collection(self, name):
                Counting.checks += 1
                return super().get_collection(name)
        G._verified.clear()
        client = Counting(BASE)
        for _ in range(3):
            G.search_grouped("q", R.NO_REGION, settings=SETTINGS, client=client, embed=lambda q: VECTOR)
        self.assertEqual(Counting.checks, 1)

    def test_reports_short_when_limit_reached(self):
        many = [point("big", 0.9 - i * 0.0001, keys=[HS], sido="강원특별자치도", chunk=i) for i in range(G.PAGE * G.MAX_PAGES)]
        out, _ = run(R.select_region("강원", "횡성군"), points=many + [guide("sec-a", 0.1)], local_k=2)
        self.assertEqual(ids(out["local"]), ["big"])
        self.assertIn("local", out["info"]["short"])

    def test_wrong_scope_is_dropped_and_counted(self):
        # 필터는 통과했지만 지역 규칙과 맞지 않는 자료(전국 표시가 없는 PDF)를 흉내 낸다.
        class Leaky(FakeQdrant):
            def query_points(self, collection_name, query, query_filter=None, limit=10, offset=0, **kwargs):
                res = super().query_points(collection_name, query, query_filter, limit, offset, **kwargs)
                if any(c["match"]["value"] == "national" for c in query_filter["must"]) and offset == 0:
                    res.points.insert(0, guide("sec-local", 0.99, keys=(HS,)))
                return res
        G._verified.clear()
        out = G.search_grouped("q", R.select_region("강원", "횡성군"), settings=SETTINGS, client=Leaky(BASE), embed=lambda q: VECTOR)
        self.assertNotIn("sec-local", ids(out["national"]))
        self.assertEqual(out["info"]["dropped"], {"national": 1})

    def test_unapproved_or_other_version_stops_the_search(self):
        class Dirty(FakeQdrant):
            def __init__(self, points, bad):
                super().__init__(points)
                self.bad = bad

            def query_points(self, *args, **kwargs):
                res = super().query_points(*args, **kwargs)
                res.points.insert(0, self.bad)
                return res
        for bad in (guide("sec-x", 0.99), guide("sec-y", 0.99)):
            bad.payload["metadata"]["release_status" if bad.id.startswith("sec-x") else "data_version"] = "draft"
            G._verified.clear()
            with self.subTest(bad=bad.id), self.assertRaises(RetrievalConfigError):
                G.search_grouped("q", R.NO_REGION, settings=SETTINGS, client=Dirty(BASE, bad), embed=lambda q: VECTOR)

    def test_refuses_legacy_mode_and_bad_inputs(self):
        legacy = load_settings({"QDRANT_COLLECTION": "c"})
        with self.assertRaises(RetrievalConfigError):
            G.search_grouped("q", R.NO_REGION, settings=legacy, client=FakeQdrant(BASE), embed=lambda q: VECTOR)
        for kwargs in ({"local_k": 0}, {"national_k": 21}, {"unverified_k": True}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                run(R.NO_REGION, **kwargs)
        with self.assertRaises(ValueError):
            G.search_grouped(" ", R.NO_REGION, settings=SETTINGS, client=FakeQdrant(BASE), embed=lambda q: VECTOR)
        with self.assertRaises(TypeError):
            G.search_grouped("q", {"kind": "region"}, settings=SETTINGS, client=FakeQdrant(BASE), embed=lambda q: VECTOR)

    def test_bad_question_vector_is_rejected(self):
        for vec in ([0.1] * 768, [float("nan")] * 1024, [float("inf")] + [0.0] * 1023, [0.0] * 1024):
            G._verified.clear()
            with self.subTest(n=len(vec)), self.assertRaises(RuntimeError):
                G.search_grouped("q", R.NO_REGION, settings=SETTINGS, client=FakeQdrant(BASE), embed=lambda q, v=vec: v)

    def test_server_side_errors_are_not_value_errors(self):
        # API 는 ValueError 를 사용자 입력 오류(400)로 돌려준다. 설정·검색 문제는 거기에 섞이면 안 된다.
        self.assertFalse(issubclass(RetrievalConfigError, ValueError))

    def test_collection_check_failure_stops_search_and_is_not_cached(self):
        class NoIndex(FakeQdrant):
            def get_collection(self, name):
                return SimpleNamespace(config=SimpleNamespace(params=SimpleNamespace(vectors=SimpleNamespace(size=1024, distance="Cosine"))),
                                       payload_schema={})
        G._verified.clear()
        bad = NoIndex(BASE)
        for _ in range(2):   # 실패는 기억하지 않으므로 두 번 다 점검에서 멈춘다
            with self.assertRaises(RetrievalConfigError):
                G.search_grouped("q", R.NO_REGION, settings=SETTINGS, client=bad, embed=lambda q: VECTOR)
        self.assertEqual(bad.calls, [])
        self.assertEqual(G._verified, set())

    def test_default_client_uses_the_server_in_settings(self):
        other = load_settings({"RAG_RETRIEVAL_MODE": "v3", "QDRANT_COLLECTION": "c", "RAG_DATA_VERSION": DV,
                               "QDRANT_URL": "http://other-host:6333"})
        G._verified.clear()
        with patch.object(G, "_client_for", return_value=FakeQdrant(BASE)) as make:
            out = G.search_grouped("q", R.NO_REGION, settings=other, embed=lambda q: VECTOR)
        make.assert_called_once_with("http://other-host:6333")
        self.assertEqual(out["info"]["qdrant_url"], "http://other-host:6333")

    def test_exact_flag_is_passed_to_qdrant(self):
        def local_calls(client):
            return [c for c in client.calls if any(m["key"] == "metadata.record_type" for m in c["filter"]["must"])]
        _, client = run(R.select_region("강원", "횡성군"), exact=True)
        self.assertEqual(local_calls(client)[0]["search_params"], {"exact": True})
        _, client = run(R.select_region("강원", "횡성군"))
        self.assertIsNone(local_calls(client)[0]["search_params"])
        self.assertEqual(client.calls[0]["search_params"], {"exact": True})   # 전국 묶음은 늘 전수 비교 (순위를 섞으므로 고정 순서)


if __name__ == "__main__":
    unittest.main()


def exclusion_file(folder, section_ids, *, version=DV, break_hash=False):
    entries = [{"section_id": s, "reason": "blank_form", "heading": s} for s in section_ids]
    digest = hashlib.sha256(json.dumps(entries, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    path = Path(folder) / f"excl-{version}-{len(section_ids)}-{break_hash}.json"
    path.write_text(json.dumps({"data_version": version, "entries_sha256": "0" * 64 if break_hash else digest,
                                "entries": entries}, ensure_ascii=False), encoding="utf-8")
    return path


class NationalSlotTests(unittest.TestCase):
    """전국 묶음: 절마다 한 칸, 같은 절의 다음 조각은 그 칸에 붙임, 제외 목록 (2026-11-28)."""

    def test_default_national_k_is_five_distinct_sections(self):
        pts = [guide(f"sec-{i}", 0.9 - i * 0.01) for i in range(7)] + [guide("sec-0", 0.5, 2)]
        out, _ = run(R.NO_REGION, points=pts)
        self.assertEqual(ids(out["national"]), [f"sec-{i}" for i in range(5)])

    def test_second_chunk_joins_its_section_and_third_is_ignored(self):
        pts = [guide("sec-a", 0.9), guide("sec-a", 0.8, 3), guide("sec-a", 0.7, 2), guide("sec-b", 0.6), guide("sec-c", 0.5)]
        out, _ = run(R.NO_REGION, points=pts, national_k=2)
        self.assertEqual(ids(out["national"]), ["sec-a", "sec-b"])          # 셋째 조각이 sec-c 자리를 뺏지 않음
        merged = out["national"][0]
        self.assertEqual(merged["chunk_ids"], ["sec-a::1", "sec-a::3"])     # 점수순 두 조각, 원문 순서로
        self.assertEqual((merged["chunk_id"], merged["score"]), ("sec-a::1", 0.9))   # 대표는 1등 조각
        self.assertIn("중간 생략", merged["text"])                          # 1번과 3번은 떨어진 조각
        self.assertEqual([p["chunk_id"] for p in merged["parts"]], ["sec-a::1", "sec-a::3"])

    def test_low_ranked_second_chunk_is_fetched_after_sections_are_chosen(self):
        # Codex 재현: 절 다섯 개가 먼저 차고, 같은 절의 둘째 조각이 벡터로 받는 범위 밖에 있는 경우.
        pts = [guide(f"sec-{i}", 0.9 - i * 0.001) for i in range(5)]
        pts += [guide(f"filler-{i}", 0.5 - i * 0.0001) for i in range(G.VECTOR_CHUNKS)]   # 벡터로 받는 조각 수를 넘김
        pts += [guide("sec-0", 0.01, 2)]
        out, client = run(R.NO_REGION, points=pts)
        self.assertEqual(ids(out["national"]), [f"sec-{i}" for i in range(5)])
        self.assertEqual(out["national"][0]["chunk_ids"], ["sec-0::1", "sec-0::2"])
        fill_calls = [c for c in client.calls if any(m["key"] == "metadata.section_id" for m in c["filter"]["must"])]
        self.assertEqual(len(fill_calls), 5)   # 둘째 조각이 함께 오지 않은 절마다 그 절 안에서 한 번
        self.assertTrue(all(c["search_params"] == {"exact": True} for c in fill_calls))

    def test_no_extra_lookup_when_second_chunk_already_came(self):
        out, client = run(R.NO_REGION, points=[guide("sec-a", 0.9), guide("sec-a", 0.8, 2)])
        self.assertEqual(out["national"][0]["chunk_ids"], ["sec-a::1", "sec-a::2"])
        self.assertFalse([c for c in client.calls if any(m["key"] == "metadata.section_id" for m in c["filter"]["must"])])

    def test_merged_text_keeps_original_order_drops_overlap_and_widens_pages(self):
        first = {"id": "1", "chunk_id": "s::fixed::0001", "metadata": {"page_start": 10, "page_end": 10},
                 "text": "앞부분 내용입니다. 신청 대상은 만 65세 이상 기초연금 수급자입니다."}
        second = {"id": "2", "chunk_id": "s::fixed::0002", "metadata": {"page_start": 11, "page_end": 12},
                  "text": "신청 대상은 만 65세 이상 기초연금 수급자입니다. 신청은 주민센터에서 합니다."}
        merged = G._merge_parts([second, first])   # 점수는 둘째 조각이 더 높음
        self.assertEqual(merged["text"], "앞부분 내용입니다. 신청 대상은 만 65세 이상 기초연금 수급자입니다. 신청은 주민센터에서 합니다.")
        self.assertEqual(merged["chunk_id"], "s::fixed::0002")
        self.assertEqual((merged["metadata"]["page_start"], merged["metadata"]["page_end"]), (10, 12))
        self.assertEqual(merged["parts"], [{"chunk_id": "s::fixed::0001", "page_start": 10, "page_end": 10},
                                           {"chunk_id": "s::fixed::0002", "page_start": 11, "page_end": 12}])
        self.assertEqual(G._join_text("가나다", "라마바"), "가나다" + chr(10) + "라마바")
        self.assertEqual(G._join_text("가나다", "라마바", adjacent=False), "가나다" + G.GAP_MARK + "라마바")

    def test_exclusion_list_removes_sections_and_counts_them(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(G, "EXCLUSIONS_PATH", exclusion_file(folder, ["sec-a"])):
            out, _ = run(R.NO_REGION)
        self.assertEqual(ids(out["national"]), ["sec-b"])
        self.assertEqual(out["info"]["national_exclusions"], {"status": "applied", "skipped": 3})

    def test_exclusion_list_is_not_applied_when_it_does_not_match(self):
        with tempfile.TemporaryDirectory() as folder:
            cases = {"other_version": exclusion_file(folder, ["sec-a"], version="other"),
                     "bad_hash": exclusion_file(folder, ["sec-a"], break_hash=True),
                     "missing": Path(folder) / "none.json"}
            for status, path in cases.items():
                with self.subTest(status=status), patch.object(G, "EXCLUSIONS_PATH", path), self.assertLogs(G.logger, "WARNING"):
                    out, _ = run(R.NO_REGION)
                    self.assertEqual(ids(out["national"]), ["sec-a", "sec-b"])   # 엉뚱한 절을 빼지 않고 예전처럼 검색
                    self.assertEqual(out["info"]["national_exclusions"]["status"], status)

    def test_shipped_list_matches_the_data_and_keeps_contact_lists(self):
        excluded, status = G.national_exclusions(SETTINGS)
        self.assertEqual(status, "applied")
        self.assertEqual(len(excluded), 114)
        self.assertIn("welfare_services_2026_p0368_01", excluded)       # 가나다순 서비스 목록 (색인)
        # 2026-11-29: 옛 제도 연혁(1982년 시내버스 무료 기록 등)이 현재 혜택처럼 읽혀 뺌. '목적 및 연혁'은 남김
        self.assertIn("elderly_welfare_2026_vol1_p0243_02", excluded)
        self.assertNotIn("elderly_welfare_2026_vol2_p0019_01", excluded)
        self.assertNotIn("welfare_services_2026_p0380_01", excluded)    # 주요기관 연락처: 전화번호 질문에 필요해 남김
        self.assertNotIn("elderly_welfare_2026_vol1_p0230_01", excluded)   # 결식노인 행정사항: 이용자 정보가 있어 남김


def guide_text(section, score, text, chunk=1):
    pt = guide(section, score, chunk)
    pt.payload["page_content"] = text
    return pt


class KeywordRankTests(unittest.TestCase):
    """전국 묶음의 낱말 검색 섞기 (2026-11-29, Codex 검토 반영)."""

    QUESTION = "혼자 사는데 안부 확인해 주는 데 있나요?"

    def search(self, points, client=None, selection=R.NO_REGION, **kwargs):
        G._verified.clear()
        client = client or FakeQdrant(points)
        out = G.search_grouped(self.QUESTION, selection, settings=SETTINGS, client=client, embed=lambda q: VECTOR, **kwargs)
        return out, client

    def setUp(self):
        G._keyword_cache.clear()

    def test_keyword_only_section_comes_in_and_is_filled(self):
        # 뜻 비교로는 범위 밖(256조각 밖)이지만 낱말이 맞는 절이 들어오고, 그 절 안에서 조각을 채운다.
        pts = [guide_text(f"s{i}", 0.9 - i * 0.01, "기타 일반 안내") for i in range(6)]
        pts += [guide_text(f"filler-{i}", 0.5 - i * 0.0001, "기타 일반 안내") for i in range(G.VECTOR_CHUNKS)]
        pts += [guide_text("care", 0.001, "어르신 안부 확인 서비스: 전화·방문 안부확인")]
        out, _ = self.search(pts)
        self.assertIn("care", ids(out["national"]))
        care = next(d for d in out["national"] if d["section_id"] == "care")
        self.assertEqual(care["matched_by"], ["keyword"])
        self.assertEqual(out["info"]["national_rank"], {"method": "vector+keyword", "keyword_index": "ready", "keyword_only": 1})

    def test_section_found_both_ways_moves_up(self):
        pts = [guide_text(f"s{i}", 0.9 - i * 0.01, "기타 일반 안내") for i in range(6)]
        pts += [guide_text("care", 0.5, "어르신 안부 확인 서비스")]
        out, _ = self.search(pts)
        self.assertEqual(ids(out["national"])[0], "care")   # 7등이지만 낱말이 맞아 1등
        self.assertEqual(out["national"][0]["matched_by"], ["vector", "keyword"])

    def test_keyword_matched_chunk_is_kept_in_the_slot(self):
        # 질문과 가장 비슷한 두 조각(1·2번)이 아니라, 낱말이 맞은 3번 조각이 1번과 함께 붙는다.
        pts = [guide_text("sec", 0.9, "앞부분 일반 설명", 1), guide_text("sec", 0.8, "중간 일반 설명", 2),
               guide_text("sec", 0.1, "안부 확인 대상과 신청 방법", 3)]
        out, _ = self.search(pts)
        self.assertEqual(out["national"][0]["chunk_ids"], ["sec::1", "sec::3"])
        self.assertIn("중간 생략", out["national"][0]["text"])

    def test_zero_score_sections_are_not_mixed_in(self):
        pts = [guide_text(f"s{i}", 0.9 - i * 0.01, "기타 일반 안내") for i in range(3)]
        out, _ = self.search(pts)
        self.assertEqual(ids(out["national"]), ["s0", "s1", "s2"])   # 낱말이 하나도 안 맞으면 벡터 순서 그대로
        self.assertEqual(out["info"]["national_rank"]["keyword_only"], 0)

    def test_index_failure_falls_back_to_vector_and_warns(self):
        class Broken(FakeQdrant):
            def scroll(self, *args, **kwargs):
                raise RuntimeError("일시적 오류")
        pts = [guide_text("s0", 0.9, "기타"), guide_text("care", 0.5, "안부 확인")]
        with self.assertLogs(G.logger, "WARNING"):
            out, _ = self.search(pts, client=Broken(pts))
        self.assertEqual(ids(out["national"]), ["s0", "care"])
        self.assertEqual(out["info"]["national_rank"]["method"], "vector")
        self.assertEqual(out["info"]["national_rank"]["keyword_index"], "failed")
        self.assertFalse(G._keyword_cache)   # 실패는 기억하지 않는다

    def test_unapproved_point_in_index_stops_the_search(self):
        class Tainted(FakeQdrant):
            def scroll(self, *args, **kwargs):
                rows, nxt = super().scroll(*args, **kwargs)
                bad = guide_text("bad", 0.1, "안부")
                bad.payload["metadata"]["release_status"] = "draft"
                return rows + [bad], nxt
        pts = [guide_text("s0", 0.9, "기타")]
        with self.assertRaises(RetrievalConfigError):
            self.search(pts, client=Tainted(pts))

    def test_index_is_built_once_per_collection(self):
        pts = [guide_text("s0", 0.9, "안부 확인")]
        client = FakeQdrant(pts)
        self.search(pts, client=client)
        self.search(pts, client=client)
        self.assertEqual(client.scrolls, 1)

    def test_only_the_chosen_region_names_are_removed_from_keywords(self):
        sel = R.select_region("강원", "횡성군")
        self.assertEqual(G._keyword_query("강원특별자치도 횡성군 안부 확인 횡성", sel).split(), ["안부", "확인", "횡성"])
        self.assertEqual(G._keyword_tokens("안부확인 서비스"), ["안부확인", "안부", "부확", "확인", "서비스", "서비", "비스"])

    def test_region_name_inside_another_word_is_kept(self):
        # Codex 재현: 서울 중구를 골랐을 때 '중구난방'이 '난방'으로 바뀌면 검색 뜻이 달라진다.
        sel = R.select_region("서울", "중구")
        self.assertIn("중구난방", G._keyword_query("설명이 중구난방이라 모르겠어", sel))
        self.assertNotIn("중구", G._keyword_query("서울특별시 중구 안부 확인", sel))
        self.assertNotIn("중구", G._keyword_query("중구에서 안부 확인", sel))     # 조사가 붙은 지역 이름은 뺀다
        self.assertIn("에서", G._keyword_query("중구에서 안부 확인", sel))
        self.assertIn("중구청장", G._keyword_query("중구청장 면담", sel))         # 다른 낱말의 일부

    def test_rrf_prefers_sections_high_in_both(self):
        self.assertEqual(G._rrf(["a", "b", "c"], ["c", "d"]), ["c", "a", "b", "d"])
