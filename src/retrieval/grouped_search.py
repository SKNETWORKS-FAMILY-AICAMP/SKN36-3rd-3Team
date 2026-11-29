"""묶음별 검색 (B2). 4차(v3) 모드에서만 쓴다. 아직 에이전트·API 에 연결하지 않았다(B3·B4).

3차 방식은 지역 구분 없이 전체에서 상위 몇 개를 뽑은 뒤 지역을 걸러서, 전국 PDF에 밀려 지역 정책이 남지 않는 일이 많았다.
여기서는 Qdrant 에서 처음부터 묶음마다 따로 찾는다.

  local      : 고른 지역에 적용되는 지역 정책 (답변 근거). 시도만 골랐으면 그 시도 안의 지역 정책 후보.
  national   : 전국 자료 (답변 근거). 절마다 한 칸이고, 같은 절의 다음 조각(점수순 2개까지)을 그 칸에 붙인다.
               색인·빈 서식·기관 운영자용 절은 검색 설정(national_exclusions.json)으로 뺀다(데이터는 그대로).
  unverified : 고른 시도에 등록됐지만 적용 지역이 확정되지 않은 자료. 답변 근거가 아니라 별도 목록.
  reference  : 전국을 직접 골랐을 때의 지역 정책. 어느 지역 것인지 밝힌 참고 후보.

이 모듈은 후보를 정확히 가져오는 것까지만 한다. 점수로 자르지 않는다. 정책이 없는 지역에서도 무관한 후보가
높은 점수로 나올 수 있으므로, 질문과 관련이 있는지는 뒤의 근거 판정 단계가 본다.
결과가 비었거나 적다고 해서 "정책이 없다"는 뜻은 아니다(info 의 short·dropped 를 함께 본다).
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from . import region_rules as R
from .config import RetrievalConfigError, RetrievalSettings, V3_RELEASE_STATUS, V3_VECTOR_SIZE, load_settings, verify_v3_collection

logger = logging.getLogger(__name__)

PAGE = 64                 # Qdrant 에서 한 번에 받는 청크 수
MAX_PAGES = 8             # 목표 개수를 못 채우면 이어서 받는 횟수 한도 (최대 512청크)
NATIONAL_PARTS = 2        # 전국 PDF 한 칸에 붙이는 같은 절의 조각 수 (점수순). 조각은 800자 이하라 두 개를 붙여도 판정 입력 한도 안이다.
EXCLUSIONS_PATH = Path(__file__).with_name("national_exclusions.json")
NL = "\n"
VECTOR_CHUNKS = 256       # 전국 벡터 순위를 만들 때 받는 조각 수 (전수 비교)
KEYWORD_TOP = 200         # 섞을 때 쓰는 낱말 순위 길이. 낱말이 하나도 안 맞은 절(점수 0)은 넣지 않는다.
RRF_K = 60                # 순위 섞기(RRF) 상수
GROUPS = ("local", "national", "unverified", "reference")
_verified: set[tuple[str, str, str]] = set()   # 점검에 성공한 (서버, 컬렉션, 데이터 버전). 실패는 기억하지 않는다.


@lru_cache(maxsize=4)
def _client_for(url: str) -> Any:
    """설정에 적힌 서버로 접속한다. 점검한 서버와 검색하는 서버가 달라지지 않게, 환경 변수가 아니라 설정값을 쓴다."""
    from qdrant_client import QdrantClient
    return QdrantClient(url=url, api_key=os.getenv("QDRANT_API_KEY") or None, timeout=30)


def _default_embed(question: str) -> list[float]:
    """3차와 같은 모델·판. 문서를 임베딩할 때처럼 줄바꿈은 빈칸으로 바꾼다."""
    from .qdrant_retriever import _embedding_model
    return _embedding_model().encode(question.replace("\n", " "), normalize_embeddings=True, convert_to_numpy=True).tolist()


_region_keys_cache: dict[tuple[str, str, str], list[str]] = {}


def known_region_keys(settings: RetrievalSettings, client: Any = None) -> list[str]:
    """데이터에 있는 지역 키("시도|시군구") 목록. 질문 속 지역 이름을 알아보는 데 쓴다. 성공한 결과만 기억한다."""
    key = (settings.qdrant_url, settings.collection, str(settings.data_version))
    if key not in _region_keys_cache:
        client = client if client is not None else _client_for(settings.qdrant_url)
        _ensure_verified(client, settings)
        response = client.facet(collection_name=settings.collection, key="metadata.applies_to_keys",
                                facet_filter=_filter(settings), limit=5000, exact=True)
        keys = sorted(str(h.value) for h in response.hits if "|" in str(h.value))
        if not keys:
            raise RetrievalConfigError("데이터에서 지역 키를 하나도 찾지 못했습니다.")
        _region_keys_cache[key] = keys
    return _region_keys_cache[key]


def _ensure_verified(client: Any, settings: RetrievalSettings) -> None:
    key = (settings.qdrant_url, settings.collection, str(settings.data_version))
    if key not in _verified:
        verify_v3_collection(client, settings)   # 실패하면 RetrievalConfigError 로 검색을 멈춘다.
        _verified.add(key)


def _filter(settings: RetrievalSettings, must_not_unknown: bool = False, **match: str) -> dict[str, Any]:
    """모든 묶음에 데이터 버전·승인 상태 조건을 매번 붙인다 (컬렉션 점검을 통과했더라도)."""
    must = [
        {"key": "metadata.data_version", "match": {"value": settings.data_version}},
        {"key": "metadata.release_status", "match": {"value": V3_RELEASE_STATUS}},
    ]
    must += [{"key": f"metadata.{name}", "match": {"value": value}} for name, value in match.items()]
    flt: dict[str, Any] = {"must": must}
    if must_not_unknown:   # 적용 지역이 정해진 정책 전부 (상태 이름이 candidate 에서 confirmed 로 바뀌어도 빠지지 않게)
        flt["must_not"] = [{"key": "metadata.scope_status", "match": {"value": "unknown"}}]
    return flt


def _doc(hit: Any, group: str) -> dict[str, Any]:
    """Qdrant 결과 하나를 3차 검색(search_qdrant)과 같은 모양의 문서로 바꾸고, 어느 묶음인지 붙인다."""
    payload = getattr(hit, "payload", None) or {}
    md = dict(payload.get("metadata") or {})
    kind = md.get("record_type")
    return {
        "id": str(getattr(hit, "id", "")),
        "chunk_id": md.get("chunk_id"),
        "parent_id": md.get("parent_id"),
        "record_type": kind,
        "policy_id": md.get("policy_id") if kind == "policy" else None,
        "section_id": md.get("section_id") if kind == "guideline" else None,
        "text": payload.get("page_content") or "",
        "score": float(getattr(hit, "score", 0.0)),
        "title": md.get("title"),
        "source_url": md.get("source_url"),
        "metadata": md,
        "evidence_group": group,
        "region_keys": list(md.get("applies_to_keys") or []),
    }


class _PolicyPicker:
    """점수순으로 오는 청크에서 정책마다 첫(가장 점수 높은) 청크만 남긴다."""

    def __init__(self, k: int) -> None:
        self.k, self.seen, self.out = k, set(), []

    def add(self, d: dict) -> None:
        pid = d["policy_id"]
        if pid and pid not in self.seen and len(self.out) < self.k:
            self.seen.add(pid)
            self.out.append(d)


def _keyword_tokens(text: str) -> list[str]:
    """낱말 검색용 토큰: 한글·영숫자 낱말 + 한글 낱말의 두 글자 조각 (조사·띄어쓰기 차이를 흡수한다. 예: '안부 확인'·'안부확인')."""
    out: list[str] = []
    for w in re.findall(r"[가-힣A-Za-z0-9]+", str(text)):
        out.append(w)
        if len(w) >= 2 and re.fullmatch(r"[가-힣]+", w):
            out += [w[i:i + 2] for i in range(len(w) - 1)]
    return out


class _KeywordIndex:
    """전국 자료의 절 단위 낱말(BM25) 색인. 같은 컬렉션·데이터 버전의 포인트로 만든다 (데이터 파일을 따로 읽지 않는다).

    어르신 말과 안내서 말이 달라 뜻 비교(벡터)만으로는 놓치는 절을, 낱말이 겹치는 절로 보완한다(2026-11-29 측정).
    절 본문은 조각을 원문 순서로 잇되 겹치는 부분은 한 번만 넣어, 조각 겹침 때문에 낱말 수가 부풀지 않게 한다.
    절마다 낱말이 가장 잘 맞은 조각도 기억해, 그 조각이 답변 근거에서 빠지지 않게 한다.
    """

    K1, B = 1.2, 0.75

    def __init__(self, points: list[Any]) -> None:
        by_section: dict[str, list[Any]] = {}
        self._points: dict[str, Any] = {}
        for p in points:
            md = (getattr(p, "payload", None) or {}).get("metadata") or {}
            sid = md.get("section_id") or md.get("parent_id") or md.get("policy_id")
            if not sid or not md.get("chunk_id"):
                continue
            by_section.setdefault(str(sid), []).append(p)
            self._points[str(md["chunk_id"])] = p
        self.sections: list[str] = []
        self._tf: list[Counter] = []
        self._len: list[int] = []
        self._chunks: dict[str, list[tuple[str, Counter, int]]] = {}
        for sid, pts in by_section.items():
            docs = sorted((_doc(p, "national") for p in pts),
                          key=lambda d: (_chunk_no(d) is None, _chunk_no(d) or 0, str(d.get("chunk_id") or "")))
            text = docs[0]["text"]
            for prev, d in zip(docs, docs[1:]):
                a, b = _chunk_no(prev), _chunk_no(d)
                text = _join_text(text, d["text"], adjacent=a is not None and b is not None and b == a + 1)
            tf = Counter(_keyword_tokens(text))
            self.sections.append(sid)
            self._tf.append(tf)
            self._len.append(sum(tf.values()))
            chunk_list = []
            for d in docs:
                ctf = Counter(_keyword_tokens(d["text"]))
                chunk_list.append((str(d["chunk_id"]), ctf, sum(ctf.values())))
            self._chunks[sid] = chunk_list
        self._df = Counter(tok for tf in self._tf for tok in tf)
        self._n = len(self.sections)
        self._avg = (sum(self._len) / self._n) if self._n else 1.0
        chunk_lens = [n for lst in self._chunks.values() for _, _, n in lst]
        self._avg_chunk = (sum(chunk_lens) / len(chunk_lens)) if chunk_lens else 1.0

    def _score(self, tf: Counter, length: int, avg: float, query: set[str]) -> float:
        score = 0.0
        for tok in query:
            f = tf.get(tok)
            if f:
                df = self._df[tok]
                idf = math.log(1 + (self._n - df + 0.5) / (df + 0.5))
                score += idf * f * (self.K1 + 1) / (f + self.K1 * (1 - self.B + self.B * length / avg))
        return score

    def rank(self, query: str, excluded: frozenset[str], limit: int) -> list[tuple[str, str]]:
        """낱말이 맞는 절을 점수순으로 (절, 낱말이 가장 잘 맞은 조각). 점수 0 인 절과 제외 목록의 절은 넣지 않는다."""
        q = set(_keyword_tokens(query))
        if not q:
            return []
        scored = [(self._score(tf, n, self._avg, q), sid) for sid, tf, n in zip(self.sections, self._tf, self._len)
                  if sid not in excluded]
        scored = sorted((x for x in scored if x[0] > 0), key=lambda x: -x[0])[:limit]
        out = []
        for _, sid in scored:
            best = max(self._chunks[sid], key=lambda c: self._score(c[1], c[2], self._avg_chunk, q))
            out.append((sid, best[0]))
        return out

    def point(self, chunk_id: str) -> Any:
        return self._points.get(chunk_id)


_keyword_cache: dict[tuple[str, str, str], _KeywordIndex] = {}


def _keyword_index(client: Any, settings: RetrievalSettings) -> _KeywordIndex:
    """전국 포인트를 한 번 읽어 낱말 색인을 만든다. 성공한 것만 (서버, 컬렉션, 데이터 버전)별로 기억한다.

    승인되지 않았거나 다른 버전의 자료가 섞여 있으면 RetrievalConfigError 로 검색을 멈춘다(대체 동작 없음).
    """
    key = (settings.qdrant_url, settings.collection, str(settings.data_version))
    if key in _keyword_cache:
        return _keyword_cache[key]
    flt = _filter(settings, applies_to_keys=R.NATIONAL_KEY)
    points: list[Any] = []
    offset = None
    for _ in range(1000):
        batch, offset = client.scroll(collection_name=settings.collection, scroll_filter=flt, limit=256, offset=offset,
                                      with_payload=True, with_vectors=False)
        for p in batch:
            md = (getattr(p, "payload", None) or {}).get("metadata") or {}
            if md.get("data_version") != settings.data_version or md.get("release_status") != V3_RELEASE_STATUS:
                raise RetrievalConfigError(f"승인되지 않았거나 다른 버전의 자료가 있습니다: {md.get('chunk_id')}")
        points += list(batch)
        if offset is None:
            break
    else:
        raise RuntimeError("전국 자료를 끝까지 읽지 못했습니다.")
    if not points:
        raise RuntimeError("전국 자료가 없습니다.")
    index = _KeywordIndex(points)
    _keyword_cache[key] = index
    return index


def _rrf(*rankings: list[str]) -> list[str]:
    """여러 순위를 섞는다(Reciprocal Rank Fusion). 한쪽에만 있어도 들어오고, 양쪽 모두 높으면 위로 간다."""
    score: dict[str, float] = {}
    first_seen: dict[str, int] = {}
    for ranking in rankings:
        for i, sid in enumerate(ranking):
            score[sid] = score.get(sid, 0.0) + 1.0 / (RRF_K + i + 1)
            first_seen.setdefault(sid, len(first_seen))
    return sorted(score, key=lambda s: (-score[s], first_seen[s]))


_REGION_PARTICLES = "에서|에게|에|의|은|는|이|가|도|로|으로|랑|하고"


def _keyword_query(question: str, selection: R.RegionSelection) -> str:
    """낱말 검색어: 고른 지역의 이름(시도·시군구)만 뺀다. 안내서에는 지역 이름이 거의 없어 엉뚱한 절이 맞는 것을 막는다.

    지역 이름으로 따로 쓰인 자리만 뺀다(앞이 글자가 아니고, 뒤가 끝·띄어쓰기·문장부호·조사). 다른 낱말의 일부는 건드리지 않는다
    (예: 서울 중구를 골랐을 때 '중구난방'의 '중구'는 그대로 둔다).
    """
    text = str(question)
    for name in (selection.sigungu, selection.sido):
        if name:
            pattern = rf"(?<![가-힣A-Za-z0-9]){re.escape(name)}(?=$|[^가-힣A-Za-z0-9]|(?:{_REGION_PARTICLES})(?![가-힣]))"
            text = re.sub(pattern, " ", text)
    return text


def _section_of(d: dict) -> str:
    return d["section_id"] or d["parent_id"] or d["id"]


def _chunk_no(d: dict) -> int | None:
    tail = str(d.get("chunk_id") or "").rsplit(":", 1)[-1]
    return int(tail) if tail.isdigit() else None


GAP_MARK = NL + "(… 중간 생략 …)" + NL   # 떨어진 조각 사이. 앞뒤가 이어진 글처럼 읽히거나, 인용이 틈을 건너 맞춰지지 않게 한다.


def _join_text(first: str, second: str, adjacent: bool = True) -> str:
    """두 조각을 붙인다. 이어진 조각이면 겹치는 부분(앞 조각 끝 = 뒤 조각 처음)을 한 번만 쓰고,
    떨어진 조각이면 사이에 '중간 생략' 표시를 넣는다."""
    if not adjacent:
        return first.rstrip() + GAP_MARK + second.lstrip()
    for n in range(min(len(first), len(second), 400), 19, -1):
        if first.endswith(second[:n]):
            return first + second[n:]
    return first.rstrip() + NL + second.lstrip()


def _merge_parts(parts: list[dict]) -> dict:
    """같은 절의 조각을 원문 순서대로 붙인 문서 하나. 대표(점수 1등) 조각의 ID·점수를 그대로 쓴다.

    출처에 쓰도록 조각마다 ID·쪽(parts)을 남기고, metadata 의 쪽 범위는 조각 전체로 넓힌다.
    """
    best = parts[0]
    if len(parts) == 1:
        return best
    ordered = sorted(parts, key=lambda d: (_chunk_no(d) is None, _chunk_no(d) or 0, str(d.get("chunk_id") or "")))
    text = ordered[0]["text"]
    for prev, d in zip(ordered, ordered[1:]):
        a, b = _chunk_no(prev), _chunk_no(d)
        text = _join_text(text, d["text"], adjacent=a is not None and b is not None and b == a + 1)
    pages = [(d.get("metadata") or {}) for d in ordered]
    starts = [m.get("page_start") for m in pages if isinstance(m.get("page_start"), int)]
    ends = [m.get("page_end") for m in pages if isinstance(m.get("page_end"), int)]
    md = dict(best.get("metadata") or {})
    if starts:
        md["page_start"] = min(starts)
    if ends:
        md["page_end"] = max(ends)
    return {**best, "text": text, "metadata": md, "chunk_ids": [d.get("chunk_id") for d in ordered],
            "parts": [{"chunk_id": d.get("chunk_id"), "page_start": m.get("page_start"), "page_end": m.get("page_end")}
                      for d, m in zip(ordered, pages)]}


@lru_cache(maxsize=4)
def _read_exclusions(path: str) -> dict[str, Any] | None:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def national_exclusions(settings: RetrievalSettings, path: Path | None = None) -> tuple[frozenset[str], str]:
    """전국 검색에서 뺄 절과 적용 상태(applied / missing / other_version / bad_hash).

    목록은 데이터 버전마다 따로 만든다. 버전이 다르거나 내용 지문이 맞지 않으면 적용하지 않고 경고만 남긴다
    (다른 버전의 절 ID 를 빼면 엉뚱한 절이 빠질 수 있어서다. 빼지 않으면 품질만 예전으로 돌아간다).
    """
    data = _read_exclusions(str(path or EXCLUSIONS_PATH))
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        return frozenset(), "missing"
    if data.get("data_version") != settings.data_version:
        return frozenset(), "other_version"
    entries = data["entries"]
    digest = hashlib.sha256(json.dumps(entries, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    if digest != data.get("entries_sha256"):
        return frozenset(), "bad_hash"
    return frozenset(str(e["section_id"]) for e in entries if isinstance(e, dict) and e.get("section_id")), "applied"


def search_grouped(
    question: str,
    selection: R.RegionSelection,
    *,
    settings: RetrievalSettings | None = None,
    client: Any = None,
    embed: Callable[[str], list[float]] | None = None,
    local_k: int = 5,
    national_k: int = 5,
    unverified_k: int = 3,
    exact: bool = False,
) -> dict[str, Any]:
    """질문을 한 번 임베딩하고, 고른 지역에 맞는 묶음마다 Qdrant 에서 따로 찾는다 (읽기 전용).

    돌려주는 값: {"local": [...], "national": [...], "unverified": [...], "reference": [...], "info": {...}}
    - local_k·national_k·unverified_k 는 조정 전 임시값이다.
    - exact=True 면 근사 검색 대신 전수 비교를 한다(평가용. 느리지만 순위가 정확하다).
    - info.dropped : 필터로 받아 왔지만 지역 규칙과 맞지 않아 뺀 건수. 0 이어야 정상이다.
    - info.short   : 받아 올 수 있는 한도까지 받았는데도 목표 개수를 못 채운 묶음.
    """
    if not isinstance(question, str) or not question.strip():
        raise ValueError("question은 비어 있을 수 없습니다.")
    if not isinstance(selection, R.RegionSelection):
        raise TypeError("selection 은 region_rules.RegionSelection 이어야 합니다.")
    for name, k in (("local_k", local_k), ("national_k", national_k), ("unverified_k", unverified_k)):
        if not isinstance(k, int) or isinstance(k, bool) or not 1 <= k <= 20:
            raise ValueError(f"{name} 는 1~20 범위의 정수여야 합니다.")
    settings = settings or load_settings()
    if settings.mode != "v3":
        raise RetrievalConfigError("묶음별 검색은 v3 모드에서만 씁니다 (RAG_RETRIEVAL_MODE=v3).")
    client = client if client is not None else _client_for(settings.qdrant_url)
    _ensure_verified(client, settings)
    vector = [float(x) for x in (embed or _default_embed)(question.strip())]
    if len(vector) != V3_VECTOR_SIZE or not all(math.isfinite(x) for x in vector) or sum(x * x for x in vector) < 1e-12:
        # 임베딩 모델 쪽 문제이므로 사용자 입력 오류(ValueError)로 올리지 않는다.
        raise RuntimeError(f"질문 벡터가 잘못됐습니다 (길이 {len(vector)}. {V3_VECTOR_SIZE}차원이고 유한하며 0벡터가 아니어야 함).")

    fetched: dict[str, int] = {}
    dropped: dict[str, int] = {}
    short: list[str] = []

    def collect(group: str, scope: str, make_picker: Callable[[], Any], flt: dict[str, Any]) -> list[dict]:
        """목표 개수를 채우거나 더 받을 것이 없을 때까지 이어서 받는다.

        근사 검색은 쪽을 넘길 때 순서가 달라져 중복·누락이 생길 수 있다. 그래서 첫 쪽으로 모자라면
        순서가 고정되는 전수 비교(exact)로 처음부터 다시 받는다. 같은 포인트가 다시 와도 한 번만 쓴다.
        """
        picker = _collect_once(group, scope, make_picker(), flt, exact, one_page=not exact)
        if picker is None:   # 근사 검색 첫 쪽으로는 모자람
            picker = _collect_once(group, scope, make_picker(), flt, True, one_page=False)
        if dropped.get(group):
            logger.warning("묶음 %s 에서 지역 규칙과 맞지 않는 자료 %d건을 뺐습니다.", group, dropped[group])
        return picker.out

    def _collect_once(group: str, scope: str, picker: Any, flt: dict[str, Any], use_exact: bool, one_page: bool) -> Any:
        fetched[group], dropped_here, seen_ids = 0, 0, set()
        for page in range(1 if one_page else MAX_PAGES):
            response = client.query_points(
                collection_name=settings.collection, query=vector, query_filter=flt, limit=PAGE, offset=page * PAGE,
                with_payload=True, with_vectors=False, search_params={"exact": True} if use_exact else None,
            )
            hits = list(response.points)
            fetched[group] += len(hits)
            for hit in hits:
                d = _doc(hit, group)
                if d["id"] in seen_ids:
                    continue
                seen_ids.add(d["id"])
                md = d["metadata"]
                # 승인되지 않았거나 다른 버전의 자료가 섞여 나오면 설정이나 적재가 잘못된 것이므로 멈춘다.
                if md.get("data_version") != settings.data_version or md.get("release_status") != V3_RELEASE_STATUS:
                    raise RetrievalConfigError(f"승인되지 않았거나 다른 버전의 자료가 검색됐습니다: {d['chunk_id']}")
                # 지역 규칙과 맞지 않는 자료는 쓰지 않고 건수를 남긴다 (평가에서는 0 이어야 한다).
                if R.classify_scope(md, selection) != scope:
                    dropped_here += 1
                    continue
                picker.add(d)
            if len(picker.out) >= picker.k or len(hits) < PAGE:
                break
        else:
            if one_page:
                return None       # 다 채우지 못했고 더 받을 것이 남았다. 전수 비교로 다시 받는다.
            short.append(group)   # 한도까지 받았는데도 못 채움. "정책 없음"으로 읽지 않는다.
        if dropped_here:
            dropped[group] = dropped_here
        return picker

    def _checked(d: dict) -> bool:
        """승인·버전이 다르면 멈추고, 전국 자료가 아니면 쓰지 않는다."""
        md = d["metadata"]
        if md.get("data_version") != settings.data_version or md.get("release_status") != V3_RELEASE_STATUS:
            raise RetrievalConfigError(f"승인되지 않았거나 다른 버전의 자료가 검색됐습니다: {d['chunk_id']}")
        return R.classify_scope(md, selection) == R.NATIONAL

    def _section_chunks(sid: str) -> list[dict]:
        """그 절 안에서 질문과 가장 비슷한 조각들 (점수순)."""
        response = client.query_points(
            collection_name=settings.collection, query=vector,
            query_filter=_filter(settings, applies_to_keys=R.NATIONAL_KEY, section_id=sid),
            limit=NATIONAL_PARTS + 1, with_payload=True, with_vectors=False, search_params={"exact": True},
        )
        return [d for d in (_doc(h, "national") for h in response.points) if _checked(d) and _section_of(d) == sid]

    def national_group(excluded: frozenset[str]) -> tuple[list[dict], dict[str, Any]]:
        """전국 묶음: 뜻 비교(벡터) 순위와 낱말 순위를 섞어 절 national_k 개를 고르고, 절마다 조각 두 개를 붙인다.

        붙이는 조각: 질문과 가장 비슷한 조각 + 낱말이 가장 잘 맞은 조각(다르면). 남는 자리는 다음으로 비슷한 조각.
        낱말 색인을 만들지 못하면(일시적 오류) 벡터 순위만 쓰고 경고한다. 승인·버전 불일치는 멈춘다.
        """
        response = client.query_points(
            collection_name=settings.collection, query=vector, query_filter=_filter(settings, applies_to_keys=R.NATIONAL_KEY),
            limit=VECTOR_CHUNKS, with_payload=True, with_vectors=False, search_params={"exact": True},
        )
        hits = list(response.points)
        fetched["national"] = len(hits)
        vec_order: list[str] = []
        vec_parts: dict[str, list[dict]] = {}
        seen_ids: set[str] = set()
        dropped_here = skipped = 0
        for hit in hits:
            d = _doc(hit, "national")
            if d["id"] in seen_ids:
                continue
            seen_ids.add(d["id"])
            if not _checked(d):
                dropped_here += 1
                continue
            sid = _section_of(d)
            if sid in excluded:
                skipped += 1
                continue
            if sid not in vec_parts:
                vec_order.append(sid)
                vec_parts[sid] = []
            vec_parts[sid].append(d)
        if dropped_here:
            dropped["national"] = dropped_here
            logger.warning("묶음 national 에서 지역 규칙과 맞지 않는 자료 %d건을 뺐습니다.", dropped_here)

        index, keyword_status, keyword_rank = None, "ready", []
        try:
            index = _keyword_index(client, settings)
            keyword_rank = index.rank(_keyword_query(question, selection), excluded, KEYWORD_TOP)
        except RetrievalConfigError:
            raise
        except Exception as exc:   # 색인을 만들지 못한 일시적 문제: 벡터 순위만으로 계속한다.
            keyword_status = "failed"
            logger.warning("전국 낱말 색인을 쓰지 못해 벡터 순위만 씁니다 (%s: %s).", type(exc).__name__, exc)
        keyword_best = dict(keyword_rank)
        order = _rrf(vec_order, [sid for sid, _ in keyword_rank]) if keyword_rank else vec_order

        out: list[dict] = []
        for sid in order[:national_k]:
            parts = list(vec_parts.get(sid) or [])
            if len(parts) < NATIONAL_PARTS:
                have = {d["id"] for d in parts}
                parts += [d for d in _section_chunks(sid) if d["id"] not in have]
            chosen = parts[:1]
            cid = keyword_best.get(sid)
            if cid and all(d["chunk_id"] != cid for d in chosen):
                kd = next((d for d in parts if d["chunk_id"] == cid), None)
                if kd is None and index is not None and index.point(cid) is not None:
                    kd = _doc(index.point(cid), "national")
                    kd = kd if _checked(kd) else None
                if kd is not None:
                    chosen.append(kd)
            for d in parts[1:]:
                if len(chosen) >= NATIONAL_PARTS:
                    break
                if all(d["id"] != c["id"] for c in chosen):
                    chosen.append(d)
            if not chosen:
                continue
            merged = _merge_parts(chosen)
            merged["matched_by"] = [m for m, ok in (("vector", sid in vec_parts), ("keyword", sid in keyword_best)) if ok]
            out.append(merged)
        if len(out) < national_k and len(hits) >= VECTOR_CHUNKS and not keyword_rank:
            short.append("national")
        rank_info = {"method": "vector+keyword" if keyword_status == "ready" else "vector", "keyword_index": keyword_status,
                     "keyword_only": sum(1 for d in out if d["matched_by"] == ["keyword"]), "skipped": skipped}
        return out, rank_info

    result: dict[str, Any] = {g: [] for g in GROUPS}
    excluded, exclusion_status = national_exclusions(settings)
    if exclusion_status != "applied":
        logger.warning("전국 검색 제외 목록을 적용하지 않았습니다 (%s).", exclusion_status)
    result["national"], national_rank = national_group(excluded)
    if selection.kind == "region":
        result["local"] = collect("local", R.LOCAL, lambda: _PolicyPicker(local_k),
                                  _filter(settings, record_type="policy", applies_to_keys=selection.key))
    elif selection.kind == "sido_only":
        # keyword 색인은 "시도|" 로 시작하는 키를 찾지 못한다. 등록 시도가 같고 적용 지역이 정해진 정책으로 찾는다.
        result["local"] = collect("local", R.LOCAL, lambda: _PolicyPicker(local_k),
                                  _filter(settings, must_not_unknown=True, record_type="policy", sido_name=selection.sido))
    elif selection.kind == "nationwide":
        result["reference"] = collect("reference", R.REFERENCE, lambda: _PolicyPicker(local_k),
                                      _filter(settings, must_not_unknown=True, record_type="policy"))
    if selection.kind in ("region", "sido_only"):
        result["unverified"] = collect("unverified", R.UNVERIFIED, lambda: _PolicyPicker(unverified_k),
                                       _filter(settings, record_type="policy", scope_status="unknown", sido_name=selection.sido))

    result["info"] = {
        "mode": settings.mode, "collection": settings.collection, "data_version": settings.data_version,
        "qdrant_url": settings.qdrant_url, "exact": exact,
        "selection": {"kind": selection.kind, "sido": selection.sido, "sigungu": selection.sigungu},
        "k": {"local": local_k, "national": national_k, "unverified": unverified_k},
        "fetched": fetched, "returned": {g: len(result[g]) for g in GROUPS}, "dropped": dropped, "short": short,
        # 전국 검색 제외 목록: 적용 상태와 뺀 조각 수 / 전국 순위 방식(낱말 색인을 못 쓰면 vector)
        "national_exclusions": {"status": exclusion_status, "skipped": national_rank["skipped"]},
        "national_rank": {k: v for k, v in national_rank.items() if k != "skipped"},
    }
    return result
