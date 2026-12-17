// Renderer for collectors/model_routing.py
registerTab('model_routing', {
  render(d, UI) {
    const fams = Object.entries(d.families);
    const all = fams.reduce((a, [, f]) => ({ total: a.total + f.total, read: a.read + f.cache_read,
      prompt: a.prompt + f.input + f.cache_write + f.cache_read, calls: a.calls + f.calls }), { total: 0, read: 0, prompt: 0, calls: 0 });
    const famSeries = fams.map(([k]) => [k, k[0].toUpperCase() + k.slice(1), UI.FAMILY[k] || UI.FAMILY.other]);
    const used = d.agents.filter(a => a.calls);
    const hit = all.prompt ? 100 * all.read / all.prompt : null, mism = d.agents.filter(a => a.status === 'mismatch').length;
    return [
      UI.hero({
        key: 'cachehit', label: 'Prompt tokens served from cache', value: hit, fmt: v => v == null ? '–' : v.toFixed(1) + '%',
        tone: d.tones.cache, flag: hit >= 80 ? 'healthy' : null,
        say: UI.say([UI.fmt(all.total)], ` tokens over ${UI.rangeText()} in `, [UI.fmt(all.calls)], ' calls. Subagents handled ',
          [UI.pct(d.offload_pct)], ' of the tokens', mism ? ['; ', [`${mism} agent${mism > 1 ? 's' : ''}`], ' ran on a model their definition didn’t ask for.'] : '.'),
        side: UI.sbar(UI.TOKENS.map(([k, l, c]) => ({ label: l, value: fams.reduce((a, [, f]) => a + (f[k] || 0), 0), color: c })),
          { caption: 'Every token sent or received, by type' }),
      }),
      UI.tiles([
        ['Total tokens', UI.fmt(all.total), `${UI.fmt(all.calls)} API calls (deduped)`],
        ['Subagent offload', UI.pct(d.offload_pct), `${UI.fmt(d.split.subagent.total)} tokens in subagents`],
        ['Subagent runs', UI.fmt(d.recent_runs.length), `${used.length} of ${d.agents.length} agent types used`],
        ['Routing mismatches', String(mism), 'model ≠ asked at launch', d.tones.mismatch, mism ? 'mismatch' : 'all match'],
      ]),
      UI.card('Tokens over time by model', `Stacked per ${d.timeline.bucket_s === 3600 ? 'hour' : 'day'} · all four token types`,
        [UI.legend(famSeries), UI.stacked(d.timeline.points, famSeries, { step: d.timeline.bucket_s })], 'w8'),
      UI.card('Main vs subagent', 'Total tokens and cost by thread type', UI.hbars([['Main thread', d.split.main], ['Subagents', d.split.subagent]]
        .map(([label, b]) => ({ label, value: b.total, tip: `${label}: ${UI.fmt(b.total)} tokens · ${UI.usd(b.cost)}\n` +
          UI.TOKENS.map(([k, l]) => `${l}: ${UI.fmt(b[k])}`).join('\n') + `\ncache hit ${UI.pct(b.cache_hit_pct)}` })),
        { fmtV: v => `${UI.fmt(v)} (${UI.pct(100 * v / ((d.split.main.total + d.split.subagent.total) || 1))})` }), 'w4'),
      UI.card('Token breakdown by model family', null, UI.table(fams.map(([k, f]) => ({ family: k, ...f })), [
        ['family', 'Model'], ['calls', 'Calls', { num: true }], ['input', 'Input', { num: true }],
        ['cache_write', 'Cache write', { num: true }], ['cache_read', 'Cache read', { num: true }],
        ['output', 'Output', { num: true }], ['total', 'Total', { num: true }], ['cost', 'Cost', { num: true, fmt: UI.usd }], ['cache_hit_pct', 'Cache hit', { num: true, fmt: UI.pct }]])),
      UI.card('Subagent routing', 'Each run vs the model its definition asked for at launch; “Defined model” is today’s', UI.table(d.agents, [
        ['agent_type', 'Agent'], ['status', 'Status', { fmt: UI.badge }], ['expected_model', 'Defined model'],
        ['observed_models', 'Observed', { fmt: v => v.join(', ') || '–' }], ['runs', 'Runs', { num: true }],
        ['calls', 'Calls', { num: true }], ['total', 'Tokens', { num: true }], ['cost', 'Cost', { num: true, fmt: UI.usd }], ['advisor_cost', 'Advisor (extra)', { num: true, fmt: UI.usd }],
        ['cache_hit_pct', 'Cache hit', { num: true, fmt: UI.pct }],
        ['defined', 'Has definition', { fmt: v => v ? 'yes' : 'no (built-in)' }]])),
      UI.card('Recent subagent runs', 'Linked to parent session via <session>/subagents/agent-<id>.jsonl', UI.table(d.recent_runs, [
        ['first_ts', 'Started', { fmt: UI.time }], ['agent_type', 'Agent'], ['families', 'Model', { fmt: v => v.join(', ') }],
        ['calls', 'Calls', { num: true }], ['tokens', 'Tokens', { num: true }], ['cost', 'Cost', { num: true, fmt: UI.usd }],
        ['session_id', 'Parent session', { fmt: UI.short }], ['project', 'Project']])),
    ];
  },
});
