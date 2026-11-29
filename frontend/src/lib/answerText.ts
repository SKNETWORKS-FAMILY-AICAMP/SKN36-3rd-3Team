/**
 * 답변 글을 화면용 덩어리로 나눕니다 (2026-11-29, 어르신이 읽기 쉽게).
 *
 * 답변을 만드는 LLM이 "- **지원 대상:** …" 같은 마크다운을 섞어 써서, 글자 그대로 보여 주면 별표가 보였습니다.
 * 여기서는 아주 좁은 범위만 처리합니다.
 * - "- ", "* ", "• ", "1. " 로 시작하는 줄 → 목록 항목
 * - "**굵게**" → 굵은 글씨
 * - "### 제목" → 굵은 문단
 * 그 밖의 문법은 글자 그대로 둡니다. HTML 로 바꾸지 않고(주입 위험 없음) 화면 컴포넌트가 React 요소로 그립니다.
 */

export type InlinePart = { text: string; bold: boolean }
/** 목록 항목. 번호 목록이면 답변에 적힌 원래 번호를 그대로 둔다(화면에서 다시 매기지 않음) */
export type ListItem = { parts: InlinePart[]; number: string | null }
export type AnswerBlock =
  | { kind: 'paragraph'; lines: InlinePart[][]; heading: boolean }
  | { kind: 'list'; ordered: boolean; items: ListItem[] }

const LIST_LINE = /^\s*(?:[-*•·]|(\d+)[.)])\s+(.*)$/
const HEADING_LINE = /^\s*#{1,6}\s+(.*)$/

/** "**굵게**" 를 굵은 조각으로 나눕니다. 짝이 안 맞는 별표는 지웁니다. */
export function splitInline(line: string): InlinePart[] {
  const parts: InlinePart[] = []
  const re = /\*\*(.+?)\*\*/g
  let last = 0
  for (const m of line.matchAll(re)) {
    const start = m.index ?? 0
    if (start > last) parts.push({ text: line.slice(last, start), bold: false })
    parts.push({ text: m[1], bold: true })
    last = start + m[0].length
  }
  if (last < line.length) parts.push({ text: line.slice(last), bold: false })
  return parts
    .map((p) => ({ ...p, text: p.text.replace(/\*\*/g, '') }))
    .filter((p) => p.text.length > 0)
}

export function parseAnswer(answer: string): AnswerBlock[] {
  const blocks: AnswerBlock[] = []
  let paragraph: InlinePart[][] = []
  let list: { ordered: boolean; items: ListItem[] } | null = null

  const flushParagraph = () => {
    if (paragraph.length) blocks.push({ kind: 'paragraph', lines: paragraph, heading: false })
    paragraph = []
  }
  const flushList = () => {
    if (list && list.items.length) blocks.push({ kind: 'list', ordered: list.ordered, items: list.items })
    list = null
  }

  for (const raw of answer.replace(/\r\n?/g, '\n').split('\n')) {
    const line = raw.trimEnd()
    if (!line.trim()) {
      flushParagraph()
      flushList()
      continue
    }
    const listMatch = LIST_LINE.exec(line)
    if (listMatch) {
      flushParagraph()
      const ordered = listMatch[1] !== undefined
      if (!list || list.ordered !== ordered) {
        flushList()
        list = { ordered, items: [] }
      }
      list.items.push({ parts: splitInline(listMatch[2]), number: listMatch[1] ?? null })
      continue
    }
    flushList()
    const heading = HEADING_LINE.exec(line)
    if (heading) {
      flushParagraph()
      blocks.push({ kind: 'paragraph', lines: [splitInline(heading[1])], heading: true })
      continue
    }
    paragraph.push(splitInline(line))
  }
  flushParagraph()
  flushList()
  return blocks
}

/** "소리로 듣기"용 글. 기호(별표·목록 표시·#)는 읽지 않고, 내용(숫자·금액·조건·부정 표현)은 그대로 둡니다. */
export function speechText(answer: string): string {
  // 번호 목록은 화면과 같은 원래 번호를 함께 읽는다 ("2번 항목" 같은 안내와 어긋나지 않게)
  const join = (parts: InlinePart[]) => parts.map((p) => p.text).join('').trim()
  return parseAnswer(answer)
    .flatMap((block) =>
      block.kind === 'list'
        ? block.items.map((item) => (item.number ? `${item.number}. ` : '') + join(item.parts))
        : block.lines.map(join),
    )
    .filter(Boolean)
    .join('\n')
}
