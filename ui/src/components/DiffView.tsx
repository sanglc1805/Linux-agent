interface DiffViewProps {
  text: string
  className?: string
}

type DiffKind = 'add' | 'del' | 'hunk' | 'meta' | 'context'

function classify(line: string): { kind: DiffKind; sign: string } {
  if (/^(\+\+\+|---|diff --git|index )/.test(line)) return { kind: 'meta', sign: ' ' }
  if (line.startsWith('@@')) return { kind: 'hunk', sign: ' ' }
  if (line.startsWith('+')) return { kind: 'add', sign: '+' }
  if (line.startsWith('-')) return { kind: 'del', sign: '-' }
  return { kind: 'context', sign: ' ' }
}

export function DiffView({ text, className = '' }: DiffViewProps) {
  const lines = text.split('\n')
  if (lines.length > 1 && lines[lines.length - 1] === '') lines.pop()
  return (
    <div className={`diff-view ${className}`} role="region" aria-label="Diff preview">
      {lines.map((line, index) => {
        const { kind, sign } = classify(line)
        return (
          <div key={index} className="diff-line" data-kind={kind}>
            <span className="diff-gutter">{sign}</span>
            <span>{kind === 'add' || kind === 'del' ? line.slice(1) : line}</span>
          </div>
        )
      })}
    </div>
  )
}
