/**
 * 답변 글을 읽기 쉽게 보여 줍니다: 문단 사이 여백, 목록은 큰 점과 넉넉한 줄 간격, "**굵게**" 는 굵은 글씨.
 * 어떤 글이 와도 HTML 로 해석하지 않습니다(React 가 글자로 넣음). 처리 규칙은 lib/answerText.ts 참고.
 */
import { parseAnswer, type InlinePart } from '../lib/answerText'

function Inline({ parts }: { parts: InlinePart[] }) {
  return (
    <>
      {parts.map((p, i) => (p.bold ? <strong key={i} className="font-bold">{p.text}</strong> : <span key={i}>{p.text}</span>))}
    </>
  )
}

export default function AnswerText({ text, className = '' }: { text: string; className?: string }) {
  const blocks = parseAnswer(text)
  return (
    <div className={`flex flex-col gap-3 text-lg leading-8 ${className}`}>
      {blocks.map((block, i) =>
        block.kind === 'list' ? (
          <ul key={i} className="flex flex-col gap-2">
            {block.items.map((item, j) => (
              <li key={j} className="flex gap-2">
                <span aria-hidden className="mt-[0.1em] shrink-0 font-bold text-primary-dark">
                  {item.number ? `${item.number}.` : '•'}
                </span>
                <span className="min-w-0">
                  {item.number && <span className="sr-only">{item.number}. </span>}
                  <Inline parts={item.parts} />
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p key={i} className={block.heading ? 'font-bold' : ''}>
            {block.lines.map((line, j) => (
              <span key={j}>
                {j > 0 && <br />}
                <Inline parts={line} />
              </span>
            ))}
          </p>
        ),
      )}
    </div>
  )
}
