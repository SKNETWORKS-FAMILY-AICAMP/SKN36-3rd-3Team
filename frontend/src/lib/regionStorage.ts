/**
 * 마지막으로 고른 지역을 기억합니다 (localStorage).
 * 어르신이 매번 지역을 고르지 않아도 되게 하려는 편의 기능이라, 실패해도 무시합니다.
 * 알려진 시도 이름이 아니면 없는 것으로 봅니다. 고른 지역을 실제로 받을 수 있는지는 서버가 다시 확인합니다
 * (4차로 바뀌어 예전 '전라남도'가 저장돼 있어도 서버가 전남광주통합특별시로 읽습니다).
 */
import { isKnownSido } from '../api/fixtures'
import type { RegionSelection } from '../types/view'

const KEY = 'welfare-ui.region'

export function loadRegion(): RegionSelection | null {
  try {
    const raw = window.localStorage.getItem(KEY)
    if (!raw) return null
    const parsed: unknown = JSON.parse(raw)
    if (typeof parsed !== 'object' || parsed === null || !('kind' in parsed)) return null
    const value = parsed as Record<string, unknown>
    if (value.kind === 'nationwide') return { kind: 'nationwide' }
    if (value.kind === 'region' && typeof value.sidoName === 'string' && isKnownSido(value.sidoName)) {
      return { kind: 'region', sidoName: value.sidoName, sigunguName: typeof value.sigunguName === 'string' ? value.sigunguName : null }
    }
    return null
  } catch {
    return null
  }
}

export function saveRegion(region: RegionSelection): void {
  try {
    window.localStorage.setItem(KEY, JSON.stringify(region))
  } catch {
    // 무시
  }
}
