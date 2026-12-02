import type { UserProfile } from '../types/view'
import { getProfile, saveProfile as putProfile, deleteProfile } from '../api/profile'

const KEY = 'silvertalk-household-profile-v1'
/** 저장/삭제 실패 후 현재 페이지 실행 중 오래된 정보를 채팅에 보내지 않음 */
let suppressed = false
const HOUSEHOLDS = ['alone', 'elderly_couple', 'with_family', 'with_grandchild'] as const
const INCOMES = ['basic_livelihood', 'near_poverty', 'basic_pension', 'none', 'unknown'] as const

/** 모양이 이상한 값은 버리고 쓸 수 있는 칸만 남깁니다 */
export function cleanProfile(raw: unknown): UserProfile | null {
  if (!raw || typeof raw !== 'object') return null
  const r = raw as Record<string, unknown>
  const year = new Date().getFullYear()
  const p: UserProfile = {
    household: HOUSEHOLDS.includes(r.household as (typeof HOUSEHOLDS)[number]) ? (r.household as UserProfile['household']) : null,
    householdSize: Number.isInteger(r.householdSize) && (r.householdSize as number) >= 1 && (r.householdSize as number) <= 10 ? (r.householdSize as number) : null,
    birthYear: Number.isInteger(r.birthYear) && (r.birthYear as number) >= 1900 && (r.birthYear as number) <= year ? (r.birthYear as number) : null,
    incomeStatuses: Array.isArray(r.incomeStatuses)
      ? [...new Set(r.incomeStatuses.filter((s): s is UserProfile['incomeStatuses'][number] => INCOMES.includes(s as (typeof INCOMES)[number])))]
      : [],
  }
  // 서로 맞지 않는 값은 버린다 (서버도 같은 규칙으로 거절함)
  if (p.household === 'alone' && p.householdSize !== null && p.householdSize !== 1) p.householdSize = null
  if (p.household === 'elderly_couple' && p.householdSize !== null && p.householdSize !== 2) p.householdSize = null
  if ((p.household === 'with_family' || p.household === 'with_grandchild') && p.householdSize === 1) p.householdSize = null
  if (p.incomeStatuses.length > 1 && p.incomeStatuses.some((s) => s === 'none' || s === 'unknown')) {
    p.incomeStatuses = p.incomeStatuses.filter((s) => s !== 'none' && s !== 'unknown')
  }
  return isEmptyProfile(p) ? null : p
}

export function isEmptyProfile(p: UserProfile | null): boolean {
  return !p || (!p.household && !p.householdSize && !p.birthYear && p.incomeStatuses.length === 0)
}

/** 서버를 유일한 원본으로 사용합니다. 기존 localStorage는 읽거나 자동 업로드하지 않습니다. */
export async function loadProfile(options: { signal?: AbortSignal } = {}): Promise<UserProfile | null> {
  return getProfile(options)
}

export async function loadProfileForChat(options: { signal?: AbortSignal } = {}): Promise<UserProfile | null> {
  if (suppressed) return null
  const profile = await loadProfile(options)
  return suppressed ? null : profile
}

function removeLegacyProfile() {
  try { window.localStorage.removeItem(KEY) } catch { /* 서버 저장 결과와는 별개 */ }
}

export async function saveProfile(p: UserProfile | null): Promise<UserProfile | null> {
  suppressed = true
  const clean = cleanProfile(p)
  if (!clean) return clearProfile()
  const saved = await putProfile(clean)
  removeLegacyProfile()
  suppressed = false
  return saved
}

export async function clearProfile(): Promise<null> {
  suppressed = true
  await deleteProfile()
  removeLegacyProfile()
  suppressed = false
  return null
}

export const HOUSEHOLD_LABEL: Record<NonNullable<UserProfile['household']>, string> = {
  alone: '혼자 살아요',
  elderly_couple: '노인 부부만 살아요',
  with_family: '가족과 함께 살아요',
  with_grandchild: '손주와 함께 살아요',
}
export const INCOME_LABEL: Record<UserProfile['incomeStatuses'][number], string> = {
  basic_livelihood: '기초생활수급자',
  near_poverty: '차상위계층',
  basic_pension: '기초연금 받음',
  none: '해당 없음',
  unknown: '잘 모름',
}

/** 홈 카드에 보여 줄 한 줄 요약 */
export function profileSummary(p: UserProfile | null): string {
  if (!p) return '아직 입력하지 않았어요'
  const parts = [
    p.household ? HOUSEHOLD_LABEL[p.household] : null,
    p.householdSize ? `${p.householdSize}명` : null,
    p.birthYear ? `${p.birthYear}년생` : null,
    p.incomeStatuses.length ? p.incomeStatuses.map((s) => INCOME_LABEL[s]).join('·') : null,
  ].filter(Boolean)
  return parts.join(' · ')
}
