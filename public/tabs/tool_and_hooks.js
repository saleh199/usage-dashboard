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
        ['Repeated calls', UI.fmt(s.repeat_waste), `extra calls with the same input · ${UI.fmt(s.repeat_groups)} groups · ${UI.fmt(s.loops)} back-to-back loops`],
      ]),
      UI.card('Errors by kind', 'Hover for the tools involved', UI.hbars(d.error_kinds.map(k => ({
        label: k.kind, value: k.errors, tip: `${k.kind}: ${k.errors}\n${k.tools}` })), { color: 'var(--critical)' }), 'w4'),
      UI.card('Recent tool failures', 'Newest first, with the start of the error text', UI.table(d.failures, [
        ['ts', 'When', { fmt: UI.time }], ['tool', 'Tool'], ['kind', 'Kind'],
        ['input', 'Input', { fmt: v => UI.el('code', { title: v }, v.length > 120 ? v.slice(0, 120) + '…' : v), wrap: true }],
        ['error', 'Error', { fmt: v => UI.el('code', {}, v.length > 200 ? v.slice(0, 200) + '…' : v), wrap: true }],
        ['thread', 'Thread'], ['session_id', 'Session', { fmt: UI.short }]], { empty: 'No tool errors in this range.' }), 'w8'),
      UI.card('Repeated identical calls', 'Same tool with the same input ≥3 times in one thread (re-reading a file can be legitimate). Loop = ≥3 in a row with nothing else in between', UI.table(d.repeats, [
        ['loop', 'Loop', { fmt: v => v ? UI.el('span', { class: 'badge' }, UI.el('i', { style: 'background:var(--critical)' }), 'loop') : '–' }],
        ['tool', 'Tool'], ['input', 'Input', { fmt: v => UI.el('code', {}, v), wrap: true }],
        ['count', 'Times', { num: true }], ['streak', 'In a row', { num: true }], ['errors', 'Failed', { num: true }],
        ['span_s', 'Over', { num: true, fmt: v => v < 90 ? v + 's' : Math.round(v / 60) + 'm' }],
        ['thread', 'Thread'], ['session_id', 'Session', { fmt: UI.short }], ['last_ts', 'Last', { fmt: UI.time }]],
        { empty: 'No repeated identical calls in this range.' })),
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
