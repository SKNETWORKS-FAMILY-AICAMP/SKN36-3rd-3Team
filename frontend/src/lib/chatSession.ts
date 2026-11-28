/**
 * 대화 식별자(session_id) 보관.
 *
 * - sessionStorage 에만 둡니다: 탭(창)을 닫으면 사라지고 다른 탭과 공유되지 않습니다.
 *   localStorage·URL 에는 넣지 않습니다 (주소 복사·방문 기록에 남지 않게).
 * - 식별자는 "서버가 앞 대화를 찾는 열쇠"일 뿐 본인 확인(인증)이 아닙니다.
 *   같은 출처의 스크립트는 읽을 수 있으므로 보안 수단으로 기대하지 않습니다.
 * - 대화 내용(메시지)은 저장하지 않습니다. 새로고침하면 화면의 대화는 사라집니다.
 *   (기록 조회 API가 생기면 복원 — docs/claude-backend-questions-request.md b)
 * - 읽기·쓰기는 전부 try/catch: 사생활 보호 모드 등에서 저장소가 막혀 있어도 화면은 동작해야 합니다.
 */
import type { ConversationRegionRecord } from '../types/view'

const KEY = 'welfare.chat.sessionId'
/** 대화별 확정 지역 기록 (서버가 준 그대로). 대화 식별자와 같은 곳에 두어 함께 사라지게 합니다 */
const REGION_KEY = 'welfare.chat.conversationRegion'

export function loadSessionId(): string | null {
  try {
    const value = window.sessionStorage.getItem(KEY)
    return value && value.length <= 64 ? value : null
  } catch {
    return null
  }
}

export function saveSessionId(sessionId: string): void {
  try {
    window.sessionStorage.setItem(KEY, sessionId)
  } catch {
    /* 저장이 막혀 있으면 이번 화면에서만 기억 */
  }
}

export function clearSessionId(): void {
  try {
    window.sessionStorage.removeItem(KEY)
    window.sessionStorage.removeItem(REGION_KEY)
  } catch {
    /* 무시 */
  }
}

/** 그 대화의 기록만 돌려줍니다. 다른 대화의 기록이거나 모양이 이상하면 null (서버가 상황에 따라 지역을 다시 물음) */
export function loadConversationRegion(sessionId: string | null): ConversationRegionRecord | null {
  if (!sessionId) return null
  try {
    const raw = window.sessionStorage.getItem(REGION_KEY)
    if (!raw || raw.length > 600) return null
    const value: unknown = JSON.parse(raw)
    if (!value || typeof value !== 'object' || Array.isArray(value)) return null
    const record = value as ConversationRegionRecord
    return record.session_id === sessionId ? record : null
  } catch {
    return null
  }
}

export function saveConversationRegion(record: ConversationRegionRecord): void {
  try {
    window.sessionStorage.setItem(REGION_KEY, JSON.stringify(record))
  } catch {
    /* 저장이 막혀 있으면 이번 화면에서만 기억 */
  }
}
