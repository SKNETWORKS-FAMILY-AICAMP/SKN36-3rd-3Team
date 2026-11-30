/**
 * policyText.ts 규칙 점검 (LLM·서버 없이). Node 22.18+ / 24 는 TypeScript 를 그대로 실행합니다.
 *
 *   cd frontend && node scripts/check-policy-text.ts            # 고정 사례 시험 + 전체 정책 통계
 *   node scripts/check-policy-text.ts --samples 40               # 준비물 결과 표본 출력(사람 대조용)
 *
 * 고정 사례가 하나라도 틀리면 종료 코드 1.
 */
import { readFileSync, existsSync } from 'node:fs'
import { requiredDocuments, targetExcerpt, textParagraphs } from '../src/lib/policyText.ts'

let failed = 0
function expect(name: string, ok: boolean, detail = ''): void {
  if (!ok) failed++
  console.log(`${ok ? '✅' : '❌'} ${name}${ok ? '' : ` → ${detail}`}`)
}

// ---------- 고정 사례: 원문 일부 그대로 ----------
const docs = (t: string) => requiredDocuments(t)

const r1 = docs('□ 신청절차 ○ 신청방법 : 방문신청 ○ 구비서류 - [필수] 신청서 1부. - [필수] 신분증 사본 1부 ○ 문의 : 노인복지과')
expect('목록형: 항목만, 1부 안 잘림', JSON.stringify(r1?.items) === JSON.stringify(['[필수] 신청서 1부.', '[필수] 신분증 사본 1부']), JSON.stringify(r1))

const r2 = docs('구비서류: 신청서, 사망진단서, 통장사본, 신분증ㅇ 신청기관: 읍.면사무소')
expect("붙어 쓴 'ㅇ 신청기관' 에서 끝", r2?.text === '신청서, 사망진단서, 통장사본, 신분증', JSON.stringify(r2))

expect('절차 글(구비서류 제출 및 …)은 목록 아님', docs('구비서류 제출 및 대상 확인(보건소 방문) -> 시술 -> 지급') === null)
expect("'구비서류를 첨부하여' 문장은 목록 아님", docs('구비서류를 첨부하여 시군에 신청') === null)

const r3 = docs('구비서류 : 신청서, 통장사본   3) 신청서 접수마감 : 매월 15일')
expect('넓은 띄어쓰기·번호 칸에서 끝', r3?.text === '신청서, 통장사본', JSON.stringify(r3))

const r4 = docs('제출서류: 신청서, 통장사본, 등본 *지원절차 : 주소지 관할 읍면동 신청')
expect("'*지원절차' 에서 끝", r4?.text === '신청서, 통장사본, 등본', JSON.stringify(r4))

const r5 = docs('1) 명예수당 - 제출서류: 신청서, 참전유공자증 2) 사망위로금 - 제출서류: 신청서, 사망진단서')
expect('서류 목록이 둘이면 숨김', r5 === null, JSON.stringify(r5))

const r6 = docs('구비서류 : 신청서, 신분증(보훈유공자 및 유족 증), 통장사본, 주민등록등초본3)')
expect("끝에 붙은 '3)' 제거", r6?.text === '신청서, 신분증(보훈유공자 및 유족 증), 통장사본, 주민등록등초본', JSON.stringify(r6))

const r7 = docs('구비 서류   - 신청서 1부   - 위임장 및 대리인의 신분증서(대리 신청의 경우에 한함)')
expect('대리 신청 단서 보존', r7?.items[1] === '위임장 및 대리인의 신분증서(대리 신청의 경우에 한함)', JSON.stringify(r7))

expect("번호 붙은 다음 칸 '2) 지급시기' 에서 끝", docs('구비서류 : 신청서, 장애인 통장사본 2) 지급시기 및 지급방법')?.text === '신청서, 장애인 통장사본')
expect("'→' 절차에서 끝 + 괄호 짝 안 맞으면 숨김", docs('구비서류 : 신분증, 급여제공 신청서, 국민건강보험료 고지서 등) → 조사 및 선정') === null)
expect('잘려서 괄호가 열린 채면 숨김', docs('구비서류 : 신청서, 의료기관 발급서류(입원: 입퇴원확인서, 진단서 등 /') === null)
expect('항목마다 사업 이름이 붙으면 숨김', docs('신청서류 - 참전명예수당 : 신청서, 통장사본 - 사망위로금 : 제적등본, 통장 사본') === null)

expect('절차 단계 목록은 숨김', docs('구비서류 : 신청인 동행정복지센터에 수리신청서 제출 / 협력업체 수리의뢰서 송부 / 시청에 수리비용 청구'.replace(/ \/ /g, '  - ').replace(': ', ': - ')) === null)
expect("'또는' 으로 끝나 잘린 조각은 숨김", docs('구비서류 : 신청서, 진료비 계산서 또는') === null)
expect("':' 없는 다음 제목 '서비스 이용방법' 에서 끝", docs('준비서류: 건강보험 납부 영수증(해당자에 한함), 신분증, 기타 증빙서류 서비스 이용방법 - 방문')?.text === '건강보험 납부 영수증(해당자에 한함), 신분증, 기타 증빙서류')
const glued = docs('제출서류: 치매치료관리비 지원신청서- 약 처방전, 약제비 세부내역서- 본인 명의 통장 사본 1부')
expect("붙여 쓴 '-' 목록은 항목으로 나눔", glued?.items.length === 3 && glued.items[2] === '본인 명의 통장 사본 1부', JSON.stringify(glued))

// Codex 검토(MARK-UIAPPLY)에서 서류가 빠지던 실제 원문 3건 (회귀 방지)
const c1 = docs('구비서류 : 수급자증명서 또는 차상위계층 확인서신청방법 : 신분증 및 구비서류 지참하여 동대문구보건소 예방접종실 방문')
expect("붙어 쓴 다음 칸 '신청방법 :' 앞에서 끝 (확인서 보존)", c1?.text === '수급자증명서 또는 차상위계층 확인서', JSON.stringify(c1))
const c2 = docs('1) 접 수 처 : 읍면 사회복지담당2) 신청서류    - 주택수리신청서   - 건물주·토지소유주 동의서 (해당자)     *건물주와 토지소유주가 다를 경우, 토지소유주에게도 집수리동의서 징구   - 거주사실확인서 (무허가·미등기주택 소유자)   - 주민등록초본(주소변동이력 포함) (무허가·미등기주택 소유자)3) 지급개시일 : 희망 신청대상자에 대한 주택점검 조사')
expect("목록 안 '*참고' 줄 뒤 항목도 보존", c2?.items.length === 4 && c2.items[3] === '주민등록초본(주소변동이력 포함) (무허가·미등기주택 소유자)', JSON.stringify(c2))
const c3 = docs('신청방법 : 임실군치매안심센터 방문신청제출서류 - 당해연도 처방전(질병코드 포함) - 신분증, 통장사본 - 주민등록등본, 건강보험자격확인서 및 납부확인서   (행정정보공동이용 사전동의서 작성 시 제출 생략) - 보호자 대리 신청시: 보호자 신분증, 가족관계증명서, 위임장(또는 도장)')
expect("'제출 생략' 단서와 보호자 대리 신청 서류 보존", c3?.items.length === 4 && c3.items[2].includes('제출 생략') && c3.items[3].startsWith('보호자 대리 신청시'), JSON.stringify(c3))
expect("짧은 '위임장 제출' 은 절차로 보고 지우지 않음", docs('구비서류 - 신청서 - 위임장 제출')?.items.length === 2)
expect("'보호자 위임장 제출' 도 항목을 지우지 않음", docs('구비서류: - 신청서 - 보호자 위임장 제출')?.items.length === 2)

const t1 = targetExcerpt('□ 지원대상 :  신청일 현재 광주시에 주민등록을 두고 있는 75세 이상의 노인   ○ 전입 또는 연령도래 등 …   ○ 제외대상 - 시설입소생활자')
expect('대상 원문 일부 + 조건 더 있음', t1?.excerpt === '신청일 현재 광주시에 주민등록을 두고 있는 75세 이상의 노인' && t1.truncated === true, JSON.stringify(t1))
const t2 = targetExcerpt('사망한 참전유공자(6.25, 참전유공자)의 배우자')
expect('짧은 대상은 그대로, 더 없음', t2?.excerpt === '사망한 참전유공자(6.25, 참전유공자)의 배우자' && t2.truncated === false, JSON.stringify(t2))

const t3 = targetExcerpt('- 교 통 비:  한부모가족지원법 대상 한부모 가족 중고생 자녀(생계·의료급여 수급자 제외)  - 교육비: …')
expect('칸 이름만 나오지 않게 내용부터', t3?.excerpt.startsWith('한부모가족지원법 대상') === true && t3.truncated, JSON.stringify(t3))
const t4 = targetExcerpt('강북구 거주 40세 이상(1986. 12. 31. 이전 출생자) 구직자 ※ 제외: 재직자')
expect('날짜 속 마침표에서 안 자름', t4?.excerpt === '강북구 거주 40세 이상(1986. 12. 31. 이전 출생자) 구직자' && t4.truncated, JSON.stringify(t4))
const t5 = targetExcerpt('1) 지원대상 : 관내에서 의로운 행위로 사망하거나 부상당한 사람 2) 선정기준 : 심의 결정')
expect("다음 번호 칸 '2) 선정기준' 에서 끝", t5?.excerpt === '관내에서 의로운 행위로 사망하거나 부상당한 사람' && t5.truncated, JSON.stringify(t5))

// ---------- 전체 정책 통계 ----------
const path = '../data/rag/nationwide_v3/policy_metadata_input.jsonl'
if (existsSync(path)) {
  const rows = readFileSync(path, 'utf8').split('\n').filter(Boolean).map((l) => JSON.parse(l))
  let shown = 0
  let truncated = 0
  const samples: string[] = []
  for (const r of rows) {
    const d = requiredDocuments(r.application_text)
    if (d) {
      shown++
      samples.push(`${r.policy_id} | ${d.label}: ${d.items.join(' / ')}`)
    }
    if (targetExcerpt(r.target_text)?.truncated) truncated++
  }
  console.log(`\n정책 ${rows.length}건 | 준비물 상자 표시 ${shown}건 | 대상 원문 일부만 보이는 정책 ${truncated}건`)
  const n = Number(process.argv[process.argv.indexOf('--samples') + 1] || 0)
  if (process.argv.includes('--samples')) {
    // 고정 간격으로 고른 표본 (실행마다 같음)
    const step = Math.max(1, Math.floor(samples.length / n))
    samples.filter((_, i) => i % step === 0).slice(0, n).forEach((s) => console.log(' -', s))
  }
}
console.log(failed ? `\n고정 사례 ${failed}개 실패` : '\n고정 사례 모두 통과')
// (종료는 맨 아래)

// ---------- 문단 나누기 (textParagraphs) ----------
{
  const eq = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b)
  const p1 = textParagraphs('❏ 난청은 노년기의 문제임.\n ❏ 보청기는 효과적임.\n ❏ 이에 지원함.')
  expect('줄바꿈에서 문단', eq(p1, ['❏ 난청은 노년기의 문제임.', '❏ 보청기는 효과적임.', '❏ 이에 지원함.']), JSON.stringify(p1))
  const p2 = textParagraphs('○ 신청기한 : 1년 이내○ 필요서류 : 사망진단서  ○ (지원대상) 65세 이상')
  expect('붙어 온 글머리 기호에서 문단', eq(p2, ['○ 신청기한 : 1년 이내', '○ 필요서류 : 사망진단서', '○ (지원대상) 65세 이상']), JSON.stringify(p2))
  const p3 = textParagraphs('○○시 거주자 □□동 주민센터 신청')
  expect("'○○시' 같은 가린 이름은 안 나눔", eq(p3, ['○○시 거주자 □□동 주민센터 신청']), JSON.stringify(p3))
  const p4 = textParagraphs('❍ 지원대상 : 만 70세 이상 1. 거주요건 : 1년 이상 거주 2) 자격요건 : 수급자 2024. 1. 1. 부터')
  expect('❍ 기호·번호 칸 이름에서 문단, 날짜는 안 나눔', eq(p4, ['❍ 지원대상 : 만 70세 이상', '1. 거주요건 : 1년 이상 거주', '2) 자격요건 : 수급자 2024. 1. 1. 부터']), JSON.stringify(p4))
  expect('빈 값', eq(textParagraphs(null), []) && eq(textParagraphs('  \n '), []))
  if (existsSync(path)) {
    const rows = readFileSync(path, 'utf8').split('\n').filter(Boolean).map((l) => JSON.parse(l))
    let changed = 0, split = 0
    for (const r of rows) for (const f of ['summary', 'target_text', 'selection_criteria_text', 'benefit_text', 'application_text']) {
      const t: string = r[f] || ''
      if (!t) continue
      const ps = textParagraphs(t)
      // 글자를 잃지 않았는지 (공백만 빼고 같아야 함)
      if (ps.join('').replace(/\s/g, '') !== t.replace(/\s/g, '')) changed++
      if (ps.length > 1) split++
    }
    expect(`문단 나누기가 글자를 바꾸지 않음 (문단 2개 이상 ${split}칸)`, changed === 0, `${changed}칸 글자 달라짐`)
  }
}
process.exit(failed ? 1 : 0)
