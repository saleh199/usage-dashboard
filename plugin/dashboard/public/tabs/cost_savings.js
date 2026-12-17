// Renderer for collectors/cost_savings.py
const prettyModel = id => id.replace(/^claude-/, '').replace(/-(\d+)-(\d+)$/, ' $1.$2').replace(/-(\d+)$/, ' $1')
  .replace(/^\w/, c => c.toUpperCase());
const familyOf = id => (id.match(/opus|sonnet|haiku|fable/) || ['other'])[0];

// Kept outside render(): every poll rebuilds the tab.
let priceBusy = false, priceMsg = '';

async function refreshPrices(UI) {
  priceBusy = true; priceMsg = 'Refreshing…'; UI.rerender();
  try {
    const res = await fetch('/api/pricing/refresh', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    const r = await res.json();
    if (!res.ok || r.error) throw new Error(r.error || res.statusText);
    const show = v => v === null || v === undefined ? 'none' : typeof v === 'number' ? '$' + v : JSON.stringify(v);
    const parts = r.changes.map(c => `${c.model} ${c.field} ${show(c.old)} → ${show(c.new)}`);
    if (r.changes.length) parts[0] = `${r.changes.length} changed: ${parts[0]}`;
    if (r.added.length) parts.push(`Added ${r.added.join(', ')}`);
    priceMsg = parts.join('; ') || 'Already up to date';
    if (r.unlisted.length) priceMsg += `. Kept, no longer listed: ${r.unlisted.join(', ')}`;
  } catch (e) {
    priceMsg = 'Refresh failed: ' + e.message;
  }
  priceBusy = false; UI.rerender();
}

registerTab('cost_savings', {
  render(d, UI) {
    const s = d.summary, usd = UI.usd;
    const famSeries = ['opus', 'sonnet', 'haiku', 'fable', 'other']
      .filter(f => d.timeline.points.some(p => p[f])).map(f => [f, f[0].toUpperCase() + f.slice(1), UI.FAMILY[f]]);
    const cm = d.claude_mem;
    if (d.timeline.points.some(p => p.claude_mem)) famSeries.push(['claude_mem', 'claude-mem observer', UI.FAMILY.claude_mem]);
    const actual = d.scenarios[0].cost || 0;
    const rt = d.reconciliation_totals, g = d.idle_gaps;
    const wouldBe = (s.cost || 0) + (s.cache_savings || 0) + (s.routing_savings || 0) + (s.isolation_savings_est || 0);
    const trend = UI.fillTime(d.timeline.points, d.timeline.bucket_s).map(p => {
      const v = famSeries.reduce((a, [k]) => a + (p[k] || 0), 0);
      return { v, tip: `${UI.time(p.t)}\n${usd(v)}` };
    });
    return [
      UI.el('div', { class: 'card', style: 'grid-column: span 12; padding: 8px 16px' },
        UI.el('span', { class: 'sub' }, `${d.pricing.billing}. Rates: `, UI.el('a', { href: d.pricing.source, target: '_blank',
          style: 'color: var(--series-1)' }, 'Claude API pricing'), ` (fetched ${d.pricing.fetched}) from ${d.pricing.file}.` +
          (s.unpriced_calls ? ` ${s.unpriced_calls} calls on unpriced models: ${Object.keys(s.unpriced_models).join(', ')}.` : '')), ' ',
        UI.el('button', { ...(priceBusy ? { disabled: '' } : {}), onclick: () => refreshPrices(UI) }, 'Refresh prices'),
        priceMsg ? UI.el('div', { class: 'sub' }, priceMsg) : null),
      UI.hero({
        key: 'cost', label: d.pricing.billing.startsWith('subscription') ? 'Cost · API-equivalent' : 'Cost', value: s.cost || 0, fmt: usd,
        say: UI.say(`Spent over ${UI.rangeText()} in `, [UI.fmt(s.calls)], ' calls. ',
          s.cache_savings_pct != null ? ['Prompt caching made it ', [UI.pct(s.cache_savings_pct) + ' cheaper'],
            '; without caching, subagent routing and context isolation it would have been ', [usd(wouldBe)], '.'] : null),
        side: [UI.spark(trend, { color: 'var(--series-1)' }),
          UI.sbar([
            { label: 'Actual cost', value: s.cost, color: 'var(--series-1)' },
            { label: 'Saved by caching', value: s.cache_savings, color: 'var(--series-2)', note: 'Every prompt token at the plain input rate, minus actual' },
            { label: 'Saved by routing', value: s.routing_savings, color: 'var(--series-7)', note: 'Subagents priced on the session’s main model, minus actual' },
            { label: 'Isolation (est.)', value: s.isolation_savings_est, color: 'var(--series-6)', note: 'Subagent output kept out of the main context (estimate)' },
          ], { fmt: usd, caption: `Where ${usd(wouldBe)} went: what you paid, and what each technique saved` })],
      }),
      UI.tiles([
        ['Cost per call', usd(s.cost_per_call), `main thread ${usd(s.main_cost)} · subagents ${usd(s.subagent_cost)}`],
        ['Subagent share', UI.pct(s.cost ? 100 * s.subagent_cost / s.cost : null), `${usd(s.subagent_cost)} of ${usd(s.cost)}`],
        ['claude-mem (est.)', usd(cm.total_est), `${UI.pct(cm.share_pct)} of cost · observer ${usd(cm.observer_cost)} ` +
          `(${UI.fmt(cm.observer_calls)} calls, ${cm.source}) + injected context ${usd(cm.injected_cost_est)} (est.)`],
        ['Wasted cache writes (est.)', usd(d.cache_waste.cost_est), `${UI.fmt(d.cache_waste.wasted_tokens)} tokens never read before expiry ` +
          `(${UI.pct(d.cache_waste.wasted_pct)} of writes) · ${usd(d.cache_waste.premium_est)} above plain input`,
          d.tones.waste === 'watch' ? 'watch' : null],
      ]),
      UI.tiles([
        ['Cache hit rate', UI.pct(d.cache_tokens.hit_rate_pct), 'share of prompt tokens read from the cache'],
        ['Cache read', UI.fmt(d.cache_tokens.read), 'tokens'],
        ['Cache written · 5m', UI.fmt(d.cache_tokens.write_5m), 'tokens'],
        ['Cache written · 1h', UI.fmt(d.cache_tokens.write_1h), 'tokens'],
        ['Uncached input', UI.fmt(d.cache_tokens.input), 'tokens sent at the plain input rate'],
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
      UI.card('Cache tokens by model', 'Hit rate = cache read ÷ (uncached input + cache writes + cache read)', UI.table(d.by_model, [
        ['model', 'Model', { fmt: prettyModel }], ['input_tokens', 'Uncached input', { num: true }],
        ['write_5m_tokens', 'Written 5m', { num: true }], ['write_1h_tokens', 'Written 1h', { num: true }],
        ['cache_read_tokens', 'Cache read', { num: true }], ['hit_rate_pct', 'Hit rate', { num: true, fmt: UI.pct }]])),
      UI.card('Savings by subagent', 'Routing = cost on the session’s main model − actual. Isolation = estimate (see docs/cost.md). Advisor calls made inside a run are extra, not part of Actual', UI.table(d.by_agent, [
        ['agent_type', 'Agent'], ['models', 'Model', { fmt: v => v.join(', ') }], ['runs', 'Runs', { num: true }],
        ['calls', 'Calls', { num: true }], ['cost', 'Actual', { num: true, fmt: usd }], ['advisor_cost', 'Advisor (extra)', { num: true, fmt: usd }],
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
          `${UI.fmt(g.rebuilds)} of ${UI.fmt(g.gaps_over_ttl)} breaks longer than the cache TTL · cost above a cache read`,
          g.rebuild_cost_est > 0 ? 'watch' : null],
        ['1h cache vs 5m (est.)', g.net_1h_saves_est == null ? '–' : (g.net_1h_saves_est >= 0 ? 'saves ' : 'costs ') +
          usd(Math.abs(g.net_1h_saves_est)), `5m-only ${usd(g.cache_cost_5m_est)} vs 1h-only ${usd(g.cache_cost_1h_est)} ` +
          `(cache reads + writes) · ${UI.pct(g.share_1h_pct)} of your writes are 1h now`,
          g.net_1h_saves_est == null ? null : g.net_1h_saves_est >= 0 ? 'good' : 'watch', g.net_1h_saves_est >= 0 ? 'pays off' : 'costs more'],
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
