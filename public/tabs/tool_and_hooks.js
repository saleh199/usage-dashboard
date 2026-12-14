// Renderer for collectors/tool_and_hooks.py
registerTab('tool_and_hooks', {
  render(d, UI) {
    const s = d.summary;
    return [
      UI.tiles([
        ['Tool calls', UI.fmt(s.tool_calls)],
        ['Tool errors', UI.fmt(s.errors), UI.pct(s.error_pct) + ' error rate'],
        ['Hook interceptions', UI.fmt(s.hook_blocks), 'PreToolUse blocks'],
        ['Delegated after block', UI.pct(s.delegation_pct), 'named subagent spawned within 15 min'],
      ]),
      UI.card('Tool call frequency', 'Hover for main/subagent split and error count', UI.hbars(d.tools.slice(0, 15).map(t => ({
        label: t.tool, value: t.calls, tip: `${t.tool}\nmain: ${t.main}  subagent: ${t.subagent}\nerrors: ${t.errors} (${UI.pct(t.error_pct)})` }))), 'w6'),
      UI.card('Result bloat by tool', 'Estimated tokens returned into context (text chars ÷ 4 + ~1.6k per image)', UI.hbars(
        [...d.tools].sort((a, b) => b.est_tokens - a.est_tokens).slice(0, 15).map(t => ({
          label: t.tool, value: t.est_tokens, tip: `${t.tool}\n~${UI.fmt(t.est_tokens)} tokens\navg ${UI.fmt(t.avg_chars)} chars · max ${UI.fmt(t.max_chars)}` })),
        { color: 'var(--series-2)' }), 'w6'),
      UI.card('Hook interceptions', 'Blocked tool calls and whether the suggested subagent was used afterwards', UI.table(d.interceptions, [
        ['ts', 'When', { fmt: UI.time }], ['command', 'Blocked command', { fmt: v => UI.el('code', {}, v), wrap: true }],
        ['routed_to', 'Routed to'], ['delegated', 'Follow-through', { fmt: v => v == null ? '–' : UI.badge(v ? 'yes' : 'no') }],
        ['delegated_after_s', 'After', { num: true, fmt: v => v == null ? '–' : v + 's' }],
        ['thread', 'Thread'], ['session_id', 'Session', { fmt: UI.short }],
        ['hook', 'Hook', { fmt: v => v.split('/').pop() }]], { empty: 'No hook blocks in this range.' })),
      UI.card('Largest tool results', 'Top Bash/Read/Grep/Glob/WebFetch outputs by size', UI.table(d.bloat_top, [
        ['tool', 'Tool'], ['est_tokens', '~Tokens', { num: true }], ['thread', 'Thread'],
        ['detail', 'Command / description', { fmt: v => UI.el('code', {}, v), wrap: true }], ['ts', 'When', { fmt: UI.time }]]), 'w8'),
      UI.card('Interceptions by target', null, UI.table(d.interceptions_by_target, [
        ['routed_to', 'Subagent'], ['blocks', 'Blocks', { num: true }], ['delegated', 'Delegated', { num: true }]]), 'w4'),
      UI.card('Hook execution latency', 'From hook_success attachments (blocking hooks that exit 2 do not log a duration)', UI.table(d.hooks, [
        ['event', 'Event'], ['command', 'Command', { fmt: v => UI.el('code', {}, v), wrap: true }], ['runs', 'Runs', { num: true }],
        ['avg_ms', 'Avg ms', { num: true }], ['p95_ms', 'p95 ms', { num: true }], ['max_ms', 'Max ms', { num: true }],
        ['nonzero_exits', 'Non-zero exits', { num: true }]])),
      UI.card('All tools', null, UI.table(d.tools, [
        ['tool', 'Tool'], ['calls', 'Calls', { num: true }], ['main', 'Main', { num: true }], ['subagent', 'Subagent', { num: true }],
        ['errors', 'Errors', { num: true }], ['error_pct', 'Error %', { num: true, fmt: UI.pct }],
        ['est_tokens', '~Result tokens', { num: true }], ['max_chars', 'Max chars', { num: true }]])),
    ];
  },
});
