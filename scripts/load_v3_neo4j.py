"""4차(v3) 승인 데이터를 v3 전용 Neo4j 에 적재하고 검사한다.

목적: 검색으로 찾은 정책·안내서 청크의 ID 로 같은 데이터 버전의 신청 안내·담당 부서·출처·안내서 위치를 조회하기 위한 장부.
검토 전 추출값(Need·자격 조건)과 정책 간 관계는 적재하지 않는다 (참고 파이프라인 문서의 2~4단계, 별도 확장).

노드: Release, Policy, Application, Agency, Region, PolicyChunk:Chunk, GuidelineChunk:Chunk, Section, Document
관계: (PolicyChunk)-[:CHUNK_OF]->(Policy), (GuidelineChunk)-[:CHUNK_OF]->(Section), (Document)-[:HAS_SECTION]->(Section),
      (Policy)-[:HAS_APPLICATION]->(Application), (Policy)-[:MANAGED_BY]->(Agency),
      (Policy)-[:REGISTERED_IN]->(Region), (Policy)-[:APPLIES_TO_CANDIDATE]->(Region), (Region 시군구)-[:PART_OF]->(Region 시도)
모든 노드·관계에 data_version 을 적고, 노드는 (data_version, ID) 가 하나만 생기게 잠근다.

진행: 승인·파일 해시 확인 → Release(load_status=loading) → 적재 → 검사(개수, 연결, 고아, 신청 필요 여부 근거, Qdrant 포인트 대조)
      → 모두 통과하면 load_status=ready, 아니면 failed. 조회 코드는 ready 인 버전만 쓴다.

실행 예 (접속 정보는 .env 의 NEO4J_V3_* 를 읽고 출력하지 않는다)
  uv run --no-project --python 3.12 --with neo4j --with qdrant-client --with python-dotenv python -X utf8 scripts/load_v3_neo4j.py \
      --data-dir <data/rag/nationwide_v3 폴더> --qdrant-collection welfare_chunks_v3_6efc3b7671b3 --report <검사 기록.json>
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import sys
import uuid
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAG_FILES = ("policy_graph_entities.jsonl", "policy_documents.jsonl", "policy_chunks.jsonl",
             "guideline_documents.jsonl", "guideline_chunks.jsonl")
CONFIRMED_CONTACT = "source_group_confirmed"
BATCH = 500

# (라벨, 식별 속성) — 모두 data_version 과 함께 하나만 생기게 잠근다.
NODE_KEYS = {
    "Release": "data_version",
    "Policy": "policy_id",
    "Application": "policy_id",
    "Agency": "agency_id",
    "Region": "region_key",
    "Chunk": "chunk_id",
    "Section": "section_id",
    "Document": "document_id",
}


def read_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def check_release(data_dir: Path) -> dict:
    """공개 승인 여부와 적재에 쓰는 파일의 해시를 확인한다. 하나라도 어긋나면 적재하지 않는다."""
    manifest = json.loads((data_dir / "release_manifest.json").read_text(encoding="utf-8"))
    if manifest.get("status") != "approved":
        raise SystemExit(f"[중단] 공개 승인되지 않은 데이터입니다: status={manifest.get('status')}")
    by_name = {Path(k).name: v for k, v in manifest["files"].items()}
    hashes = {}
    for name in RAG_FILES:
        if name not in by_name:
            raise SystemExit(f"[중단] 승인 기록에 없는 파일입니다: {name}")
        actual = file_sha256(data_dir / name)
        if actual != by_name[name]:
            raise SystemExit(f"[중단] 승인 기록과 해시가 다릅니다: {name}")
        hashes[name] = actual
    return {"manifest": manifest, "hashes": hashes}


def region_key(sido: str | None, sigungu: str | None) -> str:
    return f"{sido}|{sigungu or ''}"


def agency_id(name: str, contact: str | None, policy_id: str) -> str:
    # 이름만 같다고 합치지 않는다. 이름과 연락처가 모두 같을 때만 같은 부서로 본다. 연락처가 없으면 정책마다 따로 둔다.
    return f"{name}|{contact}" if contact else f"{name}|policy:{policy_id}"


def build_rows(data_dir: Path) -> dict:
    """원천 파일을 적재용 행으로 바꾼다. 중첩 JSON 은 명시적인 칸으로 바꾸고, false 와 null 을 구분해 보존한다."""
    data_version = json.loads((data_dir / "release_manifest.json").read_text(encoding="utf-8"))["data_version"]
    graph = read_jsonl(data_dir / "policy_graph_entities.jsonl")
    docs = {r["policy_id"]: r["metadata"] for r in read_jsonl(data_dir / "policy_documents.jsonl")}
    pchunks = read_jsonl(data_dir / "policy_chunks.jsonl")
    sections = read_jsonl(data_dir / "guideline_documents.jsonl")
    gchunks = read_jsonl(data_dir / "guideline_chunks.jsonl")

    problems = []
    for name, rows in (("policy_graph_entities", graph), ("policy_documents", list(docs.values())),
                       ("policy_chunks", pchunks), ("guideline_documents", sections), ("guideline_chunks", gchunks)):
        bad = [r for r in rows if (r.get("data_version") or (r.get("metadata") or {}).get("data_version")) != data_version]
        if bad:
            problems.append(f"{name}: 다른 데이터 버전 {len(bad)}건")
    if set(docs) != {g["policy_id"] for g in graph}:
        problems.append("policy_documents 와 policy_graph_entities 의 정책 ID 가 다름")
    if problems:
        raise SystemExit("[중단] " + "; ".join(problems))

    policies, applications, agencies, managed_by, regions, registered, candidates = [], [], {}, [], {}, [], []
    for g in graph:
        pid, md = g["policy_id"], docs[g["policy_id"]]
        if len(g["regions"]) != 1 or len(g["agencies"]) != 1 or len(g["evidence_refs"]) != 1:
            raise SystemExit(f"[중단] 정책당 지역·부서·출처가 하나가 아님: {pid}")
        reg, ag, app = g["regions"][0], g["agencies"][0], g["application"]
        policies.append({
            "policy_id": pid, "title": g["title"], "source_url": g["evidence_refs"][0]["source_url"],
            "source_type": g["evidence_refs"][0]["source_type"],
            # 아래는 저장만 하고 공개 조회에는 내보내지 않는다 (공개 필드 아님).
            "elderly_relevance": md.get("elderly_relevance"), "start_date": md.get("start_date"),
            "end_date": md.get("end_date"), "scope_status": reg.get("scope_status"),
        })
        basis = app.get("application_basis") or {}
        if app.get("application_required") is not None and not basis.get("quote"):
            raise SystemExit(f"[중단] 신청 필요 여부에 근거가 없음: {pid}")
        applications.append({
            "policy_id": pid, "text": app.get("application_text"), "method_name": app.get("application_method_name"),
            "required": app.get("application_required"),   # true / false / null 그대로
            "basis_quote": basis.get("quote"), "basis_url": basis.get("source_url"), "basis_checked_at": basis.get("checked_at"),
        })
        contact = ag.get("contact") or None
        aid = agency_id(ag["name"], contact, pid)
        agencies[aid] = {"agency_id": aid, "name": ag["name"], "contact": contact}
        managed_by.append({"policy_id": pid, "agency_id": aid, "role": ag["role"], "review_status": ag.get("review_status"),
                           "contact_status": md.get("contact_status")})
        rk = region_key(reg["sido_name"], reg.get("sigungu_name"))
        regions.setdefault(rk, {"region_key": rk, "sido_name": reg["sido_name"], "sigungu_name": reg.get("sigungu_name")})
        registered.append({"policy_id": pid, "region_key": rk, "review_status": reg.get("review_status")})
        for a in reg.get("applies_to") or []:
            ck = region_key(a["sido"], a.get("sigungu"))
            regions.setdefault(ck, {"region_key": ck, "sido_name": a["sido"], "sigungu_name": a.get("sigungu")})
            candidates.append({"policy_id": pid, "region_key": ck, "scope_status": reg.get("scope_status"),
                               "scope_basis": reg.get("scope_basis"), "candidate_scope": reg.get("candidate_scope")})
    # 시군구는 시도에 속한다. 시도 노드가 없으면 만든다.
    for r in list(regions.values()):
        if r["sigungu_name"]:
            sk = region_key(r["sido_name"], None)
            regions.setdefault(sk, {"region_key": sk, "sido_name": r["sido_name"], "sigungu_name": None})
    for r in regions.values():
        r["level"] = "sigungu" if r["sigungu_name"] else "sido"
    part_of = [{"child": r["region_key"], "parent": region_key(r["sido_name"], None)}
               for r in regions.values() if r["level"] == "sigungu"]

    policy_chunks = [{"chunk_id": c["chunk_id"], "point_id": c["id"], "policy_id": c["policy_id"]} for c in pchunks]
    if {c["policy_id"] for c in policy_chunks} - set(docs):
        raise SystemExit("[중단] 정책이 없는 정책 청크가 있음")

    documents, section_rows = {}, []
    for s in sections:
        m = s["metadata"]
        documents.setdefault(m["document_id"], {"document_id": m["document_id"], "title": m["title"], "publisher": m.get("publisher"),
                                                 "publication_year": m.get("publication_year"), "source_url": m.get("source_url")})
        section_rows.append({"section_id": s["section_id"], "document_id": m["document_id"], "chapter": m.get("chapter"),
                             "section": m.get("section"), "subsection": [str(x) for x in (m.get("subsection") or [])],
                             "page_start": m.get("page_start"), "page_end": m.get("page_end")})
    guideline_chunks = [{"chunk_id": c["chunk_id"], "point_id": c["id"], "section_id": c["section_id"]} for c in gchunks]
    if {c["section_id"] for c in guideline_chunks} - {s["section_id"] for s in section_rows}:
        raise SystemExit("[중단] 절이 없는 안내서 청크가 있음")

    return {
        "data_version": data_version, "policies": policies, "applications": applications,
        "agencies": list(agencies.values()), "managed_by": managed_by, "regions": list(regions.values()),
        "registered": registered, "candidates": candidates, "part_of": part_of,
        "policy_chunks": policy_chunks, "documents": list(documents.values()), "sections": section_rows,
        "guideline_chunks": guideline_chunks,
    }


def expected_counts(rows: dict) -> dict:
    return {
        "nodes": {"Policy": len(rows["policies"]), "Application": len(rows["applications"]), "Agency": len(rows["agencies"]),
                  "Region": len(rows["regions"]), "PolicyChunk": len(rows["policy_chunks"]),
                  "GuidelineChunk": len(rows["guideline_chunks"]), "Section": len(rows["sections"]),
                  "Document": len(rows["documents"]), "Release": 1},
        "relationships": {"HAS_APPLICATION": len(rows["applications"]), "MANAGED_BY": len(rows["managed_by"]),
                          "REGISTERED_IN": len(rows["registered"]), "APPLIES_TO_CANDIDATE": len(rows["candidates"]),
                          "PART_OF": len(rows["part_of"]),
                          "CHUNK_OF": len(rows["policy_chunks"]) + len(rows["guideline_chunks"]),
                          "HAS_SECTION": len(rows["sections"])},
    }


# --- 적재 -------------------------------------------------------------------------------------------

LOAD_STEPS = [
    ("policies", "UNWIND $rows AS r MERGE (n:Policy {data_version: $v, policy_id: r.policy_id}) SET n += r"),
    ("applications",
     "UNWIND $rows AS r MATCH (p:Policy {data_version: $v, policy_id: r.policy_id}) "
     "MERGE (a:Application {data_version: $v, policy_id: r.policy_id}) SET a += r "
     "MERGE (p)-[e:HAS_APPLICATION]->(a) SET e.data_version = $v"),
    ("agencies", "UNWIND $rows AS r MERGE (n:Agency {data_version: $v, agency_id: r.agency_id}) SET n += r"),
    ("managed_by",
     "UNWIND $rows AS r MATCH (p:Policy {data_version: $v, policy_id: r.policy_id}) "
     "MATCH (a:Agency {data_version: $v, agency_id: r.agency_id}) "
     "MERGE (p)-[e:MANAGED_BY]->(a) SET e.data_version = $v, e.role = r.role, e.review_status = r.review_status, "
     "e.contact_status = r.contact_status"),
    ("regions", "UNWIND $rows AS r MERGE (n:Region {data_version: $v, region_key: r.region_key}) SET n += r"),
    ("part_of",
     "UNWIND $rows AS r MATCH (c:Region {data_version: $v, region_key: r.child}) "
     "MATCH (p:Region {data_version: $v, region_key: r.parent}) MERGE (c)-[e:PART_OF]->(p) SET e.data_version = $v"),
    ("registered",
     "UNWIND $rows AS r MATCH (p:Policy {data_version: $v, policy_id: r.policy_id}) "
     "MATCH (g:Region {data_version: $v, region_key: r.region_key}) "
     "MERGE (p)-[e:REGISTERED_IN]->(g) SET e.data_version = $v, e.review_status = r.review_status"),
    ("candidates",
     "UNWIND $rows AS r MATCH (p:Policy {data_version: $v, policy_id: r.policy_id}) "
     "MATCH (g:Region {data_version: $v, region_key: r.region_key}) "
     "MERGE (p)-[e:APPLIES_TO_CANDIDATE]->(g) SET e.data_version = $v, e.scope_status = r.scope_status, "
     "e.scope_basis = r.scope_basis, e.candidate_scope = r.candidate_scope"),
    ("policy_chunks",
     "UNWIND $rows AS r MATCH (p:Policy {data_version: $v, policy_id: r.policy_id}) "
     "MERGE (c:Chunk {data_version: $v, chunk_id: r.chunk_id}) SET c:PolicyChunk, c += r "
     "MERGE (c)-[e:CHUNK_OF]->(p) SET e.data_version = $v"),
    ("documents", "UNWIND $rows AS r MERGE (n:Document {data_version: $v, document_id: r.document_id}) SET n += r"),
    ("sections",
     "UNWIND $rows AS r MATCH (d:Document {data_version: $v, document_id: r.document_id}) "
     "MERGE (s:Section {data_version: $v, section_id: r.section_id}) SET s += r "
     "MERGE (d)-[e:HAS_SECTION]->(s) SET e.data_version = $v"),
    ("guideline_chunks",
     "UNWIND $rows AS r MATCH (s:Section {data_version: $v, section_id: r.section_id}) "
     "MERGE (c:Chunk {data_version: $v, chunk_id: r.chunk_id}) SET c:GuidelineChunk, c += r "
     "MERGE (c)-[e:CHUNK_OF]->(s) SET e.data_version = $v"),
]


def ensure_constraints(session) -> None:
    for label, key in NODE_KEYS.items():
        props = "n.data_version" if key == "data_version" else f"(n.data_version, n.{key})"
        session.run(f"CREATE CONSTRAINT v3_{label.lower()}_key IF NOT EXISTS FOR (n:{label}) REQUIRE {props} IS UNIQUE")
    session.run("CREATE INDEX v3_chunk_point IF NOT EXISTS FOR (n:Chunk) ON (n.point_id)")


def run_batches(session, query: str, rows: list[dict], version: str) -> None:
    for i in range(0, len(rows), BATCH):
        session.run(query, rows=rows[i:i + BATCH], v=version).consume()


# --- 검사 -------------------------------------------------------------------------------------------

def db_counts(session, version: str) -> dict:
    nodes = {}
    for label in ("Policy", "Application", "Agency", "Region", "PolicyChunk", "GuidelineChunk", "Section", "Document", "Release"):
        nodes[label] = session.run(f"MATCH (n:{label} {{data_version: $v}}) RETURN count(n) AS c", v=version).single()["c"]
    rels = {}
    for t in ("HAS_APPLICATION", "MANAGED_BY", "REGISTERED_IN", "APPLIES_TO_CANDIDATE", "PART_OF", "CHUNK_OF", "HAS_SECTION"):
        rels[t] = session.run(f"MATCH ()-[e:{t} {{data_version: $v}}]->() RETURN count(e) AS c", v=version).single()["c"]
    return {"nodes": nodes, "relationships": rels}


INTEGRITY_CHECKS = {
    "정책마다 신청 안내 정확히 1개":
        "MATCH (p:Policy {data_version: $v}) WHERE COUNT { (p)-[:HAS_APPLICATION]->(:Application {data_version: $v}) } <> 1 "
        "RETURN count(p) AS bad",
    "정책마다 담당 부서 정확히 1개":
        "MATCH (p:Policy {data_version: $v}) WHERE COUNT { (p)-[:MANAGED_BY]->(:Agency {data_version: $v}) } <> 1 RETURN count(p) AS bad",
    "정책마다 등록 지역 정확히 1개":
        "MATCH (p:Policy {data_version: $v}) WHERE COUNT { (p)-[:REGISTERED_IN]->(:Region {data_version: $v}) } <> 1 RETURN count(p) AS bad",
    "청크마다 부모 정확히 1개":
        "MATCH (c:Chunk {data_version: $v}) WHERE COUNT { (c)-[:CHUNK_OF]->() } <> 1 RETURN count(c) AS bad",
    "정책 청크의 부모가 같은 정책":
        "MATCH (c:PolicyChunk {data_version: $v})-[:CHUNK_OF]->(p) WHERE NOT p:Policy OR c.policy_id IS NULL "
        "OR p.policy_id IS NULL OR p.policy_id <> c.policy_id OR p.data_version IS NULL OR p.data_version <> $v "
        "RETURN count(c) AS bad",
    "안내서 청크의 부모가 같은 절":
        "MATCH (c:GuidelineChunk {data_version: $v})-[:CHUNK_OF]->(s) WHERE NOT s:Section OR c.section_id IS NULL "
        "OR s.section_id IS NULL OR s.section_id <> c.section_id OR s.data_version IS NULL OR s.data_version <> $v "
        "RETURN count(c) AS bad",
    "필수 ID·포인트 ID 빠짐":
        "MATCH (n) WHERE n.data_version = $v AND ((n:Policy AND n.policy_id IS NULL) OR (n:Application AND n.policy_id IS NULL) "
        "OR (n:Agency AND (n.agency_id IS NULL OR n.name IS NULL)) OR (n:Region AND (n.region_key IS NULL OR n.sido_name IS NULL)) "
        "OR (n:Chunk AND (n.chunk_id IS NULL OR n.point_id IS NULL)) OR (n:Section AND n.section_id IS NULL) "
        "OR (n:Document AND n.document_id IS NULL)) RETURN count(n) AS bad",
    "절마다 책 정확히 1개":
        "MATCH (s:Section {data_version: $v}) WHERE COUNT { (:Document {data_version: $v})-[:HAS_SECTION]->(s) } <> 1 RETURN count(s) AS bad",
    "신청 필요 여부가 있으면 근거 문장도 있음":
        "MATCH (a:Application {data_version: $v}) WHERE a.required IS NOT NULL AND a.basis_quote IS NULL RETURN count(a) AS bad",
    "연결 없는 부서·지역 없음":
        "MATCH (n) WHERE n.data_version = $v AND (n:Agency OR n:Region) AND NOT (n)--() RETURN count(n) AS bad",
    "다른 버전과 이어진 관계 없음":
        "MATCH (a)-[e]->(b) WHERE (e.data_version = $v OR a.data_version = $v OR b.data_version = $v) AND (e.data_version IS NULL "
        "OR a.data_version IS NULL OR b.data_version IS NULL OR e.data_version <> $v OR a.data_version <> $v OR b.data_version <> $v) "
        "RETURN count(e) AS bad",
}


def qdrant_check(session, rows: dict, url: str, collection: str) -> dict:
    """Qdrant 의 승인된 포인트, 원천 파일, Neo4j 청크가 (포인트 ID, 청크 ID, 부모 ID) 단위로 모두 같은지 본다.

    컬렉션 전체 포인트 수가 '이 버전 + release_status=approved' 포인트 수와 같아야 한다(미승인·다른 버전이 섞이면 실패).
    """
    from qdrant_client import QdrantClient, models

    version = rows["data_version"]
    client = QdrantClient(url=url, timeout=60)
    flt = models.Filter(must=[
        models.FieldCondition(key="metadata.data_version", match=models.MatchValue(value=version)),
        models.FieldCondition(key="metadata.release_status", match=models.MatchValue(value="approved")),
    ])
    q, offset = set(), None
    while True:
        points, offset = client.scroll(collection, scroll_filter=flt, limit=1000, offset=offset,
                                       with_payload=["metadata"], with_vectors=False)
        for p in points:
            md = (p.payload or {}).get("metadata") or {}
            q.add((str(p.id), md.get("chunk_id"), md.get("parent_id")))
        if offset is None:
            break
    total = client.count(collection, exact=True).count
    expected = ({(c["point_id"], c["chunk_id"], c["policy_id"]) for c in rows["policy_chunks"]}
                | {(c["point_id"], c["chunk_id"], c["section_id"]) for c in rows["guideline_chunks"]})
    n = {(r["point_id"], r["chunk_id"], r["parent"]) for r in session.run(
        "MATCH (c:Chunk {data_version: $v})-[:CHUNK_OF]->(p) "
        "RETURN c.point_id AS point_id, c.chunk_id AS chunk_id, coalesce(p.policy_id, p.section_id) AS parent", v=version)}
    return {"qdrant_approved_points": len(q), "qdrant_points_total": total, "file_chunks": len(expected),
            "neo4j_chunks": len(n), "qdrant_vs_file_diff": len(q ^ expected), "neo4j_vs_file_diff": len(n ^ expected),
            "ok": q == expected == n and total == len(q)}


def value_check(session, rows: dict) -> dict:
    """개수만이 아니라 값도 원천 파일과 같은지 본다: 정책 이름·출처, 신청 안내(false/null 구분), 담당 부서·연락처·연락처 상태,
    등록 지역, 안내서 절의 책·쪽·장."""
    v = rows["data_version"]
    agencies = {a["agency_id"]: a for a in rows["agencies"]}
    managed = {m["policy_id"]: m for m in rows["managed_by"]}
    registered = {r["policy_id"]: r["region_key"] for r in rows["registered"]}
    apps = {a["policy_id"]: a for a in rows["applications"]}
    expected_p = {}
    for p in rows["policies"]:
        pid = p["policy_id"]
        a, m = apps[pid], managed[pid]
        g = agencies[m["agency_id"]]
        expected_p[pid] = [p["title"], p["source_url"], a["text"], a["method_name"], a["required"], a["basis_quote"],
                           g["name"], g["contact"], m["contact_status"], registered[pid]]
    got_p = {r["pid"]: list(r["vals"]) for r in session.run(
        "MATCH (p:Policy {data_version: $v})-[:HAS_APPLICATION]->(a:Application) MATCH (p)-[m:MANAGED_BY]->(g:Agency) "
        "MATCH (p)-[:REGISTERED_IN]->(r:Region) RETURN p.policy_id AS pid, [p.title, p.source_url, a.text, a.method_name, "
        "a.required, a.basis_quote, g.name, g.contact, m.contact_status, r.region_key] AS vals", v=v)}
    expected_s = {s["section_id"]: [s["document_id"], s["page_start"], s["page_end"], s["chapter"]] for s in rows["sections"]}
    got_s = {r["sid"]: list(r["vals"]) for r in session.run(
        "MATCH (d:Document {data_version: $v})-[:HAS_SECTION]->(s:Section) "
        "RETURN s.section_id AS sid, [d.document_id, s.page_start, s.page_end, s.chapter] AS vals", v=v)}
    bad_p = [k for k in expected_p if got_p.get(k) != expected_p[k]] + [k for k in got_p if k not in expected_p]
    bad_s = [k for k in expected_s if got_s.get(k) != expected_s[k]] + [k for k in got_s if k not in expected_s]
    return {"policy_value_mismatch": len(bad_p), "section_value_mismatch": len(bad_s), "examples": (bad_p + bad_s)[:5],
            "application_required_in_db": dict(Counter(str(vals[4]) for vals in got_p.values())),
            "ok": not bad_p and not bad_s}


def check_target(session, uri: str) -> dict:
    """v3 전용 Neo4j 인지 확인한다. 앱이 쓰는 주소와 같거나, 3차 라벨·데이터 버전 없는 노드가 있으면 쓰지 않는다."""
    app_uri = os.getenv("NEO4J_URI", "").strip()
    if app_uri and app_uri == uri:
        raise SystemExit(f"[중단] NEO4J_V3_URI 가 앱이 쓰는 NEO4J_URI 와 같습니다: {uri}")
    legacy = session.run("MATCH (n) WHERE n:RagABPolicy OR n:RagABChunk OR n:RagABFixedChunk OR n:RagABSection "
                         "OR n:RagABDocument RETURN count(n) AS c").single()["c"]
    unversioned = session.run("MATCH (n) WHERE n.data_version IS NULL RETURN count(n) AS c").single()["c"]
    if legacy or unversioned:
        raise SystemExit(f"[중단] v3 전용 DB 가 아닙니다 (3차 라벨 {legacy}개, 데이터 버전 없는 노드 {unversioned}개). 쓰지 않습니다.")
    releases = [dict(r) for r in session.run("MATCH (r:Release) RETURN r.data_version AS v, r.load_status AS s ORDER BY v")]
    return {"app_uri": app_uri, "legacy_nodes": 0, "unversioned_nodes": 0, "existing_releases": releases}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="v3 승인 데이터를 v3 전용 Neo4j 에 적재하고 검사")
    ap.add_argument("--data-dir", type=Path, required=True)
    ap.add_argument("--qdrant-url", default="http://localhost:6333")
    ap.add_argument("--qdrant-collection", required=True)
    ap.add_argument("--report", type=Path, required=True)
    ap.add_argument("--replace", action="store_true", help="같은 버전이 이미 있으면 지우고 다시 적재")
    args = ap.parse_args()
    if args.report.exists():
        raise SystemExit(f"[중단] 검사 기록이 이미 있습니다 (덮어쓰지 않음): {args.report}")

    release = check_release(args.data_dir)
    rows = build_rows(args.data_dir)
    version = rows["data_version"]
    expected = expected_counts(rows)
    print("적재할 개수:", json.dumps(expected, ensure_ascii=False))

    from dotenv import load_dotenv
    from neo4j import GraphDatabase
    load_dotenv(ROOT / ".env")
    uri, user, password = os.environ["NEO4J_V3_URI"], os.environ["NEO4J_V3_USER"], os.environ["NEO4J_V3_PASSWORD"]
    database = os.getenv("NEO4J_V3_DATABASE", "neo4j")
    load_id = uuid.uuid4().hex[:12]
    report = {"data_version": version, "load_id": load_id, "uri": uri, "database": database,
              "started_at": datetime.datetime.now().isoformat(timespec="seconds"),
              "file_sha256": release["hashes"], "expected": expected}

    def write_report(extra: dict) -> None:
        report.update(extra, finished_at=datetime.datetime.now().isoformat(timespec="seconds"))
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")

    with GraphDatabase.driver(uri, auth=(user, password)) as driver, driver.session(database=database) as session:
        report["target"] = check_target(session, uri)
        existing = session.run("MATCH (r:Release {data_version: $v}) RETURN r.load_status AS s", v=version).single()
        if existing and not args.replace:
            raise SystemExit(f"[중단] 이 버전이 이미 있습니다 (load_status={existing['s']}). 다시 적재하려면 --replace")
        if existing:
            session.run("MATCH (n {data_version: $v}) CALL (n) { DETACH DELETE n } IN TRANSACTIONS OF 1000 ROWS", v=version).consume()
        ensure_constraints(session)
        m = release["manifest"]
        session.run("MERGE (r:Release {data_version: $v}) SET r.release_status = $status, r.approved_by = $by, "
                    "r.approved_at = $at, r.load_status = 'loading', r.load_id = $load_id, r.file_sha256 = $hashes",
                    v=version, status=m["status"], by=m.get("approved_by"), at=m.get("approved_at"),
                    load_id=load_id, hashes=json.dumps(release["hashes"], ensure_ascii=False)).consume()
        try:
            for name, query in LOAD_STEPS:
                run_batches(session, query, rows[name], version)
                print(f"  적재: {name} {len(rows[name])}")
            counts = db_counts(session, version)
            integrity = {name: session.run(q, v=version).single()["bad"] for name, q in INTEGRITY_CHECKS.items()}
            values = value_check(session, rows)
            qdrant = qdrant_check(session, rows, args.qdrant_url, args.qdrant_collection)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            try:
                session.run("MATCH (r:Release {data_version: $v}) SET r.load_status = 'failed'", v=version).consume()
            except Exception as mark_exc:   # DB 가 죽었어도 보고서는 남긴다
                error += f" / 실패 상태 기록도 실패: {type(mark_exc).__name__}"
            finally:
                write_report({"load_status": "failed", "error": error})
            raise SystemExit(f"[실패] 적재 중 오류: {error}") from exc
        checks = {"counts_match": counts == expected, "integrity_zero": all(v == 0 for v in integrity.values()),
                  "values_match": values["ok"], "qdrant_match": qdrant["ok"]}
        status = "ready" if all(checks.values()) else "failed"
        session.run("MATCH (r:Release {data_version: $v}) SET r.load_status = $s, r.loaded_at = $t, r.counts = $c",
                    v=version, s=status, t=datetime.datetime.now().isoformat(timespec="seconds"),
                    c=json.dumps(counts, ensure_ascii=False)).consume()

    write_report({"counts": counts, "integrity_bad_counts": integrity, "values": values, "qdrant": qdrant, "checks": checks,
                  "load_status": status})
    print("검사:", json.dumps(checks, ensure_ascii=False))
    print("값 대조:", json.dumps(values, ensure_ascii=False))
    print("무결성(0이어야 함):", json.dumps(integrity, ensure_ascii=False))
    print("Qdrant 대조:", json.dumps(qdrant, ensure_ascii=False))
    print(f"load_status={status}, 기록: {args.report}")
    if status != "ready":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
