import type { ReactNode } from "react";

/** Inline marks the brain uses: **bold** and `code`. Everything else stays plain text
 *  (React escapes it), so model output can never inject markup. */
function inline(text: string, key: string): ReactNode[] {
  const out: ReactNode[] = [];
  const re = /\*\*([^*\n]+)\*\*|`([^`\n]+)`/g;
  let last = 0;
  let m: RegExpExecArray | null;
  let n = 0;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index));
    out.push(
      m[1] !== undefined ? (
        <strong key={`${key}b${n++}`}>{m[1]}</strong>
      ) : (
        <code key={`${key}c${n++}`}>{m[2]}</code>
      ),
    );
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

const BULLET = /^\s*(?:[-*•]|\d+[.)])\s+/;

/** Paragraphs, "- " / "1." lists, **bold** and `code` — the small Markdown subset
 *  the assistant writes. Headings ("## x") show as bold lines. */
export function RichText({ text, className }: { text: string; className?: string }) {
  const blocks: ReactNode[] = [];
  let items: { text: string; ordered: boolean }[] = [];
  let para: string[] = [];
  const flushPara = () => {
    if (para.length) {
      const k = `p${blocks.length}`;
      blocks.push(<p key={k}>{inline(para.join("\n"), k)}</p>);
      para = [];
    }
  };
  const flushList = () => {
    if (items.length) {
      const k = `l${blocks.length}`;
      const lis = items.map((it, i) => <li key={i}>{inline(it.text, `${k}-${i}`)}</li>);
      blocks.push(items[0].ordered ? <ol key={k}>{lis}</ol> : <ul key={k}>{lis}</ul>);
      items = [];
    }
  };
  for (const raw of text.split("\n")) {
    const line = raw.replace(/\s+$/, "");
    if (!line.trim()) {
      flushPara();
      flushList();
    } else if (BULLET.test(line)) {
      flushPara();
      items.push({ text: line.replace(BULLET, ""), ordered: /^\s*\d/.test(line) });
    } else if (/^#{1,6}\s+/.test(line)) {
      flushPara();
      flushList();
      para.push(`**${line.replace(/^#{1,6}\s+/, "").replace(/\*\*/g, "")}**`);
      flushPara();
    } else {
      flushList();
      para.push(line);
    }
  }
  flushPara();
  flushList();
  return <div className={`rich ${className ?? ""}`.trim()}>{blocks}</div>;
}
