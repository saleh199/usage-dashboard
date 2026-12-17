// Renderer for collectors/advisor.py
registerTab('advisor', {
  render(d, UI) {
    const s = d.summary, step = d.timeline.bucket_s, unit = step === 3600 ? 'hour' : 'day';
    const top = d.sessions.reduce((a, r) => (r.share_pct || 0) > (a?.share_pct || 0) ? r : a, null);
    const tone = d.tones.share;
    const series = [['cost', 'Advisor cost', 'var(--series-1)']];
    return [
      UI.hero({
        key: 'advisor', label: 'Advisor cost', value: s.cost, fmt: UI.usd, tone,
        flag: tone === 'bad' ? 'heavy' : tone === 'watch' ? 'notable' : tone === 'good' ? 'small' : null,
        say: s.calls ? UI.say([UI.fmt(s.calls)], ` advisor call${s.calls > 1 ? 's' : ''} over ${UI.rangeText()}, `,
          [UI.usd(s.cost_per_call)], ' each on average and ', [UI.pct(s.share_pct)], ' of all cost. Each call re-sends about ',
          [UI.fmt(s.median_input_tokens)], s.cache_read_tokens ? ' tokens' : ' tokens uncached',
          top && top.share_pct ? ['; the busiest session spent ', [UI.pct(top.share_pct)], ' of its cost on advice.'] : '.')
          : UI.say(`No advisor calls over ${UI.rangeText()}`, s.enabled_sessions ? [', though it was enabled in ', [String(s.enabled_sessions)], ' session(s).'] : '.'),
        side: UI.spark(d.timeline.points.map(p => ({ v: p.cost, tip: `${UI.time(p.t)}: ${UI.usd(p.cost)} · ${p.calls} call(s)` }))),
      }),
      d.builtin && !d.builtin.available ? UI.card('Built-in advisor was turned off', 'Newest advisor record in any transcript, with no call since; filters do not apply',
        UI.say('Turned off at ', [UI.time(d.builtin.ts)], ' in session ', [UI.short(d.builtin.session_id)], ` (${d.builtin.project}). `,
          'The ', ['usage-saver:advisor'], ' subagent is separate and is not counted here.')) : null,
      UI.tiles([
        ['Calls', UI.fmt(s.calls), `${s.sessions} session(s) · ${s.unused_sessions} enabled but unused`],
        ['Cost per call', UI.usd(s.cost_per_call), `${UI.fmt(s.median_input_tokens)} input tokens (median)`],
        ['Median latency', s.median_latency_s == null ? '–' : s.median_latency_s + ' s', s.max_latency_s == null ? 'call → result' : `slowest ${s.max_latency_s} s`],
        ['Share of cost', UI.pct(s.share_pct), `of ${UI.usd(s.total_cost)} in range`, tone, tone === 'good' ? 'small' : null],
        s.errors || s.stale_unanswered ? ['Failed calls', String(s.errors + s.stale_unanswered), `${s.errors} error · ${s.stale_unanswered} without result`, d.tones.failed, 'failed'] : null,
        s.unpriced_calls ? ['Unpriced calls', String(s.unpriced_calls), 'advisor model missing from pricing.json', 'watch'] : null,
      ]),
      UI.card('Advisor cost over time', `Per ${unit} · API-equivalent, priced on the advisor's model`,
        [UI.legend(series), UI.stacked(d.timeline.points, series, { step, vfmt: UI.usd })], 'w8'),
      UI.card('Advisor model', 'Its tokens are a usage.iterations entry, not in the call’s top-level usage',
        UI.hbars(d.models.map(m => ({ label: m.model, value: m.cost, tip: `${m.model}: ${m.calls} call(s) · ${UI.usd(m.cost)}` })),
          { fmtV: UI.usd }), 'w4'),
      UI.card('Sessions using the advisor', 'Share = advisor cost ÷ everything the session cost (advisor included)', UI.table(d.sessions, [
        ['last_ts', 'Last call', { fmt: UI.time }], ['title', 'Session', { fmt: (v, r) => v || UI.short(r.session_id) }],
        ['project', 'Project'], ['calls', 'Calls', { num: true }], ['prompts', 'Prompts', { num: true }],
        ['input_tokens', 'Input', { num: true }], ['output_tokens', 'Output', { num: true }],
        ['cost', 'Advisor cost', { num: true, fmt: UI.usd }], ['cost_per_call', 'Per call', { num: true, fmt: UI.usd }],
        ['session_cost', 'Session cost', { num: true, fmt: UI.usd }], ['share_pct', 'Share', { num: true, fmt: UI.pct }]])),
      UI.card('Recent advisor calls', 'The advice is encrypted in the transcript, so only its size, cost and timing are shown', UI.table(d.recent, [
        ['ts', 'Time', { fmt: UI.time }], ['session_id', 'Session', { fmt: UI.short }], ['thread', 'Thread'],
        ['caller_model', 'Caller'], ['model', 'Advisor'], ['input_tokens', 'Input', { num: true }],
        ['cache_read', 'Cached', { num: true }], ['output_tokens', 'Output', { num: true }],
        ['cost', 'Cost', { num: true, fmt: UI.usd }], ['latency_s', 'Latency', { num: true, fmt: v => v == null ? '–' : v + ' s' }],
        ['status', 'Status']])),
      d.unused_sessions.length ? UI.card('Enabled, never called', 'Sessions with the advisor tool switched on but no calls in range', UI.table(d.unused_sessions, [
        ['ts', 'Enabled', { fmt: UI.time }], ['session_id', 'Session', { fmt: UI.short }], ['project', 'Project'], ['model', 'Advisor model']])) : null,
    ].filter(Boolean);
  },
});
