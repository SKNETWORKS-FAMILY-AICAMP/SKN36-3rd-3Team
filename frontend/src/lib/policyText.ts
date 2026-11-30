/**
 * 정책 원문(복지로)에서 화면에 짧게 보여 줄 부분을 고릅니다. LLM 을 쓰지 않는 규칙이고, 글자를 바꾸지 않습니다.
 *
 * - targetExcerpt: "지원 대상" 원문의 첫 조각 (요약이 아니라 **원문 일부**). 뒤에 조건이 더 있으면 truncated=true
 * - requiredDocuments: "신청 방법" 원문에서 서류 안내 부분. 경계를 찾을 수 있을 때만 돌려주고, 애매하면 null.
 *   규칙으로는 서류를 빠짐없이 자를 수 없어서(검토에서 꼬리 누락 확인) 화면은 '원문 일부'로만 표시하고
 *   '다른 서류가 더 필요할 수 있어요' 와 신청 방법 원문을 항상 함께 보여 준다. 항목을 지우는 규칙은 두지 않는다.
 *
 * 원칙: 잘못 자르느니 숨긴다. 화면은 항상 전체 원문을 바로 펼쳐 볼 수 있게 두고 "기관에 꼭 확인"을 붙인다.
 * 규칙을 바꾸면 scripts/check-policy-text.ts 로 전체 정책에 다시 돌려 확인한다.
 */
import type { PolicyDetail } from '../types/view'

/** 줄바꿈 문자(\r 포함)를 공백으로 바꾼 뒤 비교·자르기를 한다. 보여 줄 때도 같은 글자다. */
function flat(text: string): string {
  return text.replace(/\r\n?|\n/g, ' ')
}

/**
 * '차상위계층 확인서신청방법 :' 처럼 다음 칸 이름이 앞 글자에 붙어 있으면, 칸 이름 앞에 띄어쓰기를 넣어
 * 경계를 찾기 쉽게 한다. 항목 글자는 그대로이고, 칸 사이 띄어쓰기만 하나 생긴다.
 */
const GLUED_LABEL = /(?<=[가-힣)\]])((?:신청|접수|제출|문의|지급|처리|선정|이용)\s*(?:방법|기관|처|장소|기간|절차|시기|대상|일)\s*[:：])/g

/** 다음 항목·다른 칸이 시작되는 표시: 글머리 기호, '※', '*', 붙어 쓴 'ㅇ', 'OO : ' 같은 칸 이름 */
const BULLET = String.raw`[○□■◎◆▶●※*]`
// 칸 이름. 단 '보호자 대리 신청시:', '부부 주소가 다를 경우:' 같은 조건 머리말은 다른 칸이 아니라 같은 목록 안이다
// 칸 이름 모양: 붙여 쓴 한 낱말('신청방법'), 한 글자씩 띄운 이름('제 출 처'), 알려진 두 낱말 이름('지급 시기').
// 여러 낱말을 아무렇게나 묶지 않는다 ('확인서 신청방법 :' 을 통째로 칸 이름으로 보면 '확인서'가 잘림)
const LABEL = String.raw`(?:[가-힣]{2,8}|[가-힣](?:\s[가-힣]){1,5}|[가-힣]{1,4}\s(?:시기|방법|기간|장소|절차|기관|대상|처|일))(?<!시|경우|때)\s*[:：]`
const SECTION_BREAK = new RegExp(
  [
    BULLET,
    String.raw`(?:^|\s)ㅇ\s*[가-힣]`,      // 'ㅇ 신청기관' 처럼 한글 ㅇ 을 글머리로 쓴 경우
    String.raw`(?<=[^\sㄱ-ㅎ가-힣])ㅇ\s`,   // '신분증ㅇ 신청기관' 처럼 붙어 쓴 경우 (앞 글자가 한글 낱말이면 제외)
    String.raw`(?<=[가-힣)\]])ㅇ\s(?=[가-힣]+\s*[:：])`,
    String.raw`-\s*${LABEL}`,              // '- 제 출 처 :'
    String.raw`\d+[).]\s*${LABEL}`,        // '3) 신청서 접수마감 :'
    String.raw`(?:^|\s)${LABEL}`,          // ' 지급 :'
    String.raw`→|->`,                      // '→ 조사 및 선정' 같은 절차 화살표
    // ':' 없이 이어지는 다음 제목 (' 서비스 이용방법', ' 신청절차', ' 문의처')
    String.raw`\s(?:서비스\s*)?(?:이용|신청|지급|접수|처리|지원)\s*(?:방법|절차|기간|시기|장소|내용)(?=\s|$)`,
    String.raw`\s(?:문의처?|유의\s*사항)(?=\s|$)`,
  ].join('|'),
)
/** 항목이 서류 이름이 아니라 절차 단계로 끝남 ('…신청서 제출', '…의뢰서 송부') */
const PROCESS_END = /(?:제출|송부|청구|신청|방문|확인|지급|통보|접수|의뢰|선정|작성)\s*(?:함|합니다)?$/

/**
 * 절차 문장인지: 동사로 끝나고 낱말이 셋 이상('검진기관 방문 시 동의서 작성').
 * '위임장 제출' 처럼 짧은 것은 서류 안내일 수 있어 절차로 보지 않는다.
 */
function isProcessSentence(item: string): boolean {
  const t = item.replace(/[\s,.;]+$/, '')
  return PROCESS_END.test(t) && t.split(/\s+/).length >= 3
}

/** 잘린 조각 ('진료비 계산서 또는') */
const DANGLING_END = /(?:또는|및|혹은|등의|그리고)$/
/** 번호가 붙은 다음 칸 ('2) 지급시기', '주민등록등초본3) 지급시기'). 쉼표로 이어 쓴 목록에서만 쓴다 */
const NUMBERED_NEXT = /\d+\)\s*[가-힣]/ // '1.' 은 날짜('2026. 1. 1. 이후')와 헷갈려 ')' 만 본다

/** 괄호 짝이 맞는지. 잘린 조각이면 짝이 안 맞는다 → 숨김 */
function balanced(text: string): boolean {
  let depth = 0
  for (const ch of text) {
    if (ch === '(' || ch === '（') depth++
    else if (ch === ')' || ch === '）') depth--
    if (depth < 0) return false
  }
  return depth === 0
}

/** 준비 서류 표시어. 뒤에 ':' 나 줄바꿈·'-' 목록이 와야 목록으로 본다 ('구비서류 제출 및 …' 같은 절차 글은 제외) */
const DOC_MARK = /(구비\s*서류|제출\s*서류|준비\s*서류|필요\s*서류|신청\s*서류|준비물)\s*(?:\([^)]{0,20}\))?\s*(?:[:：]|(?=-)|\s{2,}(?=-))/g
const DOC_WORD = /서|증|본|통장|사본|신분|사진|확인|영수|동의/
const INLINE_MAX = 200
const LIST_MAX = 500

export type RequiredDocuments = {
  /** 원문의 표시어 그대로 (예: '구비서류') */
  label: string
  /** 원문 조각 그대로 (목록이면 '- ' 항목을 줄로 나눈 것) */
  items: string[]
  /** 한 줄로 이어 쓴 원문 조각 */
  text: string
}

export function requiredDocuments(applicationText: string | null | undefined): RequiredDocuments | null {
  if (!applicationText) return null
  const text = flat(applicationText).replace(GLUED_LABEL, ' $1')
  const marks = [...text.matchAll(DOC_MARK)]
  // 사업이 여럿이라 서류 목록이 둘 이상이면 어느 것이 맞는지 화면이 고를 수 없음 → 숨김
  if (marks.length !== 1) return null
  const mark = marks[0]
  const label = mark[1].replace(/\s+/g, '')
  const rest = text.slice((mark.index ?? 0) + mark[0].length)
  const isList = /^\s*-/.test(rest)

  if (isList) {
    // '- 항목' 이 이어지는 동안만 읽는다. 끝: '- 이름 :' 같은 다른 칸, 글머리 기호, '-' 없이 시작하는 다른 글(넓은 띄어쓰기 뒤)
    // 목록 안의 '*참고' '※' 줄과 '(… 제출 생략)' 같은 괄호 단서는 끝이 아니라 앞 항목에 붙는 설명이다
    const body = rest.replace(/^\s*-\s*/, '')
    const LIST_BREAK = new RegExp(SECTION_BREAK.source.replace(BULLET, '[○□■◎◆▶●]'))
    const ends = [body.search(LIST_BREAK), body.search(/\s{2,}(?=[^\s\-*※(])/)].filter((n) => n > 0)
    const segment = (ends.length ? body.slice(0, Math.min(...ends)) : body).trim()
    const items = segment.split(/\s+-\s+/).map((i) => i.replace(/\s+/g, ' ').replace(/[\s,;]+$/, '').trim()).filter(Boolean)
    if (!items.length || segment.length > LIST_MAX || !items.some((i) => DOC_WORD.test(i))) return null
    // '- 명예수당 : …', '- 사망위로금 : …' 처럼 항목마다 사업 이름이 붙으면 여러 사업의 서류가 섞인 것 → 숨김
    if (items.some((i) => new RegExp(`^${LABEL}`).test(i)) || !looksLikeDocuments(items)) return null
    return { label, items, text: items.join(', ') }
  }

  const startsNumbered = /^\s*\d+[).]/.test(rest)
  const ends = [rest.search(SECTION_BREAK), rest.search(/\s{2,}\S/), rest.search(/\.\s/), startsNumbered ? -1 : rest.search(NUMBERED_NEXT)]
    .filter((n) => n > 0)
  let segment = (ends.length ? rest.slice(0, Math.min(...ends)) : rest).trim()
  segment = segment.replace(/\s*\d+[).]\s*$/, '').replace(/[\s,.;]+$/, '').trim()
  if (segment.length < 2 || segment.length > INLINE_MAX || !DOC_WORD.test(segment)) return null
  if (new RegExp(`(?:^|\\s)${LABEL}`).test(segment)) return null // 조각 안에 다른 칸 이름이 남아 있으면 경계가 애매
  // '신청서- 처방전- 통장 사본' 처럼 '-' 를 붙여 쓴 목록은 항목으로 나눈다 (글자는 그대로)
  const items = segment.split(/\s*(?:(?<=\S)-\s|\s-\s)\s*/).map((i) => i.trim()).filter(Boolean)
  if (!looksLikeDocuments(items)) return null
  return { label, items, text: items.join(' - ') }
}

/** 서류 목록다운지: 괄호 짝, 잘린 끝, 절차 단계 아님 */
function looksLikeDocuments(items: string[]): boolean {
  if (!items.length || !items.every(balanced)) return false
  const last = items[items.length - 1].replace(/[\s,.;]+$/, '')
  if (DANGLING_END.test(last)) return false
  const processLike = items.filter(isProcessSentence).length
  return processLike * 2 <= items.length // 절차 문장이 절반을 넘을 때만 절차 목록으로 보고 숨김
}

/** "□ 지원대상 :" 처럼 앞에 붙은 칸 이름 */
const TARGET_LABEL = /^\s*(?:[○□■◎◆▶●ㅇ-]\s*)?(?:\d+[).]\s*)?(?:지원\s*대상(?:자)?|대\s*상(?:자)?|신청\s*대상|자격)\s*[:：]\s*/
const EXCERPT_MAX = 90

export type TargetExcerpt = { excerpt: string; truncated: boolean }

export function targetExcerpt(targetText: string | null | undefined): TargetExcerpt | null {
  if (!targetText) return null
  const text = flat(targetText).trim()
  if (!text) return null
  // 앞의 글머리 기호와 '지원대상 :', '교 통 비:' 같은 칸 이름은 떼고 내용부터 보여 준다
  let body = text.replace(TARGET_LABEL, '')
  for (let i = 0; i < 3; i++) body = body.replace(new RegExp(`^\\s*(?:[○□■◎◆▶●ㅇ*-]\\s*)?(?:${LABEL}\\s*)?`), '')
  if (!body.trim()) body = text
  const ends = [
    body.search(new RegExp(`\\s${BULLET}|(?<=\\S)[○□■◎◆▶●※]|\\s-\\s|(?<=\\S)-\\s|\\s{2,}\\S|\\s\\d+\\)\\s*[가-힣]|\\s\\d+\\.\\s*${LABEL}|\\s[①-⑳]`)),
    body.search(/(?<=[가-힣)])[.。]\s/), // 날짜 '2026. 1.' 의 마침표에서는 자르지 않음
  ].filter((n) => n > 0)
  const end = ends.length ? Math.min(...ends) : -1
  let excerpt = (end > 0 ? body.slice(0, end + (body[end] === '.' || body[end] === '。' ? 1 : 0)) : body).trim()
  if (excerpt.replace(/[^가-힣A-Za-z0-9]/g, '').length < 4) excerpt = body.trim()
  if (excerpt.length > EXCERPT_MAX) {
    // 낱말 중간에서 자르지 않게 마지막 띄어쓰기에서 자른다
    const cut = excerpt.lastIndexOf(' ', EXCERPT_MAX)
    excerpt = `${excerpt.slice(0, cut > 40 ? cut : EXCERPT_MAX)}…`
  }
  const shown = excerpt.replace(/…$/, '')
  const truncated = body.replace(/\s+/g, ' ').trim().length > shown.replace(/\s+/g, ' ').trim().length + 1
  return { excerpt, truncated }
}

/**
 * 지역 표시. 4차 데이터는 적용 지역이 확정이 아닐 수 있어서 '전국 공통'으로 단정하지 않습니다.
 * - 시도가 있으면 그 지역 (확정이 아니면 '적용 지역은 기관에 확인' 을 덧붙임)
 * - 등록 시도만 있으면 '○○ 등록 · 적용 지역 확인 필요'
 * - 4차인데 아무 지역 정보가 없으면 표시하지 않음 / 3차(지역 상태 없음)는 기존처럼 '전국 공통'
 */
export function regionLabel(data: PolicyDetail): { text: string | null; note: string | null } {
  const v3 = data.scopeStatus !== null || data.appliesTo.length > 0 || data.registeredSido !== null
  if (data.sidoName) {
    const text = `${data.sidoName}${data.sigunguName ? ` ${data.sigunguName}` : ' 전체'}`
    return { text, note: v3 && data.scopeStatus !== 'confirmed' ? '적용 지역은 담당 기관에 확인해 주세요' : null }
  }
  if (data.registeredSido) return { text: `${data.registeredSido} 등록`, note: '적용 지역 확인이 필요해요' }
  return { text: v3 ? null : '전국 공통', note: null }
}

/**
 * 원문을 읽기 좋게 문단으로 나눈다 (글자는 바꾸지 않고, 앞뒤 공백만 정리).
 * - 원문의 줄바꿈에서 나눈다 (설명 글은 줄바꿈이 있다).
 * - 줄바꿈 없이 붙어 온 원문은 글머리 기호(❏ ❍ □ ○ ■ ◎ ◆ ◇ ▶ ▷ ●)와 번호 붙은 칸 이름('1. 거주요건 :') 앞에서 나눈다.
 *   ①② 같은 번호는 문장 속 참조('위 ①에 해당')와 구별이 어려워 나누지 않는다.
 *   기호 뒤에 띄어쓰기·괄호가 올 때만 나눈다 ('○○시'처럼 이름을 가린 글자는 나누지 않음).
 */
const PARA_MARK = '❏❍□○■◎◆◇▶▷●'
// 글머리 기호 앞, 또는 '1. 거주요건 :'·'2) 신청방법 :' 처럼 번호 붙은 칸 이름 앞 (날짜 '2024. 1. 1.'은 뒤에 칸 이름이 없어 안 나눔)
const PARA_BREAK = new RegExp(
  String.raw`\s*(?<![${PARA_MARK}])(?=[${PARA_MARK}][\s([「<])|\s+(?=\d{1,2}[.)]\s?[가-힣][가-힣\s]{1,9}[:：])`,
  'g',
)

export function textParagraphs(text: string | null | undefined): string[] {
  if (!text) return []
  return text
    .split(/\r\n?|\n/)
    .flatMap((line) => line.split(PARA_BREAK))
    .map((p) => p.replace(/\s+/g, ' ').trim())
    .filter(Boolean)
}
