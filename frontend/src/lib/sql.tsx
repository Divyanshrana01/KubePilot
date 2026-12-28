import type { ReactNode } from "react";

const KEYWORDS = new Set(
  `add all alter analyze and any as asc begin between by cascade case cast check column commit constraint create cross
  current_date current_time current_timestamp database default delete desc distinct drop else end except execute exists
  explain extract false fetch filter first for foreign from full function grant group having ilike in index inner insert
  intersect interval into is join key last lateral left like limit natural not null nulls offset on or order outer over
  partition primary recursive references replace returning revoke right rollback row rows schema select set show similar
  table temporary then to transaction trigger true truncate union unique update using values view when where window with`
    .split(/\s+/),
);

// Comments, strings and quoted names come first, so the words inside them are not taken for commands.
const TOKEN =
  /(?<comment>--[^\n]*|\/\*[\s\S]*?\*\/)|(?<string>'(?:''|[^'])*')|"[^"]*"|(?<number>\b\d+(?:\.\d+)?\b)|(?<word>[a-z_]\w*)|(?<symbol>[*=<>!+\-/%|]+)/gi;

// Wraps each part of a query in its colour. The text itself is unchanged.
export function colourSql(sql: string): ReactNode[] {
  const parts: ReactNode[] = [];
  let end = 0;
  for (const match of sql.matchAll(TOKEN)) {
    const [text] = match;
    let kind = Object.entries(match.groups ?? {}).find(([, value]) => value !== undefined)?.[0];
    const after = match.index + text.length;
    if (kind === "word") {
      const rest = sql.slice(after);
      // DATE '2026-05-01' is a command, but a column may also be called date
      if (KEYWORDS.has(text.toLowerCase()) || /^\s+'/.test(rest)) kind = "keyword";
      else kind = /^\s*\(/.test(rest) ? "function" : undefined;
    }
    if (!kind) continue;
    parts.push(
      sql.slice(end, match.index),
      <span key={match.index} className={`sql-${kind}`}>
        {text}
      </span>,
    );
    end = after;
  }
  return [...parts, sql.slice(end)];
}
