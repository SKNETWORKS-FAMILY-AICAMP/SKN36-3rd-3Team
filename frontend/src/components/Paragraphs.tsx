import { textParagraphs } from '../lib/policyText'

/** 원문을 문단으로 나눠 보여 줍니다 (줄바꿈·글머리 기호 기준, 글자는 그대로). */
export default function Paragraphs({ text, className = '' }: { text: string | null | undefined; className?: string }) {
  const paras = textParagraphs(text)
  if (paras.length === 0) return null
  return (
    <div className={`space-y-2 text-lg leading-relaxed ${className}`}>
      {paras.map((p, i) => (
        <p key={i}>{p}</p>
      ))}
    </div>
  )
}
