// Renderer for collectors/sessions.py
let selectedSession = null;
registerTab('sessions', {
  params: () => ({ sel: selectedSession }),
  render(d, UI) {
    const s = d.summary, usd = UI.usd, det = d.detail;
    const pick = sid => { selectedSession = sid; UI.rerender(); };
    const promptCell = (v, r) => UI.el('span', { title: v }, (r.kind && r.kind !== 'human' ? `[${r.kind}] ` : '') + (v.length > 140 ? v.slice(0, 140) + '…' : v));
    const clip = (v, n) => !v ? '–' : v.length > n ? v.slice(0, n) + '…' : v, top = d.top_prompts[0];
    const dur = v => v == null ? '–' : v < 90 ? v + 's' : v < 5400 ? Math.round(v / 60) + 'm' : (v / 3600).toFixed(1) + 'h';
    const out = [
      UI.hero({
        key: 'prompt', label: 'Average cost per prompt', value: s.avg_prompt_cost || 0, fmt: usd,
        say: UI.say([UI.fmt(s.prompts)], ' prompts over ', [UI.fmt(s.sessions)], ` sessions cost `, [usd(s.cost)],
          ` in ${UI.rangeText()}.`, s.median_prompt_cost != null ? [' Half cost less than ', [usd(s.median_prompt_cost)]] : null,
          top ? ['; the priciest, “', clip(top.text, 60), '”, cost ', [usd(top.cost)], '.'] : s.median_prompt_cost != null ? '.' : null),
        side: [UI.el('div', { class: 'cap' }, 'Most expensive prompts, including the subagents each one started'),
          UI.hbars(d.top_prompts.slice(0, 6).map(p => ({ label: clip(p.text, 48), value: p.cost,
            tip: `${p.text}\n${usd(p.cost)} · ${p.calls} calls · ${UI.time(p.ts)}` })), { fmtV: usd })],
      }),
      UI.tiles([
        ['Sessions', UI.fmt(s.sessions), `${usd(s.cost)} in this range`],
        ['Prompts', UI.fmt(s.prompts), 'turns started by you or a notification'],
        ['Median prompt', usd(s.median_prompt_cost), `average ${usd(s.avg_prompt_cost)}`],
        ['Most expensive prompt', usd(s.max_prompt_cost), 'including the subagents it spawned'],
      ]),
      UI.card('Most expensive prompts', 'Every call of the turn (main thread + subagents it spawned). Click a row to open its session', UI.table(d.top_prompts, [
        ['ts', 'When', { fmt: UI.time }], ['text', 'Prompt', { fmt: promptCell, wrap: true }],
        ['title', 'Session', { fmt: (v, r) => v || UI.short(r.session_id) }],
        ['calls', 'Calls', { num: true }], ['subagent_calls', 'In subagents', { num: true }],
        ['errors', 'Tool errors', { num: true }], ['duration_s', 'Took', { num: true, fmt: dur }],
        ['cost', 'Cost', { num: true, fmt: usd }], ['share_pct', '% of session', { num: true, fmt: UI.pct }]],
        { onRow: r => pick(r.session_id), selected: r => r.session_id === d.selected })),
      UI.card('Sessions', 'Click a row to drill down', UI.table(d.sessions, [
        ['last_ts', 'Last call', { fmt: UI.ago }], ['title', 'Title', { fmt: (v, r) => v || UI.short(r.session_id), wrap: true }],
        ['project', 'Project'], ['prompts', 'Prompts', { num: true }], ['calls', 'Calls', { num: true }],
        ['subagent_runs', 'Subagents', { num: true }], ['errors', 'Tool errors', { num: true }],
        ['compactions', 'Compactions', { num: true }], ['cost', 'Cost', { num: true, fmt: usd }],
        ['subagent_cost', 'In subagents', { num: true, fmt: usd }]],
        { onRow: r => pick(r.session_id), selected: r => r.session_id === d.selected })),
    ];
    if (!det) return out;
    const m = det.meta || {};
    const series = [['main', 'Main thread', 'var(--series-1)'], ['subagent', 'Subagents', 'var(--series-3)']];
    const KIND = { prompt: 'var(--series-1)', subagent: 'var(--series-3)', compaction: 'var(--warning)', 'tool error': 'var(--critical)' };
    out.push(
      UI.el('div', { class: 'card', style: 'padding: 10px 16px' }, UI.el('h2', {}, m.title || `Session ${UI.short(m.session_id)}`),
        UI.el('p', { class: 'sub', style: 'margin:0' }, `${m.project || ''} · ${UI.short(m.session_id)} · ${UI.time(m.first_ts)} → ${UI.time(m.last_ts)} · ` +
          `${UI.fmt(m.prompts)} prompts · ${UI.fmt(m.calls)} calls · ${UI.fmt(m.subagent_runs)} subagent runs · ${UI.fmt(m.errors)} tool errors · ` +
          `${UI.fmt(m.compactions)} compactions · ${usd(m.cost)}`)),
      UI.card('Cost per prompt', 'Main thread vs subagents, in prompt order', [UI.legend(series),
        UI.stacked(det.chart, series, { vfmt: usd, xfmt: n => n ? '#' + n : 'pre' })]),
      UI.card('Prompts in this session', null, UI.table(det.prompts, [
        ['n', '#', { num: true }], ['ts', 'When', { fmt: UI.time }], ['text', 'Prompt', { fmt: promptCell, wrap: true }],
        ['calls', 'Calls', { num: true }], ['tools', 'Tools', { num: true }], ['errors', 'Errors', { num: true }],
        ['agents', 'Subagents', { fmt: v => v.join(', ') || '–' }], ['duration_s', 'Took', { num: true, fmt: dur }],
        ['main_cost', 'Main', { num: true, fmt: usd }], ['subagent_cost', 'Subagents', { num: true, fmt: usd }],
        ['cost', 'Total', { num: true, fmt: usd }]]), 'w8'),
      UI.card('Subagent runs', null, UI.table(det.subagents, [
        ['prompt_n', 'Prompt', { num: true, fmt: v => v ? '#' + v : '–' }], ['agent_type', 'Agent'],
        ['description', 'Task', { fmt: v => UI.el('span', { title: v || '' }, !v ? '–' : v.length > 40 ? v.slice(0, 40) + '…' : v) }], ['models', 'Model', { fmt: v => v.join(', ') }],
        ['calls', 'Calls', { num: true }], ['duration_s', 'Took', { num: true, fmt: dur }], ['cost', 'Cost', { num: true, fmt: usd }]],
        { empty: 'No subagents in this session.' }), 'w4'),
      UI.card('Timeline', 'Prompts, subagent launches, compactions and tool errors, oldest first' +
        (det.events_truncated ? ` (${det.events_truncated} older events not shown)` : ''), UI.table(det.events, [
        ['ts', 'When', { fmt: UI.time }],
        ['kind', 'Event', { fmt: v => UI.el('span', { class: 'badge' }, UI.el('i', { style: `background:${KIND[v] || 'var(--neutral)'}` }), v) }],
        ['thread', 'Thread'], ['detail', 'Detail', { fmt: v => v.length > 220 ? v.slice(0, 220) + '…' : v, wrap: true }],
        ['cost', 'Cost', { num: true, fmt: usd }]])),
    );
    return out;
  },
});
