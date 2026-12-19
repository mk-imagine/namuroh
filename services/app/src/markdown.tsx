// A page's Markdown, as Preact elements (ADR 0019): the one renderer for the
// app, and later for the pre-rendered files, which build from this source,
// so the two can't drift. marked only tokenizes; this maps tokens to
// elements, so raw HTML is shown as text, never as markup.
import { Lexer, type Token, type Tokens } from "marked";
import type { ComponentChildren } from "preact";
import { useEffect, useState } from "preact/hooks";
import "./markdown.css";

const SAFE_HREF = /^(?:https?:|mailto:|\/(?!\/)|#)/i;

export function Markdown({ source }: { source: string }) {
  return <>{blocks(Lexer.lex(source))}</>;
}

function blocks(tokens: Token[]): ComponentChildren[] {
  return tokens.map(block);
}

function block(t: Token, key: number): ComponentChildren {
  switch (t.type) {
    case "heading": {
      // The page's title is the h1; its sections start at h2.
      const H = `h${Math.min((t as Tokens.Heading).depth + 1, 6)}` as "h2";
      return <H key={key}>{inline((t as Tokens.Heading).tokens)}</H>;
    }
    case "paragraph":
      return <p key={key}>{inline((t as Tokens.Paragraph).tokens)}</p>;
    case "text": {
      const x = t as Tokens.Text;
      return x.tokens ? inline(x.tokens) : x.text;
    }
    case "list": {
      const l = t as Tokens.List;
      const L = l.ordered ? "ol" : "ul";
      return <L key={key}>{l.items.map((it, i) => <li key={i}>{blocks(it.tokens)}</li>)}</L>;
    }
    case "blockquote":
      return <blockquote key={key}>{blocks((t as Tokens.Blockquote).tokens)}</blockquote>;
    case "code": {
      const c = t as Tokens.Code;
      // A demonstration's placeholder: ```demo quakes```.
      if (c.lang === "demo") return <DemoSlot key={key} name={c.text.trim()} />;
      return <pre key={key}><code>{c.text}</code></pre>;
    }
    case "hr":
      return <hr key={key} />;
    case "space":
      return null;
    default:
      return <p key={key}>{t.raw}</p>;
  }
}

function inline(tokens: Token[] = []): ComponentChildren[] {
  return tokens.map((t, i) => {
    switch (t.type) {
      case "text": {
        const x = t as Tokens.Text;
        return x.tokens ? inline(x.tokens) : x.text;
      }
      case "escape":
        return (t as Tokens.Escape).text;
      case "strong":
        return <strong key={i}>{inline((t as Tokens.Strong).tokens)}</strong>;
      case "em":
        return <em key={i}>{inline((t as Tokens.Em).tokens)}</em>;
      case "del":
        return <del key={i}>{inline((t as Tokens.Del).tokens)}</del>;
      case "codespan":
        return <code key={i}>{(t as Tokens.Codespan).text}</code>;
      case "br":
        return <br key={i} />;
      case "link": {
        const a = t as Tokens.Link;
        return SAFE_HREF.test(a.href) ? <a key={i} href={a.href}>{inline(a.tokens)}</a> : inline(a.tokens);
      }
      default:
        return t.raw;
    }
  });
}

// An empty slot with a loading indicator in the file; in the browser, the
// app puts the demonstration's component here (Phase 2 plan, Stage 2).
function DemoSlot({ name }: { name: string }) {
  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);
  return (
    <div class="demo" data-demo={name}>
      {mounted ? <p class="demo-mounted">{name}: the demonstration's component</p> : <p class="loading">Loading {name}…</p>}
    </div>
  );
}
