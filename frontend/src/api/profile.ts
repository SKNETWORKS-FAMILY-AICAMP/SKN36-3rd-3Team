/** Django session-scoped household profile API. No localStorage or profile ID input. */
import { ApiError } from '../types/view'
import type { UserProfile } from '../types/view'

const ENDPOINT = '/api/profile/'
const HOUSEHOLDS = ['alone', 'elderly_couple', 'with_family', 'with_grandchild']
const INCOMES = ['basic_livelihood', 'near_poverty', 'basic_pension', 'none', 'unknown']

type ProfilePayload = {
  household: UserProfile['household']
  household_size: UserProfile['householdSize']
  birth_year: UserProfile['birthYear']
  income_statuses: UserProfile['incomeStatuses']
}
type RequestOptions = { signal?: AbortSignal }
type Method = 'GET' | 'PUT' | 'PATCH' | 'DELETE'

function readCsrfCookie(): string | null {
  const cookie = document.cookie.split(';').map((part) => part.trim())
    .find((part) => part.startsWith('csrftoken='))
  if (!cookie) return null
  try {
    return decodeURIComponent(cookie.slice('csrftoken='.length)) || null
  } catch {
    return null
  }
}

function malformed(): ApiError {
  return new ApiError('invalid_profile_response', '우리 집 정보의 응답 형식이 올바르지 않아요.', false)
}

function asObject(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown> : null
}

/** Convert Django snake_case fields to the existing React view model. */
function decodeProfile(value: unknown): UserProfile | null {
  const envelope = asObject(value)
  if (!envelope || !('profile' in envelope)) throw malformed()
  if (envelope.profile === null) return null
  const p = asObject(envelope.profile)
  if (!p) throw malformed()
  const household = p.household
  const size = p.household_size
  const year = p.birth_year
  const incomes = p.income_statuses
  if (household !== null && (typeof household !== 'string' || !HOUSEHOLDS.includes(household))) throw malformed()
  if (size !== null && (typeof size !== 'number' || !Number.isInteger(size) || size < 1 || size > 10)) throw malformed()
  if (year !== null && (typeof year !== 'number' || !Number.isInteger(year) || year < 1900 || year > 2100)) throw malformed()
  if (!Array.isArray(incomes) || incomes.some((v) => typeof v !== 'string' || !INCOMES.includes(v))) throw malformed()
  if (new Set(incomes).size !== incomes.length || (incomes.length > 1 && (incomes.includes('none') || incomes.includes('unknown')))) throw malformed()
  if ((household === 'alone' && size !== null && size !== 1) ||
      (household === 'elderly_couple' && size !== null && size !== 2) ||
      ((household === 'with_family' || household === 'with_grandchild') && size === 1)) throw malformed()
  return {
    household: household as UserProfile['household'],
    householdSize: size as UserProfile['householdSize'],
    birthYear: year as UserProfile['birthYear'],
    incomeStatuses: incomes as UserProfile['incomeStatuses'],
  }
}

function encodeProfile(profile: UserProfile): ProfilePayload {
  return {
    household: profile.household,
    household_size: profile.householdSize,
    birth_year: profile.birthYear,
    income_statuses: profile.incomeStatuses,
  }
}

async function requestProfile(method: Method, body?: Partial<ProfilePayload>, options: RequestOptions = {}): Promise<unknown> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (method !== 'GET') {
    // The GET endpoint uses ensure_csrf_cookie, including for anonymous users.
    if (!readCsrfCookie()) await requestProfile('GET', undefined, options)
    const token = readCsrfCookie()
    if (!token) throw new ApiError('csrf_missing', '보안 쿠키를 받지 못했어요. 쿠키 설정을 확인해 주세요.', false)
    headers['X-CSRFToken'] = token
  }
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  let response: Response
  try {
    response = await fetch(ENDPOINT, {
      method,
      headers,
      credentials: 'same-origin',
      cache: 'no-store',
      signal: options.signal,
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    })
  } catch (error) {
    if (options.signal?.aborted) throw error
    throw new ApiError('backend_unavailable', '우리 집 정보 서버에 연결하지 못했어요. 다시 확인해 주세요.', true)
  }
  if (!response.ok) {
    // Do not log or display raw responses containing private information.
    if (response.status === 400) throw new ApiError('invalid_profile', '입력한 우리 집 정보를 다시 확인해 주세요.', false)
    if (response.status === 403) throw new ApiError('csrf_failed', '보안 확인에 실패했어요. 화면을 새로고침해 주세요.', false)
    if (response.status === 404) throw new ApiError('profile_not_found', '저장된 우리 집 정보가 없어요.', false)
    throw new ApiError('profile_request_failed', '우리 집 정보를 처리하지 못했어요. 다시 확인해 주세요.', response.status >= 500 || response.status === 429)
  }
  if (method === 'DELETE') {
    if (response.status !== 204) throw malformed()
    return null
  }
  try {
    return await response.json()
  } catch (error) {
    if (options.signal?.aborted) throw error
    throw malformed()
  }
}

/** GET: current browser's profile, or null when none exists. */
export async function getProfile(options: RequestOptions = {}): Promise<UserProfile | null> {
  return decodeProfile(await requestProfile('GET', undefined, options))
}

/** PUT: create or replace the full profile. Empty fields may delete it. */
export async function saveProfile(profile: UserProfile, options: RequestOptions = {}): Promise<UserProfile | null> {
  return decodeProfile(await requestProfile('PUT', encodeProfile(profile), options))
}

/** PATCH: update only the fields explicitly supplied by the caller. */
export async function updateProfile(changes: Partial<UserProfile>, options: RequestOptions = {}): Promise<UserProfile | null> {
  const payload: Partial<ProfilePayload> = {}
  if (changes.household !== undefined) payload.household = changes.household
  if (changes.householdSize !== undefined) payload.household_size = changes.householdSize
  if (changes.birthYear !== undefined) payload.birth_year = changes.birthYear
  if (changes.incomeStatuses !== undefined) payload.income_statuses = changes.incomeStatuses
  return decodeProfile(await requestProfile('PATCH', payload, options))
}

/** DELETE: remove only the current browser's profile. */
export async function deleteProfile(options: RequestOptions = {}): Promise<void> {
  await requestProfile('DELETE', undefined, options)
}
