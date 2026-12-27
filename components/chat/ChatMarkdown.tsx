'use client';

import { Check, Copy } from 'lucide-react';
import { Fragment, useState, type ReactNode } from 'react';
import styles from './SupportChat.module.css';

function CodeBlock({ language, code }: { language: string; code: string }) {
  const [copied, setCopied] = useState(false);
  const copy = () => {
    void navigator.clipboard?.writeText(code).then(() => {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    }).catch(() => {});
  };
  return (
    <div className={styles.mdCodeBlock}>
      <div className={styles.mdCodeHeader}>
        <span>{language || 'code'}</span>
        <button type="button" className={styles.mdCopyBtn} onClick={copy} aria-label="Sao chép đoạn mã">
          {copied ? <><Check size={13} aria-hidden="true" /> Đã chép</> : <><Copy size={13} aria-hidden="true" /> Sao chép</>}
        </button>
      </div>
      <pre><code>{code}</code></pre>
    </div>
  );
}

function prettifyInlineMath(text: string): string {
  if (!text.includes('$') && !text.includes('\\')) return text;
  return text
    .replace(/\$\$([\s\S]*?)\$\$/g, (_, expr: string) => expr.trim())
    .replace(/\$([^$\n]+)\$/g, (_, expr: string) => expr.trim())
    .replace(/\\frac\{([^{}]+)\}\{([^{}]+)\}/g, '$1/$2')
    .replace(/\\left|\\right/g, '')
    .replace(/\\implies/g, '⇒')
    .replace(/\\iff/g, '⇔')
    .replace(/\\to|\\rightarrow/g, '→')
    .replace(/\\pi/g, 'π')
    .replace(/\\alpha/g, 'α')
    .replace(/\\beta/g, 'β')
    .replace(/\\theta/g, 'θ')
    .replace(/\\infty/g, '∞')
    .replace(/\\pm/g, '±')
    .replace(/\\times|\\cdot/g, '·')
    .replace(/\\leq|\\le/g, '≤')
    .replace(/\\geq|\\ge/g, '≥')
    .replace(/\\neq|\\ne/g, '≠')
    .replace(/\\approx/g, '≈')
    .replace(/\\in\b/g, '∈')
    .replace(/\\mathbb\{Z\}/g, 'ℤ')
    .replace(/\\mathbb\{R\}/g, 'ℝ')
    .replace(/\\mathbb\{N\}/g, 'ℕ')
    .replace(/\\sqrt\{([^{}]+)\}/g, '√($1)')
    .replace(/\\(sin|cos|tan|cot|log|ln)\b/g, '$1');
}

function renderInline(text: string): ReactNode {
  const tokens = text.split(/(`[^`\n]+`|\*\*[^*\n]+\*\*|\*[^*\n]+\*)/g);
  if (tokens.length === 1) return prettifyInlineMath(text);
  return tokens.map((token, idx) => {
    if (token.startsWith('`') && token.endsWith('`') && token.length > 2) {
      return <code key={idx} className={styles.mdInlineCode}>{token.slice(1, -1)}</code>;
    }
    if (token.startsWith('**') && token.endsWith('**') && token.length > 4) {
      return <strong key={idx}>{prettifyInlineMath(token.slice(2, -2))}</strong>;
    }
    if (token.startsWith('*') && token.endsWith('*') && token.length > 2 && !token.startsWith('**')) {
      return <em key={idx}>{prettifyInlineMath(token.slice(1, -1))}</em>;
    }
    return <Fragment key={idx}>{prettifyInlineMath(token)}</Fragment>;
  });
}

function parseTableRow(line: string): string[] {
  return line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(cell => cell.trim());
}

function isTableSeparator(line: string): boolean {
  const trimmed = line.trim();
  return /^\|?[\s:-]+(?:\|[\s:-]+)+\|?$/.test(trimmed);
}

function renderMarkdownSegment(segment: string, keyPrefix: string): ReactNode[] {
  const lines = segment.replace(/\r\n/g, '\n').split('\n');
  const nodes: ReactNode[] = [];
  let i = 0;

  // A partial line can start with "***" or "---" without being a rule.
  // Match whole rules only, both here and at paragraph boundaries.
  const horizontalRule = /^(?:---+|\*\*\*+)$/;
  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();
    if (!trimmed) { i++; continue; }

    // Horizontal rule
    if (horizontalRule.test(trimmed)) {
      nodes.push(<hr key={`${keyPrefix}-hr-${i}`} className={styles.mdHr} />);
      i++; continue;
    }

    // Heading (#, ##, ###, ####)
    const heading = trimmed.match(/^(#{1,4})\s+(.+)$/);
    if (heading) {
      const level = heading[1].length;
      nodes.push(<div key={`${keyPrefix}-h-${i}`} className={level <= 2 ? styles.mdH2 : styles.mdH3}>{renderInline(heading[2])}</div>);
      i++; continue;
    }

    // Markdown table
    if (trimmed.includes('|') && i + 1 < lines.length && isTableSeparator(lines[i + 1])) {
      const headers = parseTableRow(lines[i]);
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && lines[i].trim() && lines[i].includes('|')) {
        rows.push(parseTableRow(lines[i]));
        i++;
      }
      nodes.push(
        <div key={`${keyPrefix}-tbl-${i}`} className={styles.mdTableWrap}>
          <table className={styles.mdTable}>
            <thead><tr>{headers.map((cell, ci) => <th key={ci}>{renderInline(cell)}</th>)}</tr></thead>
            <tbody>{rows.map((row, ri) => <tr key={ri}>{headers.map((_, ci) => <td key={ci}>{renderInline(row[ci] ?? '')}</td>)}</tr>)}</tbody>
          </table>
        </div>
      );
      continue;
    }

    // Blockquote
    if (trimmed.startsWith('> ')) {
      const quoted: string[] = [];
      while (i < lines.length && lines[i].trim().startsWith('> ')) {
        quoted.push(lines[i].trim().slice(2));
        i++;
      }
      nodes.push(<blockquote key={`${keyPrefix}-q-${i}`} className={styles.mdQuote}>{renderInline(quoted.join('\n'))}</blockquote>);
      continue;
    }

    // Ordered list
    if (/^\d+\.\s+/.test(trimmed)) {
      const items: string[] = [];
      while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) {
        items.push(lines[i].trim().replace(/^\d+\.\s+/, ''));
        i++;
      }
      nodes.push(<ol key={`${keyPrefix}-ol-${i}`} className={styles.bubbleSteps}>{items.map((item, idx) => <li key={idx}>{renderInline(item)}</li>)}</ol>);
      continue;
    }

    // Unordered list (-, *, •)
    if (/^[-*•]\s+/.test(trimmed)) {
      const items: string[] = [];
      while (i < lines.length && (/^[-*•]\s+/.test(lines[i].trim()) || (lines[i].startsWith('  ') && items.length > 0 && lines[i].trim()))) {
        if (/^[-*•]\s+/.test(lines[i].trim())) {
          items.push(lines[i].trim().replace(/^[-*•]\s+/, ''));
        } else {
          items[items.length - 1] += '\n' + lines[i].trim();
        }
        i++;
      }
      nodes.push(<ul key={`${keyPrefix}-ul-${i}`} className={styles.bubbleBullets}>{items.map((item, idx) => <li key={idx}>{renderInline(item)}</li>)}</ul>);
      continue;
    }

    // Regular paragraph (stop before next structural block)
    // Always consume at least one line, including incomplete streamed Markdown.
    const para = [lines[i++]];
    while (
      i < lines.length && lines[i].trim()
      && !horizontalRule.test(lines[i].trim())
      && !/^(?:#{1,4}\s+|>\s+|\d+\.\s+|[-*•]\s+)/.test(lines[i].trim())
      && !(lines[i].includes('|') && i + 1 < lines.length && isTableSeparator(lines[i + 1]))
    ) {
      para.push(lines[i]);
      i++;
    }
    nodes.push(<p key={`${keyPrefix}-p-${i}`} className={styles.bubbleParagraph}>{renderInline(para.join('\n'))}</p>);
  }
  return nodes;
}

export function ChatMarkdown({ text, streaming = false }: { text: string; streaming?: boolean }) {
  const parts: ReactNode[] = [];
  const fenceRegex = /```([A-Za-z0-9_+#.-]*)\n?([\s\S]*?)```/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let segIndex = 0;

  while ((match = fenceRegex.exec(text)) !== null) {
    if (match.index > lastIndex) {
      parts.push(...renderMarkdownSegment(text.slice(lastIndex, match.index), `seg-${segIndex++}`));
    }
    parts.push(<CodeBlock key={`code-${segIndex++}`} language={match[1]} code={match[2].replace(/\n$/, '')} />);
    lastIndex = fenceRegex.lastIndex;
  }

  const tail = text.slice(lastIndex);
  // While streaming an unclosed fenced code block, render it nicely as live code instead of raw backticks.
  const openFence = streaming ? tail.match(/^([\s\S]*?)```([A-Za-z0-9_+#.-]*)\n?([\s\S]*)$/) : null;
  if (openFence) {
    if (openFence[1]) parts.push(...renderMarkdownSegment(openFence[1], `seg-${segIndex++}`));
    parts.push(<CodeBlock key={`code-live-${segIndex++}`} language={openFence[2]} code={openFence[3]} />);
  } else if (tail) {
    parts.push(...renderMarkdownSegment(tail, `seg-${segIndex++}`));
  }

  return <div className={styles.mdRoot}>{parts}{streaming && <span className={styles.streamCursor} aria-hidden="true" />}</div>;
}
