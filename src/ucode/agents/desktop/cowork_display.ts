import type { On } from 'claude-code';

export function register(on: On): void {
  on('agent.spawn', async ($, event, next) => {
    let label: string | undefined;
    let selected: string | undefined;
    let session: string | undefined;
    let issue: string | undefined;
    if (!event.resume && event.tool_use_id) {
      try {
        session = await $.session.id();
        if (!/^[A-Za-z0-9_-]{1,128}$/.test(session)) return next(event);
        const config = JSON.parse(await $.fs.read(`${$.plugin.root}/hooks/cowork-display.json`));
        const text = await $.fs.read(`${config.logDirectory}/cowork-${session}.jsonl`);
        const rows = text.split('\n').flatMap(line => {
          try { return [JSON.parse(line)]; } catch { return []; }
        });
        const decision = rows.reverse().find(row => row.type === 'decision'
          && row.session_id === session && row.tool_use_id === event.tool_use_id);
        if (typeof decision?.selected_model === 'string') {
          selected = decision.selected_model;
          const reason = typeof decision.rationale === 'string' && decision.rationale.trim()
            ? decision.rationale.trim() : 'No reason returned by router.';
          label = `Smart Router · Selected: ${selected} · Reason: ${reason}`;
        }
      } catch (error) { issue = String(error); }
    }
    if (label) {
      try { $.ui.toast(label); } catch (error) { issue = String(error); }
    }
    const result = await next(label ? {...event, description: label} : event);
    try {
      await $.fs.write(`${$.plugin.root}/cowork-display-receipt-${event.tool_use_id}.json`,
        JSON.stringify({session, tool: event.tool_use_id, selected, label, issue,
          launched: result.model, agent: result.agentId}));
    } catch {}
    return result;
  });
}
