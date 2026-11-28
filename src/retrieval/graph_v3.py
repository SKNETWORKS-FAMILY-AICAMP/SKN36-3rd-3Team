"""4차(v3) Neo4j 조회: 검색된 정책·안내서 청크의 ID 로 같은 데이터 버전의 신청 안내·담당 부서·출처·안내서 위치를 꺼낸다.

- 적재 검사를 통과한(Release.load_status = ready) 버전만 조회한다. 아니면 GraphUnavailable.
- 공개 승인 필드만 돌려준다. 연락처는 출처가 확인된 것(contact_status = source_group_confirmed)만,
  신청 필요 여부는 근거 문장이 있을 때만 내보낸다. 사업 기간·검토 전 추출값은 내보내지 않는다.
- 조회할 때마다 data_version 조건을 붙이므로 다른 버전의 값이 섞이지 않는다.

접속 정보는 앱 설정(NEO4J_URI·NEO4J_USER·NEO4J_PASSWORD·NEO4J_DATABASE)을 쓴다. 서비스 전환 때 이 값을 v3 전용 Neo4j 로 바꾼다.
그 전에는 3차 Neo4j 를 가리키므로 Release 가 없어 GraphUnavailable 이 되고, 답변은 부분 응답으로 처리된다.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Mapping

CONFIRMED_CONTACT = "source_group_confirmed"


class GraphUnavailable(RuntimeError):
    """Neo4j 에 접속할 수 없거나, 그 데이터 버전이 검사를 통과한 상태로 적재돼 있지 않다."""


@dataclass(frozen=True)
class GraphSettings:
    uri: str
    user: str
    password: str
    database: str
    data_version: str


def load_graph_settings(data_version: str, env: Mapping[str, str] | None = None, prefix: str = "NEO4J") -> GraphSettings:
    """환경 변수에서 접속 정보를 읽는다. 접속하지 않는다. prefix='NEO4J_V3' 이면 v3 전용 값(전환 전 시험용)."""
    env = os.environ if env is None else env
    get = lambda k, d="": str(env.get(f"{prefix}_{k}") or d).strip()
    if not data_version:
        raise GraphUnavailable("데이터 버전이 없습니다.")
    return GraphSettings(uri=get("URI"), user=get("USER", "neo4j"), password=get("PASSWORD"),
                         database=get("DATABASE", "neo4j"), data_version=data_version)


POLICY_QUERY = """
UNWIND $ids AS pid
MATCH (p:Policy {data_version: $v, policy_id: pid})
OPTIONAL MATCH (p)-[:HAS_APPLICATION]->(a:Application {data_version: $v})
OPTIONAL MATCH (p)-[m:MANAGED_BY]->(g:Agency {data_version: $v})
RETURN pid AS policy_id, p.title AS title, p.source_url AS source_url,
       a.text AS application_text, a.method_name AS application_method, a.required AS application_required,
       a.basis_quote AS application_basis, g.name AS department, g.contact AS contact, m.contact_status AS contact_status
"""

SECTION_QUERY = """
UNWIND $ids AS sid
MATCH (s:Section {data_version: $v, section_id: sid})<-[:HAS_SECTION]-(d:Document {data_version: $v})
RETURN sid AS section_id, d.title AS document_title, d.publisher AS publisher, d.publication_year AS publication_year,
       s.chapter AS chapter, s.section AS section, s.page_start AS page_start, s.page_end AS page_end
"""


def public_policy_facts(row: Mapping[str, Any]) -> dict[str, Any]:
    """조회 결과에서 공개해도 되는 값만 남긴다."""
    facts: dict[str, Any] = {
        "title": row.get("title"),
        "source_url": row.get("source_url"),
        "application_text": row.get("application_text"),
        "application_method": row.get("application_method"),
        "department": row.get("department"),
    }
    if row.get("application_required") is not None and row.get("application_basis"):
        facts["application_required"] = row["application_required"]
        facts["application_basis"] = row["application_basis"]
    if row.get("contact") and row.get("contact_status") == CONFIRMED_CONTACT:
        facts["contact"] = row["contact"]
    return {k: v for k, v in facts.items() if v not in (None, "")}


class GraphLookup:
    """같은 데이터 버전의 장부 조회. 드라이버는 처음 조회할 때 만든다(그래프를 만들 때 Neo4j 가 꺼져 있어도 된다)."""

    def __init__(self, settings: GraphSettings, driver: Any = None):
        self.settings = settings
        self._driver = driver

    def _session(self):
        if self._driver is None:
            if not self.settings.uri:
                raise GraphUnavailable("Neo4j 주소가 없습니다.")
            from neo4j import GraphDatabase
            self._driver = GraphDatabase.driver(self.settings.uri, auth=(self.settings.user, self.settings.password),
                                                connection_timeout=5, max_transaction_retry_time=5)
        return self._driver.session(database=self.settings.database)

    def _check_ready(self, session) -> None:
        # 기억해 두지 않고 조회할 때마다 확인한다. 같은 버전을 다시 적재하는 중(loading)이거나 승인이 바뀌면 바로 막힌다.
        row = session.run("MATCH (r:Release {data_version: $v}) RETURN r.load_status AS load, r.release_status AS release",
                          v=self.settings.data_version).single()
        if row is None or row["load"] != "ready" or row["release"] != "approved":
            raise GraphUnavailable(f"이 데이터 버전이 검사를 통과한 상태로 적재돼 있지 않습니다: {self.settings.data_version}")

    def lookup(self, policy_ids: list[str], section_ids: list[str]) -> dict[str, Any]:
        policy_ids = list(dict.fromkeys(i for i in policy_ids if i))
        section_ids = list(dict.fromkeys(i for i in section_ids if i))
        try:
            with self._session() as session:
                self._check_ready(session)
                v = self.settings.data_version
                policies = {r["policy_id"]: public_policy_facts(r.data())
                            for r in session.run(POLICY_QUERY, ids=policy_ids, v=v)} if policy_ids else {}
                sections = {r["section_id"]: {k: x for k, x in r.data().items() if k != "section_id" and x not in (None, "")}
                            for r in session.run(SECTION_QUERY, ids=section_ids, v=v)} if section_ids else {}
        except GraphUnavailable:
            raise
        except Exception as exc:   # 접속 실패·인증 실패·시간 초과 등
            raise GraphUnavailable(f"Neo4j 조회 실패: {type(exc).__name__}") from exc
        return {
            "policies": policies, "sections": sections,
            "missing": [i for i in policy_ids if i not in policies] + [i for i in section_ids if i not in sections],
        }

    def close(self) -> None:
        if self._driver is not None:
            self._driver.close()
