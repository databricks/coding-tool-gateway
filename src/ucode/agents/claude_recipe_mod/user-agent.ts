// The launch's entrypoint in the ucode User-Agent, so the gateway can tell interactive Claude Code
// use from headless use. The format is a contract with the gateway's User-Agent parser:
//
//   ucode/<v> claude/<v> entrypoint/<value> (<os> <os_ver>; <arch>[; mdm])
//
// One space-separated token after the agent tokens and before a trailing platform comment, which
// must not nest parentheses (ug never emits nested ones). `<value>` is Claude Code's own
// `CLAUDE_CODE_ENTRYPOINT` (`cli`, `sdk-cli`, `sdk-ts`, `mcp`, ...), which Claude settles at
// startup before any mod runs; the token is omitted when that value is unset, longer than 64
// characters, or not `[A-Za-z0-9._-]`. It is the process entrypoint: Claude Desktop's per-request
// `CLAUDE_CODE_ENTRYPOINT_ON_REQUESTS` isn't reflected. The entrypoint is per process, so it is
// never persisted in the managed User-Agent: the recipe mod (`register.ts` beside this file)
// inserts it before each request.

const ENTRYPOINT_VALUE = /^[A-Za-z0-9._-]{1,64}$/;
const ENTRYPOINT_TOKEN = /[ \t]+entrypoint\/\S*/g;

function depthAt(text: string, end: number): number {
  let depth = 0;
  for (const char of text.slice(0, end)) depth += char === '(' ? 1 : char === ')' ? -1 : 0;
  return depth;
}

// `headers` with this launch's token in each ucode User-Agent line, replacing any token already
// there, or undefined when nothing changes. Other headers and non-ucode User-Agents are left alone.
export function withEntrypoint(headers: string | undefined, entrypoint: string | undefined): string | undefined {
  if (headers === undefined) return undefined;
  const token = entrypoint !== undefined && ENTRYPOINT_VALUE.test(entrypoint) ? ` entrypoint/${entrypoint}` : '';
  const lines = headers.split(/\r?\n/).map((line) => {
    const colon = line.indexOf(':');
    const value = line.slice(colon + 1).trim();
    if (colon <= 0 || line.slice(0, colon).trim().toLowerCase() !== 'user-agent' || !value.startsWith('ucode/')) {
      return line;
    }
    const comment = /^(.*?)(?:[ \t]+(\([^()]*\)))?$/.exec(value)!;
    // A stale token is dropped only as a top-level product, never inside a parenthesised comment.
    const agents = (comment[1] ?? '').replace(ENTRYPOINT_TOKEN, (match, offset: number, whole: string) =>
      depthAt(whole, offset) === 0 ? '' : match);
    return `${line.slice(0, colon + 1)} ${agents}${token}${comment[2] ? ` ${comment[2]}` : ''}`;
  });
  const tagged = lines.join('\n');
  return tagged === headers.split(/\r?\n/).join('\n') ? undefined : tagged;
}
