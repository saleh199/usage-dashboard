// Renderer for collectors/claude_mem.py
registerTab('claude_mem', {
  render(d, UI) {
    if (!d.installed) return [UI.card('claude-mem not detected', null,
      UI.el('div', { class: 'empty' }, `No database at ${d.db.path} and no claude-mem hooks or observer sessions in range.`))];
    const s = d.summary, usd = UI.usd, db = d.db, ob = db.observer || {}, pr = db.produced || {};
    const billing = Object.keys(ob.billing || {}).join(', ');
    const h = d.health;
    const healthBadge = !h ? '–' : h.consecutiveFailures ? UI.badge('mismatch') : UI.el('span', { class: 'badge' },
      UI.el('i', { style: 'background:var(--good)' }), `✓ healthy · last success ${UI.ago(h.lastSuccessAt / 1000)}`);
    return [
      UI.el('div', { class: 'card', style: 'grid-column: span 12; padding: 8px 16px' }, UI.el('span', { class: 'sub' },
        `Observer cost from ${s.observer_source}` + (db.available ? ` (${db.path}, read-only)` : '') +
        (billing ? ` · billing: ${billing}${billing === 'subscription' ? ' → API-equivalent, not billed per token' : ''}` : '') +
        ` · observer health: `, healthBadge)),
      UI.hero({
        key: 'mem', label: 'What claude-mem cost (est.)', value: s.total_cost_est || 0, fmt: usd,
        say: UI.say([UI.pct(s.share_pct)], ' of your ', [usd(s.your_cost)], ` Claude Code cost over ${UI.rangeText()}. `, pr.observations != null ? 'It recorded ' : null,
          pr.observations != null ? [[UI.fmt(pr.observations)], ' observations and made'] : 'It made', ' you wait ', [`${s.hook_time_s}s`], ' on blocking hooks.'),
        side: UI.sbar([
          { label: 'Your sessions', value: Math.max(0, (s.your_cost || 0) - (s.injected_cost_est || 0)), color: 'var(--series-1)' },
          { label: 'Injected context (est.)', value: s.injected_cost_est, color: 'var(--series-4)', note: 'Already inside your sessions’ cost' },
          { label: 'Observer calls', value: s.observer_cost, color: UI.FAMILY.claude_mem, note: 'claude-mem’s own model calls' },
        ], { fmt: usd, caption: 'Your Claude Code cost plus claude-mem’s observer' }),
      }),
      UI.tiles([
        ['Observer LLM calls', usd(s.observer_cost), `${UI.fmt(ob.calls)} calls · ${(ob.by_model || []).map(m => m.model.replace(/^claude-/, '')).join(', ') || '–'}`],
        ['Context injected', UI.fmt(s.injected_tokens) + ' tok', `${s.injections} injections · ~${usd(s.injected_cost_est)} incl. re-reads`],
        ['Blocking hook time', `${s.hook_time_s}s`, `${UI.fmt(s.hook_runs)} hook runs`],
        ['Observations', UI.fmt(pr.observations), `${UI.fmt(pr.summaries)} summaries · ${UI.fmt(pr.discovery_tokens)} discovery tokens`],
      ]),
      UI.card('Observer cost over time', `claude-mem’s own model calls, per ${ob.timeline?.bucket_s === 86400 ? 'day' : 'hour'}`,
        UI.stacked(ob.timeline?.points || [], [['cost', 'Observer', 'var(--series-3)']], { vfmt: usd, step: ob.timeline?.bucket_s }), 'w8'),
      UI.card('Observations by type', 'What claude-mem recorded', UI.hbars((pr.by_type || []).map(o => ({
        label: o.type, value: o.count, tip: `${o.type}: ${o.count} observations\n${UI.fmt(o.discovery_tokens)} discovery tokens` })),
        { color: 'var(--series-3)' }), 'w4'),
      UI.card('Hooks', 'Blocking hooks add wait time before the tool call or session start; async hooks do not',
        UI.table(d.hooks, [
          ['event', 'Event'], ['command', 'Command', { fmt: v => UI.el('code', {}, v), wrap: true }],
          ['blocking', 'Type', { fmt: v => v ? 'blocking' : 'async' }], ['runs', 'Runs', { num: true }],
          ['total_s', 'Total s', { num: true }], ['avg_ms', 'Avg ms', { num: true }], ['p95_ms', 'p95 ms', { num: true }],
          ['max_ms', 'Max ms', { num: true }]], { empty: 'No claude-mem hook runs in this range.' })),
      UI.card('Context injected into your sessions', 'Est. cost = tokens × (one cache write + a cache read on every later turn until compaction), at the session’s main-model rates',
        UI.table(d.injections_by_hook, [
          ['hook', 'Hook'], ['count', 'Injections', { num: true }], ['tokens', '~Tokens', { num: true }],
          ['est_cost', 'Est. cost', { num: true, fmt: usd }]], { empty: 'No claude-mem context injected in this range.' }), 'w6'),
      UI.card('What claude-mem captured', null, UI.table([
        { k: 'Prompts captured', v: pr.prompts_captured }, { k: 'Tool uses captured', v: pr.tool_uses_captured },
        { k: 'Observations', v: pr.observations }, { k: 'Session summaries', v: pr.summaries },
        { k: 'File-context injections (Read)', v: pr.file_context_injections },
        { k: 'Discovery tokens (claude-mem’s own value metric)', v: pr.discovery_tokens },
        ...Object.entries(db.sessions_by_platform || {}).map(([p, n]) => ({ k: `Sessions from ${p}`, v: n }))],
        [['k', 'Item'], ['v', 'Count', { num: true }]]), 'w6'),
      UI.card('Recent injections', 'First 160 characters of what the model saw', UI.table(d.injection_samples, [
        ['ts', 'When', { fmt: UI.time }], ['hook', 'Hook'], ['session_id', 'Session', { fmt: UI.short }],
        ['tokens', '~Tokens', { num: true }], ['preview', 'Preview', { wrap: true }]], { empty: 'None in this range.' })),
      UI.card('Observer token usage', `${UI.fmt(ob.input)} input · ${UI.fmt(ob.cache_write)} cache write · ${UI.fmt(ob.cache_read)} cache read · ${UI.fmt(ob.output)} output` +
        ` · ${d.observer_in_transcripts.sessions} observer sessions also appear as transcripts (${usd(d.observer_in_transcripts.cost)}, included in the other tabs)`,
        UI.table(ob.by_model || [], [['model', 'Model'], ['calls', 'Calls', { num: true }], ['tokens', 'Tokens', { num: true }],
          ['cost', 'Cost', { num: true, fmt: usd }]])),
    ];
  },
});
