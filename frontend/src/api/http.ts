/** FastAPI HTTP adapter. No mock answers or invented policy details. */
import type { AnswerStatus, AskResult, Badge, Contact, ChatReply, ChatSource, ConversationRegionRecord, ConversationRegionUpdate, FollowUp, GuidelineItem, PolicyDetail, RegionsData, RegionSelection, SafetyStatus, ScopeNotice, Tone, UserProfile } from '../types/view'
import { ApiError, QUESTION_MAX_LENGTH } from '../types/view'
import { REGIONS } from './fixtures'

export type RequestOptions = { signal?: AbortSignal }

type JsonObj = Record<string, unknown>
function obj(value: unknown): JsonObj | null {
  return value !== null && typeof value === 'object' && !Array.isArray(value) ? value as JsonObj : null
}
function str(value: unknown): string | null { return typeof value === 'string' ? value : null }
function num(value: unknown): number | null { return typeof value === 'number' && Number.isFinite(value) ? value : null }
function safeUrl(value: unknown): string | null {
  if (typeof value !== 'string') return null
  try {
    const u = new URL(value)
    return ['http:', 'https:'].includes(u.protocol) ? u.href : null
  } catch { return null }
}
function detailText(detail: unknown): string {
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    const parts = detail.map((entry) => obj(entry)?.msg).filter((v): v is string => typeof v === 'string')
    return parts.join('; ') || '요청 내용을 확인해 주세요.'
  }
  return '요청 처리 중 문제가 발생했어요.'
}

async function requestJson(path: string, init: RequestInit = {}): Promise<unknown> {
  let response: Response
  try {
    response = await fetch(path, {
      ...init,
      headers: { 'Content-Type': 'application/json', ...init.headers },
    })
  } catch (error) {
    if (init.signal?.aborted) throw new DOMException('요청이 취소되었습니다.', 'AbortError')
    throw new ApiError('backend_unavailable', '서버에 연결하지 못했어요. FastAPI 실행 상태를 확인해 주세요.', true)
  }
  const raw: unknown = await response.json().catch(() => null)
  if (!response.ok) {
    const detail = obj(raw)?.detail
    const message = detailText(detail)
    if (response.status === 404) throw new ApiError('policy_not_found', '요청한 정보를 찾지 못했어요.', false)
    if (response.status === 422 || response.status === 400) throw new ApiError('invalid_request', message, false)
    if (response.status === 501) throw new ApiError('not_implemented', '해당 기능은 아직 서버에서 준비 중이에요.', false)
    throw new ApiError('backend_unavailable', response.status >= 500 ? 'AI 서비스 처리에 실패했어요. 잠시 후 다시 시도해 주세요.' : message, response.status >= 500 || response.status === 429)
  }
  return raw
}

function toSource(value: unknown): ChatSource | null {
  const s = obj(value)
  if (!s) return null
  const rawType = str(s.source_type)
  if (rawType !== 'policy' && rawType !== 'guideline') return null
  return {
    sourceType: rawType,
    title: str(s.title) || '제목 미확인 자료',
    parentId: str(s.parent_id),
    sourceUrl: safeUrl(s.source_url),
    pageStart: num(s.page_start),
    pageEnd: num(s.page_end),
  }
}

/** LLM clarify 결과의 제목과 버튼을 추출한다. no_evidence 일반 실패엔 선택지를 만들지 않는다. */
function toFollowUp(result: JsonObj, answerStatus: string | null): FollowUp | null {
  if (answerStatus !== 'no_evidence') return null
  const answer = str(result.answer) || ''
  const numbered = /^\s*(?:\d+)[.)]\s*(.+?)\s*$/gm
  const fromText = [...answer.matchAll(numbered)].map((match, index) => ({
    id: String(index + 1), label: match[1].trim(),
  }))
  const fromServer = Array.isArray(result.choices) ? result.choices.flatMap((item, index) => {
    const choice = obj(item)
    const label = str(choice?.label)?.trim()
    return label ? [{ id: str(choice?.id) || String(index + 1), label }] : []
  }) : []
  const choices = (fromServer.length >= 2 ? fromServer : fromText)
    .filter((choice) => choice.label.length > 0 && choice.label.length <= 200)
    .slice(0, 4)
  if (choices.length < 2) return null
  const firstNumberedLine = answer.search(/^\s*\d+[.)]\s+/m)
  if (firstNumberedLine < 0) return null
  const question = answer.slice(0, firstNumberedLine).trim()
    .replace(/^[-*#\s]+/, '')
  if (!question || question.length > 300) return null
  return { question, choices }
}

/** 서버가 준 대화별 지역 처리를 읽습니다. 모양이 이상하면 무시합니다(보관한 기록을 건드리지 않음) */
function toConversationRegion(result: JsonObj, sessionId: string | null): ConversationRegionUpdate | null {
  const action = str(result.conversation_region_action)
  if (action !== 'keep' && action !== 'set' && action !== 'clear') return null
  if (action === 'keep') return { action, record: null }
  const record = obj(result.conversation_region)
  if (!record || !sessionId || record.session_id !== sessionId || JSON.stringify(record).length > 600) return null
  return { action, record: record as ConversationRegionRecord }
}

export async function chat(
  input: {
    question: string
    sessionId: string | null
    region?: RegionSelection | null
    /** 같은 대화에서 앞서 받은 대화별 지역 기록 (그대로 돌려보냄) */
    conversationRegion?: ConversationRegionRecord | null
    /** 우리 집 정보 (선택). 서버는 검색에 쓰지 않고, 다른 사람 이야기면 쓰지 않음 */
    profile?: UserProfile | null
  },
  options: RequestOptions = {},
): Promise<ChatReply> {
  const question = input.question.trim()
  if (!question || question.length > QUESTION_MAX_LENGTH) {
    throw new ApiError('invalid_request', `질문은 1~${QUESTION_MAX_LENGTH}자로 입력해 주세요.`, false)
  }
  const result = obj(await requestJson('/api/chat', {
    method: 'POST',
    body: JSON.stringify({
      question,
      session_id: input.sessionId,
      // 안 고름(null)은 보내지 않아 서버가 '고르지 않음'(none)으로 본다. 전국을 직접 고른 경우만 nationwide
      region: input.region?.kind === 'region'
        ? { kind: 'region', sido_name: input.region.sidoName, sigungu_name: input.region.sigunguName }
        : input.region?.kind === 'nationwide' ? { kind: 'nationwide' } : null,
      conversation_region: input.sessionId ? input.conversationRegion ?? null : null,
      profile: input.profile
        ? {
            household: input.profile.household,
            household_size: input.profile.householdSize,
            birth_year: input.profile.birthYear,
            income_statuses: input.profile.incomeStatuses,
          }
        : null,
    }),
    signal: options.signal,
  }))
  if (!result || typeof result.answer !== 'string') {
    throw new ApiError('invalid_response', '서버의 답변 형식이 올바르지 않아요.', true)
  }
  const validStatuses = ['success', 'no_evidence', 'safety_response', 'error']
  const validSafety = ['normal', 'distress', 'urgent']
  const answerStatus = str(result.answer_status)
  const safetyStatus = str(result.safety_status)
  return {
    isExample: false,
    answer: result.answer,
    sessionId: str(result.session_id),
    answerStatus: validStatuses.includes(answerStatus || '') ? answerStatus as AnswerStatus : 'error',
    safetyStatus: validSafety.includes(safetyStatus || '') ? safetyStatus as SafetyStatus : 'normal',
    sources: Array.isArray(result.sources) ? result.sources.map(toSource).filter((s): s is ChatSource => s !== null) : [],
    followUp: toFollowUp(result, answerStatus),
    conversationRegion: toConversationRegion(result, str(result.session_id)),
    regionHint: result.region_hint === true,
    profileUsed: result.profile_used === true,
  }
}

/** Temporary search bridge: uses live chat for an answer, but NOT verified region filtering or policy cards. */
export async function ask(
  input: { question: string; region: RegionSelection },
  options: RequestOptions = {},
): Promise<AskResult> {
  const region = input.region
  const regionLabel = region.kind === 'region'
    ? `${region.sidoName}${region.sigunguName ? ' ' + region.sigunguName : ''}`
    : null
  // Adding region context to the question is NOT a server-side filter.
  const q = regionLabel ? `${regionLabel}에서 받을 수 있는 복지 지원에 대해: ${input.question}` : input.question
  if (q.length > QUESTION_MAX_LENGTH) throw new ApiError('invalid_request', `지역을 포함한 질문은 ${QUESTION_MAX_LENGTH}자 이하여야 해요.`, false)
  const result = await chat({ question: q, sessionId: null }, options)
  const scopeNotice: ScopeNotice | null = regionLabel ? {
    reason: 'preparing_region',
    message: '현재 지역별 검색 필터는 서버에 연결되지 않았어요. 아래 답변은 선택 지역에 맞게 검증된 결과가 아닙니다. 거주지 주민센터에서 확인해 주세요.',
  } : null
  const seen = new Set<string>()
  const guidelines: GuidelineItem[] = []
  for (const s of result.sources) {
    if (s.sourceType !== 'guideline' || s.pageStart === null) continue
    const key = `${s.parentId || s.title}:${s.pageStart}:${s.pageEnd}`
    if (seen.has(key)) continue
    seen.add(key)
    guidelines.push({
      kind: 'guideline', documentId: s.parentId || s.title,
      documentTitle: s.title, sectionTitle: null,
      pageStart: s.pageStart ?? 0, pageEnd: s.pageEnd ?? s.pageStart ?? 0,
      pageExact: s.pageStart !== null && s.pageEnd !== null && s.pageStart === s.pageEnd,
      approval: 'pending', snippet: '챗봇 답변에서 인용한 안내서 자료입니다.',
      badges: [{ label: '검색 근거', tone: 'info' }], sourceUrl: s.sourceUrl,
    })
  }
  const noEvidence = result.answerStatus === 'no_evidence' || result.answerStatus === 'error'
  return {
    isExample: false, question: input.question, region, scopeNotice,
    answer: result.answer, items: guidelines, referenceCandidates: [],
    fallback: noEvidence ? { reason: 'no_results', message: '검증된 정책 검색 결과가 부족합니다. 필요한 조건을 더 구체적으로 알려주세요.' } : null,
  }
}

let regionsCache: RegionsData | null = null

/**
 * 지역 선택 목록. 서버(GET /api/regions)가 4차(v3)면 데이터에 실제로 있는 시도·시군구를,
 * 3차면 regions=null 을 주므로 지금까지의 고정 목록(서울·경기·전남)을 쓴다. 성공한 결과만 기억한다.
 */
export async function getRegions(options: RequestOptions = {}): Promise<RegionsData> {
  if (options.signal?.aborted) throw new DOMException('요청이 취소되었습니다.', 'AbortError')
  if (regionsCache) return regionsCache
  const raw = obj(await requestJson('/api/regions', { method: 'GET', signal: options.signal }))
  const bad = () => new ApiError('invalid_response', '지역 목록 형식이 올바르지 않아요.', true)
  if (!raw) throw bad()
  let data: RegionsData
  if (raw.mode === 'legacy_v1' && raw.regions === null) {
    // 3차 서버: 지금까지의 고정 목록
    data = { serviceScope: REGIONS.serviceScope, regions: REGIONS.regions.map((r) => ({ ...r, status: 'preparing' })) }
  } else if (raw.mode === 'v3' && Array.isArray(raw.regions) && raw.regions.length > 0) {
    // 4차 서버: 형식이 하나라도 어긋나면 목록 전체를 믿지 않는다 (조용히 버리거나 빈 칸으로 바꾸지 않음)
    const seen = new Set<string>()
    const regions = raw.regions.map((item) => {
      const r = obj(item)
      const sidoName = r ? str(r.sido_name) : null
      if (!r || !sidoName || seen.has(sidoName) || !Array.isArray(r.sigungu)) throw bad()
      if (!r.sigungu.every((s) => typeof s === 'string' && s.length > 0) || new Set(r.sigungu).size !== r.sigungu.length) throw bad()
      if (r.note !== undefined && r.note !== null && typeof r.note !== 'string') throw bad()
      seen.add(sidoName)
      return { sidoName, status: 'active' as const, sigungu: r.sigungu as string[], note: str(r.note) }
    })
    data = { serviceScope: regions.map((r) => r.sidoName), regions }
  } else {
    throw bad()
  }
  regionsCache = data
  return data
}

function strList(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === 'string' && v.length > 0) : []
}
const TONES = new Set<Tone>(['warn', 'info', 'ok'])
function toBadges(value: unknown): Badge[] {
  if (!Array.isArray(value)) return []
  return value.flatMap((v) => {
    const b = obj(v)
    const label = str(b?.label)
    const tone = str(b?.tone) as Tone | null
    return label && tone && TONES.has(tone) ? [{ label, tone }] : []
  })
}
function toContacts(value: unknown): Contact[] {
  if (!Array.isArray(value)) return []
  return value.flatMap((v) => {
    const c = obj(v)
    const label = str(c?.label)
    const tel = str(c?.tel)
    // 걸 수 있는 번호(숫자·하이픈, 숫자 3개 이상)만 전화 버튼으로 만든다 ('---' 같은 값은 버림)
    return label && tel && /^[0-9-]{3,20}$/.test(tel) && (tel.match(/\d/g)?.length ?? 0) >= 3 ? [{ label, tel }] : []
  })
}
function toGuidelines(value: unknown): GuidelineItem[] {
  if (!Array.isArray(value)) return []
  return value.flatMap((v) => {
    const g = obj(v)
    const documentId = str(g?.documentId)
    const documentTitle = str(g?.documentTitle)
    const pageStart = num(g?.pageStart)
    const pageEnd = num(g?.pageEnd)
    const approval = str(g?.approval)
    if (!g || !documentId || !documentTitle || pageStart === null || pageEnd === null || (approval !== 'approved' && approval !== 'pending')) return []
    return [{
      kind: 'guideline' as const, documentId, documentTitle, sectionTitle: str(g.sectionTitle), pageStart, pageEnd,
      pageExact: g.pageExact === true, approval, snippet: str(g.snippet) || '', badges: toBadges(g.badges), sourceUrl: safeUrl(g.sourceUrl),
    }]
  })
}

/** 정책 상세 (GET /api/policies/{id}). 서버 값만 옮기고, 모르는 값은 비워 둔다(지어내지 않음). */
export async function getPolicy(policyId: string, options: RequestOptions = {}): Promise<PolicyDetail> {
  let raw: JsonObj | null
  try {
    raw = obj(await requestJson(`/api/policies/${encodeURIComponent(policyId)}`, { signal: options.signal }))
  } catch (error) {
    if (error instanceof ApiError && error.code === 'backend_unavailable') {
      throw new ApiError('backend_unavailable', '정책 정보를 불러오지 못했어요. 잠시 후 다시 눌러 주세요.', true)
    }
    throw error
  }
  const malformed = () => new ApiError('backend_unavailable', '정책 정보를 알아볼 수 없는 모양으로 받았어요. 잠시 후 다시 눌러 주세요.', true)
  const id = str(raw?.policyId)
  const title = str(raw?.title)
  // 요청한 정책과 다른 정책이 오면 보여 주지 않는다 (다른 정책의 신청 방법·전화번호를 안내하면 안 됨)
  if (!raw || !id || !title || id !== policyId) throw malformed()
  // 글자 칸은 글자 또는 비어 있음(null)만, 상태 칸은 정해진 모양만. 틀린 값을 '정상' 기본값으로 바꾸지 않는다
  const textKeys = ['summary', 'sidoName', 'sigunguName', 'keyFigure', 'targetText', 'selectionCriteriaText', 'benefitText', 'applicationText',
    'department', 'contactNote', 'sourceUrl', 'startDate', 'endDate', 'scopeStatus', 'registeredSido']
  if (textKeys.some((k) => raw[k] !== undefined && raw[k] !== null && typeof raw[k] !== 'string')) throw malformed()
  if (raw.bodyIncomplete !== undefined && typeof raw.bodyIncomplete !== 'boolean') throw malformed()
  if (raw.appliesTo !== undefined && !Array.isArray(raw.appliesTo)) throw malformed()
  if (raw.contacts !== undefined && !Array.isArray(raw.contacts)) throw malformed()
  if (raw.benefitRestrictions !== undefined && !Array.isArray(raw.benefitRestrictions)) throw malformed()
  const hl = obj(raw.highlights)
  const forms = Array.isArray(raw.relatedForms) ? raw.relatedForms.flatMap((v) => {
    const f = obj(v)
    const name = str(f?.name)
    const url = safeUrl(f?.url)
    return name && url ? [{ name, url }] : []
  }) : []
  return {
    isExample: false,
    policyId: id,
    title,
    summary: str(raw.summary),
    sidoName: str(raw.sidoName),
    sigunguName: str(raw.sigunguName),
    badges: toBadges(raw.badges),
    highlights: { who: str(hl?.who), what: str(hl?.what), how: str(hl?.how) },
    keyFigure: str(raw.keyFigure),
    targetText: str(raw.targetText),
    selectionCriteriaText: str(raw.selectionCriteriaText),
    benefitText: str(raw.benefitText),
    applicationText: str(raw.applicationText),
    department: str(raw.department),
    contacts: toContacts(raw.contacts),
    contactNote: str(raw.contactNote),
    relatedForms: forms,
    sourceUrl: safeUrl(raw.sourceUrl),
    startDate: str(raw.startDate),
    endDate: str(raw.endDate),
    sources: toGuidelines(raw.sources),
    referenceCandidates: toGuidelines(raw.referenceCandidates),
    appliesTo: strList(raw.appliesTo),
    scopeStatus: str(raw.scopeStatus),
    registeredSido: str(raw.registeredSido),
    bodyIncomplete: raw.bodyIncomplete === true,
    benefitRestrictions: Array.isArray(raw.benefitRestrictions) ? raw.benefitRestrictions.flatMap((v) => {
      const r = obj(v)
      const quote = str(r?.quote)
      const kind = str(r?.kind)
      return quote && quote.trim() && kind ? [{ quote, kind }] : []
    }) : [],
  }
}
