/**
 * '우리 집 정보' 임시 보관 (2026-11-29). 로그인·Django 연결 전이라 **이 브라우저에만** 저장합니다.
 * Django 가 연결되면 서버 저장으로 바꿉니다 (docs/장고_담당자_전달_메모.md 생활 정보 제안).
 * 저장소를 못 쓰는 환경(사생활 보호 창 등)에서도 화면이 멈추지 않게 모두 try/catch 로 감쌉니다.
 */
import type { UserProfile } from '../types/view'

const KEY = 'silvertalk-household-profile-v1'
/** 지우기에 실패했을 때(저장소 오류) 이 화면을 쓰는 동안은 옛 정보를 다시 보내지 않게 막는 표시 */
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

export function loadProfile(): UserProfile | null {
  if (suppressed) return null
  try {
    const raw = window.localStorage.getItem(KEY)
    return raw ? cleanProfile(JSON.parse(raw)) : null
  } catch {
    return null
  }
}

/** 저장(또는 비우면 지우기). 성공하면 true. 실패하면 false 를 돌려주고, 지우려던 경우에는 옛 정보를 다시 보내지 않게 막는다 */
export function saveProfile(p: UserProfile | null): boolean {
  const clean = cleanProfile(p)
  if (!clean) return clearProfile()
  try {
    window.localStorage.setItem(KEY, JSON.stringify(clean))
    suppressed = false
    return true
  } catch {
    suppressed = true   // 고친 정보를 저장하지 못했으면 옛 정보도 보내지 않음 (화면 표시와 실제 전송을 맞춤)
    return false
  }
}

export function clearProfile(): boolean {
  try {
    window.localStorage.removeItem(KEY)
    const ok = window.localStorage.getItem(KEY) === null
    suppressed = !ok   // 지워지지 않았으면 이 화면을 쓰는 동안은 보내지 않음
    return ok
  } catch {
    suppressed = true   // 지우지 못했으면 이 화면을 쓰는 동안은 보내지 않음
    return false
  }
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
