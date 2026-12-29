import type { ReactNode } from 'react';

/**
 * Pure-React inline Markdown renderer for untrusted bot comment bodies.
 * Never uses dangerouslySetInnerHTML. Safely renders:
 * - fenced code blocks (```lang ... ```)
 * - inline code (`...`)
 * - bold text (**...**)
 * - line breaks via whitespace-pre-wrap
 */

function renderInlineTokens(text: string, keyPrefix: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  // Match inline code first (so ** inside backticks stays literal), then **bold**
  const pattern = /(`[^`\n]+`|\*\*[^*\n]+?\*\*)/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let tokenIndex = 0;

  while ((match = pattern.exec(text)) !== null) {
    if (match.index > lastIndex) {
      nodes.push(text.slice(lastIndex, match.index));
    }

    const token = match[0];
    const key = `${keyPrefix}-${tokenIndex++}`;
    if (token.startsWith('`') && token.endsWith('`')) {
      nodes.push(
        <code
          key={key}
          className="rounded border border-white/[0.08] bg-zinc-900/90 px-1 py-0.5 font-mono text-[11px] text-sky-200"
        >
          {token.slice(1, -1)}
        </code>,
      );
    } else if (token.startsWith('**') && token.endsWith('**')) {
      nodes.push(
        <strong key={key} className="font-semibold text-zinc-50">
          {token.slice(2, -2)}
        </strong>,
      );
    } else {
      nodes.push(token);
    }

    lastIndex = match.index + token.length;
  }

  if (lastIndex < text.length) {
    nodes.push(text.slice(lastIndex));
  }

  return nodes;
}

export function SafeMarkdown({ content }: { content: string }) {
  // Split on fenced code blocks while preserving them
  const segments = content.split(/(```[\s\S]*?```)/g);

  return (
    <div className="space-y-2 text-xs leading-relaxed text-zinc-200 break-words">
      {segments.map((segment, idx) => {
        if (!segment) return null;

        if (segment.startsWith('```') && segment.endsWith('```') && segment.length >= 6) {
          const inner = segment.slice(3, -3);
          const firstNewline = inner.indexOf('\n');
          const lang =
            firstNewline >= 0 ? inner.slice(0, firstNewline).trim() : '';
          const code =
            firstNewline >= 0 ? inner.slice(firstNewline + 1) : inner;

          return (
            <pre
              key={`code-${idx}`}
              className="overflow-x-auto rounded-md border border-white/[0.08] bg-[#08080b] p-2.5 font-mono text-[11px] leading-relaxed text-zinc-200"
            >
              {lang && (
                <div className="mb-1.5 text-[10px] uppercase tracking-wider text-zinc-500">
                  {lang}
                </div>
              )}
              <code>{code.replace(/\n$/, '')}</code>
            </pre>
          );
        }

        const trimmed = segment.replace(/^\n+|\n+$/g, '');
        if (!trimmed) return null;

        return (
          <div key={`text-${idx}`} className="whitespace-pre-wrap">
            {renderInlineTokens(trimmed, `seg-${idx}`)}
          </div>
        );
      })}
    </div>
  );
}
