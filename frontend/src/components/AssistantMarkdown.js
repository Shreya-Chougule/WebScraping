import React from 'react';

function inlineParts(text, keyPrefix) {
  const pattern = /(\[[^\]]+\]\([^)]+\)|\*\*[^*]+\*\*|`[^`]+`|\*[^*]+\*)/g;
  const parts = String(text || '').split(pattern).filter(Boolean);
  return parts.map((part, index) => {
    const key = `${keyPrefix}-${index}`;
    const link = part.match(/^\[([^\]]+)\]\(([^)]+)\)$/);
    if (link) {
      const href = link[2].trim();
      const allowed = /^\/(?:dashboard|exports|notifications|projects(?:\/(?:all|qualified|assignments|communications|follow-ups|deals|proposals|discovery|intake|sources|activity))?|settings\/(?:automation|team|knowledge))(?:[?#][^\s]*)?$/.test(href)
        && !href.startsWith('//');
      return allowed ? <a key={key} href={href}>{link[1]}</a> : part;
    }
    if (part.startsWith('**') && part.endsWith('**')) return <strong key={key}>{part.slice(2, -2)}</strong>;
    if (part.startsWith('`') && part.endsWith('`')) return <code key={key}>{part.slice(1, -1)}</code>;
    if (part.startsWith('*') && part.endsWith('*')) return <em key={key}>{part.slice(1, -1)}</em>;
    return part;
  });
}

/** Render a deliberately small, safe Markdown subset. Raw HTML is always text. */
export default function AssistantMarkdown({ children }) {
  const lines = String(children || '').replace(/\r\n?/g, '\n').split('\n');
  const blocks = [];
  let paragraph = [];
  let list = [];
  let ordered = false;
  const flushParagraph = () => {
    if (paragraph.length) blocks.push({ type: 'p', text: paragraph.join(' ') });
    paragraph = [];
  };
  const flushList = () => {
    if (list.length) blocks.push({ type: ordered ? 'ol' : 'ul', items: list });
    list = [];
  };

  lines.forEach((line) => {
    const heading = line.match(/^(#{1,3})\s+(.+)$/);
    const bullet = line.match(/^\s*[-*]\s+(.+)$/);
    const number = line.match(/^\s*\d+[.)]\s+(.+)$/);
    const quote = line.match(/^>\s?(.*)$/);
    if (!line.trim()) { flushParagraph(); flushList(); return; }
    if (heading) {
      flushParagraph(); flushList();
      blocks.push({ type: `h${heading[1].length}`, text: heading[2] });
      return;
    }
    if (bullet || number) {
      flushParagraph();
      const nextOrdered = Boolean(number);
      if (list.length && ordered !== nextOrdered) flushList();
      ordered = nextOrdered;
      list.push((bullet || number)[1]);
      return;
    }
    flushList();
    if (quote) { flushParagraph(); blocks.push({ type: 'blockquote', text: quote[1] }); return; }
    paragraph.push(line.trim());
  });
  flushParagraph(); flushList();

  return <div className="assistant-markdown">{blocks.map((block, index) => {
    const content = inlineParts(block.text || '', `block-${index}`);
    if (block.type === 'ul' || block.type === 'ol') {
      const List = block.type;
      return <List key={`block-${index}`}>{block.items.map((item, itemIndex) => <li key={`item-${itemIndex}`}>{inlineParts(item, `item-${index}-${itemIndex}`)}</li>)}</List>;
    }
    if (block.type === 'blockquote') return <blockquote key={`block-${index}`}>{content}</blockquote>;
    const Tag = block.type;
    return <Tag key={`block-${index}`}>{content}</Tag>;
  })}</div>;
}
