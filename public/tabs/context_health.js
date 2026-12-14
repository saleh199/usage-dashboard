// Renderer for collectors/context_health.py
let selectedThread = null;
registerTab('context_health', {
  params: () => ({ thread: selectedThread }),
  render(d, UI) {
    const sel = d.threads.find(t => t.thread === d.selected) || {};
    const series = [['context', 'Context (prompt) tokens', 'var(--series-1)'], ['cache_read', 'Cache read', 'var(--series-3)'],
                    ['uncached', 'Uncached (input + cache write)', 'var(--series-2)']];
    return [
      UI.tiles([
        ['Threads', UI.fmt(d.totals.threads), 'main sessions + subagent runs'],
        ['Cache busts', UI.fmt(d.totals.busts), 'cached prefix lost mid-thread'],
        [`Spikes >${UI.fmt(d.spike_threshold)}`, UI.fmt(d.totals.spikes), 'calls with large uncached input'],
        ['Selected peak', UI.fmt(sel.peak_context), `${sel.agent_type || ''} ${UI.short(sel.session_id)}`],
      ]),
      UI.card('Context growth per API call', `Thread ${sel.agent_type || '–'} · ${UI.short(sel.session_id)} · ${sel.project || ''}. Dots: red = cache bust, orange = uncached spike`,
        [UI.legend(series), UI.lines(d.curve, series, {
          marks: p => p.bust ? 'var(--critical)' : p.spike ? 'var(--serious)' : null,
          tipFor: p => `call ${p.i} · ${UI.time(p.ts)} · ${p.model}\ncontext: ${UI.fmt(p.context)}\ncache read: ${UI.fmt(p.cache_read)}\nuncached: ${UI.fmt(p.uncached)}\noutput: ${UI.fmt(p.output)}` +
            (p.tools.length ? `\ntools: ${p.tools.join(', ')}` : '') + (p.bust ? '\n⚠ cache bust' : '') + (p.spike ? '\n⚠ uncached spike' : '') })]),
      UI.card('Threads', 'Click a row to plot it', UI.table(d.threads, [
        ['last_ts', 'Last call', { fmt: UI.ago }], ['agent_type', 'Thread'], ['session_id', 'Session', { fmt: UI.short }],
        ['project', 'Project'], ['calls', 'Calls', { num: true }], ['peak_context', 'Peak ctx', { num: true }],
        ['last_context', 'Last ctx', { num: true }], ['uncached_total', 'Uncached Σ', { num: true }],
        ['busts', 'Busts', { num: true }], ['spikes', 'Spikes', { num: true }]],
        { onRow: r => { selectedThread = r.thread; UI.rerender(); }, selected: r => r.thread === d.selected })),
    ];
  },
});
