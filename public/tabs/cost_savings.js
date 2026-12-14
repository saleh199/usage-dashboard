// Renderer for collectors/cost_savings.py
const prettyModel = id => id.replace(/^claude-/, '').replace(/-(\d+)-(\d+)$/, ' $1.$2').replace(/-(\d+)$/, ' $1')
  .replace(/^\w/, c => c.toUpperCase());
const familyOf = id => (id.match(/opus|sonnet|haiku|fable/) || ['other'])[0];

registerTab('cost_savings', {
  render(d, UI) {
    const s = d.summary, usd = UI.usd;
    const famSeries = ['opus', 'sonnet', 'haiku', 'fable', 'other']
      .filter(f => d.timeline.points.some(p => p[f])).map(f => [f, f[0].toUpperCase() + f.slice(1), UI.FAMILY[f]]);
    const cm = d.claude_mem;
    if (d.timeline.points.some(p => p.claude_mem)) famSeries.push(['claude_mem', 'claude-mem observer', UI.FAMILY.claude_mem]);
    const actual = d.scenarios[0].cost || 0;
    const rt = d.reconciliation_totals, g = d.idle_gaps;
    return [
      UI.el('div', { class: 'card', style: 'grid-column: span 12; padding: 8px 16px' },
        UI.el('span', { class: 'sub' }, `${d.pricing.billing}. Rates: `, UI.el('a', { href: d.pricing.source, target: '_blank',
          style: 'color: var(--series-1)' }, 'Claude API pricing'), ` (fetched ${d.pricing.fetched}), editable in pricing.json.` +
          (s.unpriced_calls ? ` ${s.unpriced_calls} calls on unpriced models: ${Object.keys(s.unpriced_models).join(', ')}.` : ''))),
      UI.tiles([
        ['Cost', usd(s.cost), `${UI.fmt(s.calls)} calls · Claude Code ${usd(s.claude_code_cost)} + claude-mem ${usd(cm.observer_cost)}`],
        ['claude-mem (est.)', usd(cm.total_est), `${UI.pct(cm.share_pct)} of cost · observer ${usd(cm.observer_cost)} ` +
          `(${UI.fmt(cm.observer_calls)} calls, ${cm.source}) + injected context ${usd(cm.injected_cost_est)} (est.)`],
        ['Saved by prompt caching', usd(s.cache_savings), `${UI.pct(s.cache_savings_pct)} cheaper than uncached`],
        ['Saved by subagent routing', usd(s.routing_savings), 'vs running subagents on the main model'],
        ['Context isolation (est.)', usd(s.isolation_savings_est), 'subagent output kept out of main context'],
        ['Subagent share', UI.pct(s.cost ? 100 * s.subagent_cost / s.cost : null), `${usd(s.subagent_cost)} of ${usd(s.cost)}`],
        ['Wasted cache writes (est.)', usd(d.cache_waste.cost_est), `${UI.fmt(d.cache_waste.wasted_tokens)} tokens never read before expiry ` +
          `(${UI.pct(d.cache_waste.wasted_pct)} of writes) · ${usd(d.cache_waste.premium_est)} above plain input`],
      ]),
      UI.tiles(d.by_model.map(m => [
        UI.el('span', { class: 'badge' }, UI.el('i', { style: `background:${UI.FAMILY[familyOf(m.model)] || UI.FAMILY.other}` }), prettyModel(m.model)),
        usd(m.total),
        `${UI.pct(s.cost ? 100 * m.total / s.cost : null)} of cost · ${UI.fmt(m.calls)} calls · ${usd(m.calls ? m.total / m.calls : null)}/call`])),
      UI.card('Cost by model', 'Hover a bar for the token-type breakdown', UI.hbars(d.by_model.map(m => ({
        label: prettyModel(m.model), value: m.total,
        tip: `${prettyModel(m.model)}: ${usd(m.total)} (${UI.pct(s.cost ? 100 * m.total / s.cost : null)})\n` +
          `input ${usd(m.input)} · cache write 5m ${usd(m.cache_write_5m)} · 1h ${usd(m.cache_write_1h)}\n` +
          `cache read ${usd(m.cache_read)} · output ${usd(m.output)}` + (m.web_search ? ` · web search ${usd(m.web_search)}` : '') +
          `\nwithout caching: ${usd(m.nocache)}` })), { fmtV: usd, color: 'var(--series-1)' }), 'w6'),
      UI.card('What this usage would have cost', 'Same token counts, priced under each counterfactual', UI.hbars(
        d.scenarios.map((x, i) => ({ label: x.scenario.replace(/ \(.*\)$/, ''), value: x.cost,
          tip: `${x.scenario}\n${usd(x.cost)}` + (i ? `\n+${usd(x.cost - actual)} vs actual (×${(x.cost / (actual || 1)).toFixed(1)})` : '') })),
        { fmtV: usd, color: 'var(--series-1)' }), 'w6'),
      UI.card('Cost over time by model', `Per ${d.timeline.bucket_s === 3600 ? 'hour' : 'day'}`,
        [UI.legend(famSeries), UI.stacked(d.timeline.points, famSeries, { vfmt: usd, step: d.timeline.bucket_s })]),
      UI.card('Cost by model and token type', 'Cache writes split by TTL (Claude Code requests 1-hour caching)', UI.table(d.by_model, [
        ['model', 'Model', { fmt: prettyModel }], ['calls', 'Calls', { num: true }], ['input', 'Input', { num: true, fmt: usd }],
        ['cache_write_5m', 'Write 5m', { num: true, fmt: usd }], ['cache_write_1h', 'Write 1h', { num: true, fmt: usd }],
        ['cache_read', 'Cache read', { num: true, fmt: usd }], ['output', 'Output', { num: true, fmt: usd }],
        ['web_search', 'Web search', { num: true, fmt: usd }], ['total', 'Total', { num: true, fmt: usd }],
        ['nocache', 'If uncached', { num: true, fmt: usd }], ['cache_savings', 'Cache saved', { num: true, fmt: usd }]])),
      UI.card('Savings by subagent', 'Routing = cost on the session’s main model − actual. Isolation = estimate (see README)', UI.table(d.by_agent, [
        ['agent_type', 'Agent'], ['models', 'Model', { fmt: v => v.join(', ') }], ['runs', 'Runs', { num: true }],
        ['calls', 'Calls', { num: true }], ['cost', 'Actual', { num: true, fmt: usd }],
        ['on_main_model', 'On main model', { num: true, fmt: usd }], ['routing_savings', 'Routing saved', { num: true, fmt: usd }],
        ['isolation_savings_est', 'Isolation saved (est.)', { num: true, fmt: usd }]], { empty: 'No subagent runs in this range.' })),
      UI.card('Wasted cache writes (estimate)', `Cache written but not read by a later call in the same thread before its TTL ran out. ` +
        `Premium = billed write cost minus the same tokens at the plain input rate. Reads by other threads are not seen, so this leans high` +
        (d.cache_waste.pending_tokens ? `; ${UI.fmt(d.cache_waste.pending_tokens)} tokens are still inside their TTL and not counted.` : '.'),
        UI.table(d.cache_waste.threads, [
          ['session_id', 'Session', { fmt: UI.short }], ['thread', 'Thread'], ['project', 'Project'],
          ['calls', 'Calls', { num: true }], ['written_tokens', 'Written', { num: true }], ['wasted_tokens', 'Unread', { num: true }],
          ['wasted_pct', 'Unread %', { num: true, fmt: UI.pct }], ['last_call_tokens', 'From last call', { num: true }],
          ['cost', 'Cost', { num: true, fmt: usd }], ['premium', 'Premium', { num: true, fmt: usd }]],
          { empty: 'No unread cache writes in this range.' })),
      UI.tiles([
        ['Rebuilt after breaks (est.)', usd(g.rebuild_cost_est), `${UI.fmt(g.rebuilt_tokens)} tokens rewritten after ` +
          `${UI.fmt(g.rebuilds)} of ${UI.fmt(g.gaps_over_ttl)} breaks longer than the cache TTL · cost above a cache read`],
        ['1h cache vs 5m (est.)', g.net_1h_saves_est == null ? '–' : (g.net_1h_saves_est >= 0 ? 'saves ' : 'costs ') +
          usd(Math.abs(g.net_1h_saves_est)), `5m-only ${usd(g.cache_cost_5m_est)} vs 1h-only ${usd(g.cache_cost_1h_est)} ` +
          `(cache reads + writes) · ${UI.pct(g.share_1h_pct)} of your writes are 1h now`],
        ['1h premium vs rebuilds avoided (est.)', `${usd(g.premium_1h_est)} / ${usd(g.avoided_by_1h_est)}`,
          'extra paid for 1h writes / rewrites that 5–60 min breaks would have needed on a 5m cache'],
      ]),
      UI.card('Breaks between calls (estimate)', 'Time between consecutive calls in a thread. Carried = earlier context the ' +
        'next call sent again; rebuilt = the part written again because the break outlived the cache TTL', UI.table(g.buckets, [
          ['bucket', 'Break'], ['gaps', 'Breaks', { num: true }], ['carried_tokens', 'Carried', { num: true }],
          ['rebuilt_tokens', 'Rebuilt', { num: true }], ['rebuild_cost', 'Rebuild cost', { num: true, fmt: usd }]]), 'w6'),
      UI.card('Costliest breaks (estimate)', 'Rebuild cost = rebuilt tokens × (cache write − cache read rate)', UI.table(g.events, [
        ['ts', 'When', { fmt: UI.ago }], ['session_id', 'Session', { fmt: UI.short }], ['thread', 'Thread'],
        ['project', 'Project'], ['gap_s', 'Break', { num: true, fmt: v => v >= 3600 ? (v / 3600).toFixed(1) + ' h' : Math.round(v / 60) + ' min' }],
        ['ttl', 'TTL'], ['rebuilt_tokens', 'Rebuilt', { num: true }], ['cost', 'Cost', { num: true, fmt: usd }]],
        { empty: 'No break in this range outlived the cache TTL.' }), 'w6'),
      UI.card('Sessions', 'claude-mem = its observer calls for the session + estimated cost of the context it injected (the latter is already inside Cost)', UI.table(d.sessions, [
        ['last_ts', 'Last call', { fmt: UI.ago }], ['session_id', 'Session', { fmt: UI.short }], ['project', 'Project'],
        ['calls', 'Calls', { num: true }], ['cost', 'Cost', { num: true, fmt: usd }],
        ['cache_savings', 'Cache saved', { num: true, fmt: usd }], ['routing_savings', 'Routing saved', { num: true, fmt: usd }],
        ['isolation_savings', 'Isolation (est.)', { num: true, fmt: usd }],
        ['claude_mem', 'claude-mem (est.)', { num: true, fmt: usd }]])),
      UI.card('Reconciliation with Claude Code’s own cost',
        `All time, per thread. Claude Code reported ${usd(rt.reported_usd)}; transcripts account for ${usd(rt.computed_usd)}. ` +
        `The ${usd(rt.not_in_transcript_usd)} difference is side calls that leave no assistant line (compaction summaries, away recaps, title generation).`,
        UI.table(d.reconciliation, [
          ['session_id', 'Session', { fmt: UI.short }], ['thread', 'Thread'], ['project', 'Project'],
          ['reported_usd', 'Claude Code reported', { num: true, fmt: usd }], ['computed_usd', 'From transcript', { num: true, fmt: usd }],
          ['not_in_transcript_usd', 'Not in transcript', { num: true, fmt: usd }],
          ['delta_pct', 'Δ', { num: true, fmt: v => v == null ? '–' : v.toFixed(1) + '%' }]],
          { empty: 'No cost-state records yet (Claude Code writes them as a session runs).' })),
    ];
  },
});
