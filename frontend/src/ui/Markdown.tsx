import React from 'react';

/**
 * Minimal, dependency-free markdown renderer for model output.
 * Supports headings, bullet/numbered lists, bold, inline code, and paragraphs.
 */
function renderInline(text: string, keyBase: string): React.ReactNode[] {
  const parts = text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).filter(Boolean);
  return parts.map((p, i) => {
    if (p.startsWith('**') && p.endsWith('**'))
      return (
        <strong key={`${keyBase}-${i}`} className="font-semibold text-fg">
          {p.slice(2, -2)}
        </strong>
      );
    if (p.startsWith('`') && p.endsWith('`'))
      return (
        <code
          key={`${keyBase}-${i}`}
          className="rounded bg-white/[0.06] px-1 py-px font-mono text-[0.92em] text-fg"
        >
          {p.slice(1, -1)}
        </code>
      );
    return <React.Fragment key={`${keyBase}-${i}`}>{p}</React.Fragment>;
  });
}

export const Markdown: React.FC<{ text: string; className?: string }> = ({ text, className }) => {
  const lines = text.replace(/\r/g, '').split('\n');
  const blocks: React.ReactNode[] = [];
  let list: { ordered: boolean; items: string[] } | null = null;

  const flushList = () => {
    if (!list) return;
    const Tag = list.ordered ? 'ol' : 'ul';
    blocks.push(
      <Tag
        key={`l-${blocks.length}`}
        className={
          list.ordered
            ? 'my-1.5 list-decimal space-y-1 pl-5 marker:text-fg-3'
            : 'my-1.5 list-disc space-y-1 pl-5 marker:text-fg-4'
        }
      >
        {list.items.map((it, i) => (
          <li key={i}>{renderInline(it, `li-${blocks.length}-${i}`)}</li>
        ))}
      </Tag>
    );
    list = null;
  };

  lines.forEach((raw, idx) => {
    const line = raw.trimEnd();
    const bullet = line.match(/^\s*[-*•]\s+(.*)$/);
    const numbered = line.match(/^\s*\d+[.)]\s+(.*)$/);
    const heading = line.match(/^(#{1,4})\s+(.*)$/);

    if (bullet || numbered) {
      const ordered = Boolean(numbered);
      if (!list || list.ordered !== ordered) {
        flushList();
        list = { ordered, items: [] };
      }
      list.items.push((bullet ?? numbered)![1]);
      return;
    }
    flushList();
    if (!line.trim()) return;
    if (heading) {
      blocks.push(
        <div key={`h-${idx}`} className="mb-1 mt-3 text-sm font-semibold text-fg first:mt-0">
          {renderInline(heading[2], `h-${idx}`)}
        </div>
      );
      return;
    }
    if (/^-{3,}$/.test(line.trim())) {
      blocks.push(<hr key={`hr-${idx}`} className="my-3 border-line" />);
      return;
    }
    blocks.push(
      <p key={`p-${idx}`} className="my-1.5 first:mt-0">
        {renderInline(line, `p-${idx}`)}
      </p>
    );
  });
  flushList();

  return <div className={className}>{blocks}</div>;
};
