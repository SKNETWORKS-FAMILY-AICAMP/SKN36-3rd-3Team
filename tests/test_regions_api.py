"""B6: 화면 지역 목록 API 와 위치 찾기 이름 맞추기. DB·카카오 없이 돈다."""
import unittest
from unittest.mock import patch

from backend.src.api import location, regions
from src.retrieval.region_rules import SIDO_NAMES


class RegionCatalogTests(unittest.TestCase):
    def test_catalog_has_all_16_sido_in_order_with_sorted_sigungu(self):
        keys = ["강원특별자치도|횡성군", "강원특별자치도|강릉시", "전남광주통합특별시|북구", "없는도|어딘가", "national", "서울특별시|*"]
        catalog = regions.build_region_catalog(keys, SIDO_NAMES)
        self.assertEqual([r.sido_name for r in catalog], list(SIDO_NAMES))
        by = {r.sido_name: r for r in catalog}
        self.assertEqual(by["강원특별자치도"].sigungu, ["강릉시", "횡성군"])
        self.assertEqual(by["세종특별자치시"].sigungu, [])          # 시군구 없는 시도는 '전체'만
        self.assertEqual(by["서울특별시"].sigungu, [])              # '*' 같은 표시는 시군구가 아님
        self.assertEqual(by["전남광주통합특별시"].note, "옛 전라남도·광주광역시")
        self.assertNotIn("없는도", by)

    def test_legacy_mode_returns_no_list(self):
        with patch.dict("os.environ", {"RAG_RETRIEVAL_MODE": "legacy_v1"}):
            out = regions.list_regions()
        self.assertEqual((out.mode, out.regions), ("legacy_v1", None))

    def test_v3_mode_reads_region_keys(self):
        env = {"RAG_RETRIEVAL_MODE": "v3", "RAG_DATA_VERSION": "v-test", "QDRANT_COLLECTION": "c"}
        with patch.dict("os.environ", env), \
                patch("src.retrieval.grouped_search.known_region_keys", return_value=["제주특별자치도|제주시"]):
            out = regions.list_regions()
        self.assertEqual(out.mode, "v3")
        self.assertEqual(len(out.regions), 16)
        self.assertEqual({r.sido_name: r.sigungu for r in out.regions}["제주특별자치도"], ["제주시"])

    def test_v3_failure_is_503_not_a_wrong_list(self):
        from fastapi import HTTPException
        env = {"RAG_RETRIEVAL_MODE": "v3", "RAG_DATA_VERSION": "v-test", "QDRANT_COLLECTION": "c"}
        with patch.dict("os.environ", env), \
                patch("src.retrieval.grouped_search.known_region_keys", side_effect=ConnectionError("down")):
            with self.assertRaises(HTTPException) as ctx:
                regions.list_regions()
        self.assertEqual(ctx.exception.status_code, 503)


class LocatedNameTests(unittest.TestCase):
    def test_v3_uses_data_names(self):
        n = location.normalize_located
        self.assertEqual(n("전라남도", "순천시", "v3"), ("전남광주통합특별시", "순천시"))
        self.assertEqual(n("광주광역시", "북구", "v3"), ("전남광주통합특별시", "북구"))
        self.assertEqual(n("강원특별자치도", "횡성군", "v3"), ("강원특별자치도", "횡성군"))
        self.assertEqual(n("경상남도", "창원시 의창구", "v3"), ("경상남도", "창원시"))   # 시 아래 구는 시까지만
        self.assertEqual(n("경기도", "성남시 분당구", "v3"), ("경기도", "성남시"))

    def test_bad_mode_setting_is_a_server_error_not_legacy(self):
        with patch.dict("os.environ", {"RAG_RETRIEVAL_MODE": "v4오타", "KAKAO_REST_API_KEY": "k"}):
            response = location.reverse_geocode(location.Coordinates(latitude=37.5, longitude=127.0))
        self.assertEqual(response.status_code, 503)
        self.assertIn(b"server_config_error", response.body)

    def test_legacy_keeps_old_names(self):
        n = location.normalize_located
        self.assertEqual(n("전라남도", "순천시", "legacy_v1"), ("전라남도", "순천시"))
        self.assertEqual(n("경기도", "수원시 영통구", "legacy_v1"), ("경기도", "수원시"))
        self.assertEqual(n("부산광역시", "해운대구", "legacy_v1"), ("부산광역시", "해운대구"))   # 화면이 범위 밖으로 안내


if __name__ == "__main__":
    unittest.main()
