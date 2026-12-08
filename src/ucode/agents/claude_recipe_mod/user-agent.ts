// The launch's entrypoint in the ucode User-Agent. The format is a contract with the gateway's
// User-Agent parser:
//
//   ucode/<v> claude/<v> entrypoint/<value> (<os> <os_ver>; <arch>[; mdm])
//
// One space-separated token after the agent tokens and before a trailing platform comment, which
// must not nest parentheses (ug never emits nested ones). `<value>` is Claude Code's settled
// `CLAUDE_CODE_ENTRYPOINT`; the token is omitted when that value is unset, longer than 64
// characters, or not `[A-Za-z0-9._-]`.

const ENTRYPOINT_VALUE = /^[A-Za-z0-9._-]{1,64}$/;
const ENTRYPOINT_TOKEN = /[ \t]+entrypoint\/\S*/g;

function depthAt(text: string, end: number): number {
  let depth = 0;
  for (const char of text.slice(0, end)) depth += char === '(' ? 1 : char === ')' ? -1 : 0;
  return depth;
}

// `headers` with this launch's token in each ucode User-Agent line, replacing any token already
// there, or undefined when nothing changes. Only those lines' values change: every other byte,
// line separators included, is kept.
export function withEntrypoint(headers: string | undefined, entrypoint: string | undefined): string | undefined {
  if (headers === undefined) return undefined;
  const token = entrypoint !== undefined && ENTRYPOINT_VALUE.test(entrypoint) ? ` entrypoint/${entrypoint}` : '';
  // Separators sit at the odd indexes.
  const parts = headers.split(/(\r?\n)/);
  for (let index = 0; index < parts.length; index += 2) {
    const line = parts[index];
    const colon = line.indexOf(':');
    if (colon <= 0 || line.slice(0, colon).trim().toLowerCase() !== 'user-agent') continue;
    const [, before, value, after] = /^([ \t]*)([\s\S]*?)([ \t]*)$/.exec(line.slice(colon + 1))!;
    if (!value.startsWith('ucode/')) continue;
    const comment = /^([\s\S]*?)(?:[ \t]+(\([^()]*\)))?$/.exec(value)!;
    // A stale token is dropped only as a top-level product, never inside a parenthesised comment.
    const agents = (comment[1] ?? '').replace(ENTRYPOINT_TOKEN, (match, offset: number, whole: string) =>
      depthAt(whole, offset) === 0 ? '' : match);
    parts[index] = `${line.slice(0, colon + 1)}${before}${agents}${token}${comment[2] ? ` ${comment[2]}` : ''}${after}`;
  }
  const tagged = parts.join('');
  return tagged === headers ? undefined : tagged;
}
