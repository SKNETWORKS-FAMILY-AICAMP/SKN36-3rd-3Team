"""4차 Neo4j 장부: 적재 행 만들기, 조회의 공개 범위, 채팅 흐름 연결(근거 판정 전 보강, 실패 시 부분 응답). DB 없이 돈다."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from src.agents import welfare_retrieval_v3 as V  # noqa: E402
from src.retrieval import graph_v3 as G  # noqa: E402
from tests.test_chat_v3 import FakeLLM, FakeSearch, REGION, judged  # noqa: E402

VERSION = "nationwide_test_v"


def _policy(pid, *, dept="횡성군 가족복지과", contact="033-1", contact_status="source_group_confirmed",
            required=None, basis=None, sido="강원특별자치도", sigungu="횡성군", applies=None):
    applies = [{"sido": sido, "sigungu": sigungu}] if applies is None else applies
    graph = {
        "policy_id": pid, "title": f"제목-{pid}", "data_version": VERSION,
        "regions": [{"sido_name": sido, "sigungu_name": sigungu, "applies_to": applies,
                     "scope_status": "candidate" if applies else "unknown", "scope_basis": "원본 sggNm" if applies else None,
                     "candidate_scope": "sigungu" if applies else None, "review_status": "needs_review"}],
        "agencies": [{"name": dept, "role": "responsible_department", "contact": contact, "review_status": "needs_review"}],
        "application": {"application_text": "주민센터 방문 신청", "application_method_name": "방문",
                        "application_required": required, "application_basis": basis},
        "evidence_refs": [{"source_url": f"https://example/{pid}", "source_type": "local_welfare_api"}],
    }
    doc = {"policy_id": pid, "data_version": VERSION,
           "metadata": {"contact_status": contact_status, "elderly_relevance": "direct", "start_date": "2026-01-01",
                        "end_date": "9999-12-31", "data_version": VERSION}}
    return graph, doc


def write_release(folder: Path, policies) -> None:
    def dump(name, rows):
        (folder / name).write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
    dump("policy_graph_entities.jsonl", [g for g, _ in policies])
    dump("policy_documents.jsonl", [d for _, d in policies])
    dump("policy_chunks.jsonl", [{"id": f"uuid-{g['policy_id']}", "chunk_id": f"policy::{g['policy_id']}::1",
                                  "policy_id": g["policy_id"], "data_version": VERSION} for g, _ in policies])
    meta = {"document_id": "book1", "title": "안내서", "publisher": "보건복지부", "publication_year": 2026,
            "chapter": "3장", "section": "급식", "subsection": [], "page_start": 10, "page_end": 11, "data_version": VERSION}
    dump("guideline_documents.jsonl", [{"section_id": "sec1", "metadata": meta, "data_version": VERSION}])
    dump("guideline_chunks.jsonl", [{"id": "uuid-sec1", "chunk_id": "guideline::sec1::1", "section_id": "sec1",
                                     "data_version": VERSION}])
    (folder / "release_manifest.json").write_text(json.dumps({"data_version": VERSION, "status": "approved", "files": {}}),
                                                  encoding="utf-8")


class BuildRowsTests(unittest.TestCase):
    def build(self, policies):
        import load_v3_neo4j as L
        with tempfile.TemporaryDirectory() as tmp:
            write_release(Path(tmp), policies)
            return L.build_rows(Path(tmp)), L

    def test_counts_merge_rules_and_false_null(self):
        rows, L = self.build([
            _policy("local:A", required=False, basis={"quote": "별도 신청사항 없음", "source_url": "u", "checked_at": "d"}),
            _policy("local:B"),                                   # 같은 부서·같은 연락처 → 같은 부서 노드
            _policy("local:C", contact=None),                     # 연락처 없음 → 정책마다 따로
            _policy("local:D", contact=None),
            _policy("local:E", sigungu=None, applies=[]),         # 시도에만 등록, 적용 지역 후보 없음
        ])
        counts = L.expected_counts(rows)
        self.assertEqual(counts["nodes"]["Agency"], 3)
        self.assertEqual({r["region_key"] for r in rows["regions"]}, {"강원특별자치도|횡성군", "강원특별자치도|"})
        self.assertEqual(rows["part_of"], [{"child": "강원특별자치도|횡성군", "parent": "강원특별자치도|"}])
        self.assertEqual(counts["relationships"]["APPLIES_TO_CANDIDATE"], 4)
        self.assertEqual(counts["relationships"]["CHUNK_OF"], 6)
        required = {a["policy_id"]: a["required"] for a in rows["applications"]}
        self.assertIs(required["local:A"], False)   # false 와 null 을 구분해 보존
        self.assertIsNone(required["local:B"])
        self.assertNotIn("period", rows["policies"][0])

    def test_required_without_basis_stops(self):
        with self.assertRaises(SystemExit):
            self.build([_policy("local:A", required=True, basis=None)])


class PublicFactsTests(unittest.TestCase):
    def test_contact_only_when_confirmed_and_required_only_with_basis(self):
        row = {"title": "t", "source_url": "u", "application_text": "방문", "application_method": "방문",
               "application_required": False, "application_basis": "별도 신청사항 없음", "department": "복지과",
               "contact": "033-1", "contact_status": "source_group_confirmed"}
        facts = G.public_policy_facts(row)
        self.assertEqual((facts["contact"], facts["application_required"]), ("033-1", False))
        hidden = G.public_policy_facts({**row, "contact_status": "legacy_candidate_review", "application_basis": None})
        self.assertNotIn("contact", hidden)
        self.assertNotIn("application_required", hidden)


class FakeSession:
    def __init__(self, release, policies=(), sections=(), fail=False):
        self.release, self.policies, self.sections, self.fail = release, policies, sections, fail

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def run(self, query, **params):
        if self.fail:
            raise ConnectionError("down")
        if "Release" in query:
            return FakeResult([self.release] if self.release else [])
        rows = self.policies if "Policy" in query else self.sections
        key = "policy_id" if "Policy" in query else "section_id"
        return FakeResult([r for r in rows if r[key] in params["ids"]])


class FakeResult(list):
    def single(self):
        return FakeRecord(self[0]) if self else None

    def __iter__(self):
        return (FakeRecord(r) for r in list.__iter__(self))


class FakeRecord(dict):
    def data(self):
        return dict(self)


class FakeDriver:
    def __init__(self, session):
        self.s = session

    def session(self, database=None):
        return self.s


SETTINGS = G.GraphSettings("bolt://x", "neo4j", "pw", "neo4j", VERSION)
READY = {"load": "ready", "release": "approved"}


class GraphLookupTests(unittest.TestCase):
    def test_not_ready_or_down_is_unavailable(self):
        for session in (FakeSession(None), FakeSession({"load": "failed", "release": "approved"}), FakeSession(READY, fail=True)):
            with self.assertRaises(G.GraphUnavailable):
                G.GraphLookup(SETTINGS, driver=FakeDriver(session)).lookup(["local:A"], [])

    def test_readiness_is_checked_on_every_lookup(self):
        session = FakeSession(READY)
        lookup = G.GraphLookup(SETTINGS, driver=FakeDriver(session))
        lookup.lookup(["local:A"], [])
        session.release = {"load": "loading", "release": "approved"}   # 같은 버전을 다시 적재하는 중
        with self.assertRaises(G.GraphUnavailable):
            lookup.lookup(["local:A"], [])

    def test_lookup_returns_public_values_and_missing(self):
        session = FakeSession(READY, policies=[{"policy_id": "local:A", "title": "t", "department": "복지과", "contact": "1",
                                                "contact_status": "unknown"}],
                              sections=[{"section_id": "sec1", "document_title": "안내서", "page_start": 10}])
        out = G.GraphLookup(SETTINGS, driver=FakeDriver(session)).lookup(["local:A", "local:Z"], ["sec1"])
        self.assertEqual(out["policies"]["local:A"], {"title": "t", "department": "복지과"})   # 미확인 연락처는 숨김
        self.assertEqual(out["sections"]["sec1"], {"document_title": "안내서", "page_start": 10})
        self.assertEqual(out["missing"], ["local:Z"])


APPLY_TEXT = "신청서식과 증빙서류를 읍면 행정복지센터 복지팀에 제출"


class QuoteSourceTests(unittest.TestCase):
    def test_quote_found_only_in_official_application_is_accepted(self):
        verdict = {"verdict": "partial", "reason": "r",
                   "documents": [{"no": 1, "relevant": True, "why": "신청 장소", "quote": "읍면 행정복지센터 복지팀에 제출"}]}
        with_official = V.quote_source({"text": "보청기 지원 대상 본문", "official": {"application_text": APPLY_TEXT}})
        self.assertEqual(V.parse_relevance(verdict, [with_official])[2], [1])
        with self.assertRaises(ValueError):   # 장부 없이 본문만이면 근거를 확인할 수 없다
            V.parse_relevance(verdict, [V.quote_source({"text": "보청기 지원 대상 본문"})])
        # 연락처는 인용 근거로 쓰지 않는다
        self.assertNotIn("033", V.quote_source({"text": "본문", "official": {"contact": "033-1"}}))


class FakeLookup:
    def __init__(self, fail=False, drop=()):
        self.fail, self.drop, self.calls = fail, set(drop), []

    def lookup(self, policy_ids, section_ids):
        self.calls.append((policy_ids, section_ids))
        if self.fail:
            raise G.GraphUnavailable("down")
        policies = {"local:식사배달": {"department": "횡성군 가족복지과", "contact": "033-340-2150",
                                    "application_text": APPLY_TEXT, "application_required": False}}
        policies = {k: v for k, v in policies.items() if k not in self.drop}
        return {"policies": policies,
                "sections": {"sec-급식": {"document_title": "노인보건복지사업안내", "page_start": 227}},
                "missing": [i for i in policy_ids if i not in policies] if self.drop else []}


class QuoteOfficialLLM(FakeLLM):
    """1번 문서는 장부의 신청 안내에서만 인용하고, 4번은 본문에서 인용하는 판정을 돌려준다."""

    def __call__(self, system_text, user_text):
        if "근거 검증기" in system_text:
            docs = json.loads(user_text)["documents"]
            self.evidence_calls.append((system_text, json.loads(user_text)))
            out = [{"no": d["no"], "relevant": d["no"] in (1, 4), "why": "요구에 답함" if d["no"] in (1, 4) else "",
                    "quote": (APPLY_TEXT if d["no"] == 1 else d["text"]) if d["no"] in (1, 4) else ""} for d in docs]
            return json.dumps({"verdict": "partial", "reason": "r", "documents": out}, ensure_ascii=False)
        return super().__call__(system_text, user_text)


class EnrichAndAnswerTests(unittest.TestCase):
    def setUp(self):
        try:
            import langgraph  # noqa: F401
        except ImportError:
            self.skipTest("langgraph 가 설치되지 않은 환경")
        from src.agents import graph as graph_module
        self.graph_module = graph_module
        intent = patch("src.agents.intent_check.classify_intent",
                       side_effect=lambda question, history, region: {"intent": "search", "search_query": question,
                                                                      "clarification_question": ""})
        intent.start()
        self.addCleanup(intent.stop)

    def invoke(self, lookup, llm=None):
        llm = llm or FakeLLM(judged("sufficient", [1, 4]))
        graph = self.graph_module.build_graph(grouped_search=FakeSearch(), llm_call=llm, graph_lookup=lookup)
        return graph.invoke({"question": "혼자 사는데 밥 갖다주는 데 없나?", "session_id": None, "region": REGION}), llm

    def test_official_values_reach_judge_and_answer_before_judgement(self):
        lookup = FakeLookup()
        result, llm = self.invoke(lookup)
        self.assertIn("sec-급식", lookup.calls[0][1])   # 안내서는 절 ID 로 찾는다
        self.assertIn("local:식사배달", lookup.calls[0][0])
        judged_docs = llm.evidence_calls[0][1]["documents"]
        self.assertEqual(judged_docs[0]["official"]["department"], "횡성군 가족복지과")   # 판정 전에 붙어 있다
        data = json.loads(llm.answer_prompts[0].split("\n", 1)[0])
        self.assertEqual(data["documents"][0]["official"]["contact"], "033-340-2150")
        self.assertEqual(data["documents"][1]["official"]["page_start"], 227)
        self.assertIn("official 은 같은 데이터 버전의 공식 장부 값", llm.answer_prompts[0])
        self.assertEqual(V.graph_status(result["retrieval_result"]), "ok")
        self.assertNotIn(V.GRAPH_UNAVAILABLE_NOTICE, result["answer"])

    def test_unavailable_graph_gives_partial_answer_with_notice(self):
        result, llm = self.invoke(FakeLookup(fail=True))
        self.assertEqual(result["answer_status"], "success")              # 부분 응답: 본문으로 답한다
        self.assertTrue(result["answer"].endswith(V.GRAPH_UNAVAILABLE_NOTICE))
        self.assertIn("신청 정보 장부를 확인하지 못했습니다", llm.answer_prompts[0])
        self.assertNotIn('"official"', llm.answer_prompts[0].split("\n", 1)[0])
        self.assertEqual(V.graph_status(result["retrieval_result"]), "unavailable")

    def test_judge_may_quote_official_application_only_in_the_graph(self):
        result, llm = self.invoke(FakeLookup(), llm=QuoteOfficialLLM(None))
        self.assertEqual(result["answer_status"], "success")
        kept = [d["parent_id"] for d in result["retrieved_docs"]]
        self.assertIn("local:식사배달", kept)          # 본문에 없는 신청 문장이어도 장부 값으로 확인돼 남는다
        no_graph, _ = self.invoke(None, llm=QuoteOfficialLLM(None))
        # 장부가 없으면 같은 인용을 확인할 수 없어 그 정책은 빠지고, 본문에서 인용한 4번 자료만 남는다
        self.assertNotIn("local:식사배달", [d["parent_id"] for d in no_graph["retrieved_docs"]])

    def test_policy_missing_from_graph_gets_notice_only_when_used(self):
        result, _ = self.invoke(FakeLookup(drop={"local:식사배달"}))
        self.assertEqual(V.graph_status(result["retrieval_result"]), "incomplete")
        self.assertTrue(result["answer"].endswith(V.GRAPH_UNAVAILABLE_NOTICE))   # 답변에 쓴 정책이 장부에서 빠짐
        unused, _ = self.invoke(FakeLookup(drop={"local:난임의료비"}))
        self.assertEqual(V.graph_status(unused["retrieval_result"]), "incomplete")
        self.assertNotIn(V.GRAPH_UNAVAILABLE_NOTICE, unused["answer"])           # 판정에서 빠진 정책이면 안내 불필요

    def test_no_lookup_in_test_graphs_is_disabled(self):
        result, llm = self.invoke(None)
        self.assertEqual(V.graph_status(result["retrieval_result"]), "disabled")
        self.assertNotIn(V.GRAPH_UNAVAILABLE_NOTICE, result["answer"])


if __name__ == "__main__":
    unittest.main()
