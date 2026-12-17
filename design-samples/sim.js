/* Throwaway fake backend shared by the design samples. Mirrors topology.yaml and the controller API. */
const Sim = (() => {
  const vms = { 'vm-1': ['app-a'], 'vm-2': ['app-b'], 'vm-3': ['app-c'] };
  const apps = {
    'app-a': { label: 'App A', role: 'Web app', port: 8001, deps: ['app-b'] },
    'app-b': { label: 'App B', role: 'Shared API', port: 8002, deps: [] },
    'app-c': { label: 'App C', role: 'Business app', port: 8003, deps: ['app-b'] },
  };
  const scenarios = {
    'shared-api-outage': { label: 'Shared API outage', steps: [['stop', 'app-b']] },
    'vm-2-failure': { label: 'VM 2 failure', steps: [['stop', 'vm-2']] },
    'slow-shared-api': { label: 'Slow shared API', steps: [['degrade', 'app-b', { latency: 2000 }]] },
  };
  const WORD = { healthy: 'Healthy', degraded: 'Degraded', impacted: 'Impacted', down: 'Down' };
  const names = Object.keys(vms).flatMap(v => [v, ...vms[v]]);
  const isVm = n => n in vms;
  const label = n => isVm(n) ? n.replace('vm-', 'VM ') : apps[n].label;
  const hostOf = a => Object.keys(vms).find(v => vms[v].includes(a));

  const power = {}, proc = {};                       // what is really going on
  Object.keys(vms).forEach(v => power[v] = 'on');
  Object.keys(apps).forEach(a => proc[a] = { running: true, latency: 0, errors: 0 });
  const t0 = Date.now() - 180000;
  const seen = {}, history = {}, events = [], subs = []; // what the health checker has noticed
  names.forEach(n => { seen[n] = { status: 'healthy', reason: '' }; history[n] = [{ t: t0, status: 'healthy' }]; });

  function evaluate(n) {
    if (isVm(n)) return power[n] === 'on' ? { status: 'healthy', reason: 'Answering heartbeats' }
      : power[n] === 'off' ? { status: 'down', reason: 'Powered off' } : { status: 'down', reason: 'Frozen, not responding' };
    const p = proc[n], h = hostOf(n);
    if (power[h] !== 'on') return { status: 'down', reason: `${label(h)} is ${power[h] === 'off' ? 'powered off' : 'frozen'}` };
    if (!p.running) return { status: 'down', reason: 'Process stopped' };
    const up = apps[n].deps.map(d => [d, evaluate(d).status]);
    const bad = up.find(([, s]) => s === 'down' || s === 'impacted');
    if (bad) return { status: 'impacted', reason: `${label(bad[0])} is ${WORD[bad[1]].toLowerCase()}` };
    if (p.latency || p.errors) return { status: 'degraded', reason: [p.latency && `${p.latency} ms delay`, p.errors && `${p.errors}% errors`].filter(Boolean).join(', ') };
    const slow = up.find(([, s]) => s === 'degraded');
    if (slow) return { status: 'degraded', reason: `${label(slow[0])} is degraded` };
    return { status: 'healthy', reason: 'Responding normally' };
  }
  const notify = () => subs.forEach(f => f());
  const log = (kind, target, text, status) => { events.unshift({ t: Date.now(), kind, target, text, status }); events.length = Math.min(events.length, 100); };
  function check(list) {
    list.forEach(n => {
      const now = evaluate(n), was = seen[n];
      if (now.status !== was.status) {
        history[n].push({ t: Date.now(), status: now.status });
        log('change', n, `${label(n)} is ${now.status === 'healthy' ? 'healthy again' : WORD[now.status].toLowerCase()}`, now.status);
      }
      seen[n] = now;
    });
    notify();
  }
  // Hit targets are noticed at once, dependents a beat later, so people can watch it spread.
  function settle(hit) {
    const first = hit.flatMap(n => isVm(n) ? [n, ...vms[n]] : [n]);
    check(first);
    setTimeout(() => check(names), 1000);
  }
  const verbs = {
    stop(n) { if (isVm(n)) power[n] = 'off'; else proc[n].running = false; return `Stopped ${label(n)}`; },
    start(n) {
      if (isVm(n)) { power[n] = 'on'; vms[n].forEach(a => proc[a] = { running: true, latency: 0, errors: 0 }); }
      else proc[n].running = true;
      return `Started ${label(n)}`;
    },
    freeze(n) { power[n] = 'frozen'; return `Froze ${label(n)}`; },
    unfreeze(n) { power[n] = 'on'; return `Unfroze ${label(n)}`; },
    degrade(n, o) { Object.assign(proc[n], o); const p = proc[n]; return p.latency || p.errors ? `Degraded ${label(n)}: ${p.latency} ms delay, ${p.errors}% errors` : `Restored ${label(n)}`; },
  };
  function act(verb, n, o) { log('action', n, verbs[verb](n, o)); settle([n]); }
  function reset(quiet) {
    Object.keys(vms).forEach(v => power[v] = 'on');
    Object.keys(apps).forEach(a => proc[a] = { running: true, latency: 0, errors: 0 });
    if (!quiet) { log('action', null, 'Reset everything'); settle(names); }
  }
  function run(id) {
    reset(true);
    log('action', scenarios[id].steps[0][1], `Ran scenario: ${scenarios[id].label}`);
    scenarios[id].steps.forEach(([v, n, o]) => verbs[v](n, o));
    settle(scenarios[id].steps.map(s => s[1]));
  }
  function summary() {
    const by = s => names.filter(n => seen[n].status === s);
    const list = a => a.map(label).join(', ').replace(/, ([^,]*)$/, ' and $1');
    const say = (a, w) => a.length ? `${list(a)} ${a.length > 1 ? 'are' : 'is'} ${w}.` : '';
    const out = [say(by('down'), 'down'), say(by('impacted'), 'impacted'), say(by('degraded'), 'degraded')].filter(Boolean);
    return out.length ? out : ['Everything is healthy.'];
  }

  /* DOM glue: markup declares what it shows or does, this keeps it in sync.
     data-of=NAME        gets data-status
     data-word / data-reason=NAME   text
     data-power / data-freeze=NAME  toggle buttons
     data-latency / data-errors=APP range or select
     data-run=ID, data-reset        buttons */
  const all = (k, f) => document.querySelectorAll(`[data-${k}]`).forEach(e => f(e, e.dataset[k]));
  const put = (e, t) => { if (e.textContent !== t) e.textContent = t; };
  function sync() {
    all('of', (e, n) => e.dataset.status = seen[n].status);
    all('word', (e, n) => put(e, isVm(n) && power[n] === 'frozen' ? 'Frozen' : WORD[seen[n].status]));
    all('reason', (e, n) => put(e, seen[n].reason || 'Responding normally'));
    all('power', (e, n) => {
      const on = isVm(n) ? power[n] !== 'off' : proc[n].running;
      put(e.querySelector('[data-label]') || e, on ? 'Stop' : 'Start');
      e.setAttribute('aria-label', `${on ? 'Stop' : 'Start'} ${label(n)}`); e.dataset.on = on;
      e.disabled = !isVm(n) && power[hostOf(n)] !== 'on';
    });
    all('freeze', (e, n) => { const fz = power[n] === 'frozen'; put(e, fz ? 'Unfreeze' : 'Freeze'); e.setAttribute('aria-label', `${fz ? 'Unfreeze' : 'Freeze'} ${label(n)}`); e.disabled = power[n] === 'off'; });
    for (const k of ['latency', 'errors']) {
      all(k, (e, n) => { if (document.activeElement !== e || +e.value !== proc[n][k]) e.value = proc[n][k]; e.disabled = !proc[n].running || power[hostOf(n)] !== 'on'; });
      all(k + 'Text'.toLowerCase(), (e, n) => put(e, k === 'latency' ? `${proc[n].latency} ms` : `${proc[n].errors}%`));
    }
  }
  document.addEventListener('click', ev => {
    const b = ev.target.closest('button'); if (!b) return; const d = b.dataset;
    if (d.power) act(d.on === 'true' ? 'stop' : 'start', d.power);
    else if (d.freeze) act(power[d.freeze] === 'frozen' ? 'unfreeze' : 'freeze', d.freeze);
    else if (d.run) run(d.run);
    else if ('reset' in d) reset();
  });
  document.addEventListener('change', ev => {
    const d = ev.target.dataset, v = +ev.target.value;
    if (d.latency) act('degrade', d.latency, { latency: v });
    if (d.errors) act('degrade', d.errors, { errors: v });
  });
  const time = t => new Date(t).toLocaleTimeString('en-GB');
  function renderLog(el, max = 40) {
    el.replaceChildren(...(events.length ? events.slice(0, max).map(e => {
      const li = document.createElement('li'); li.dataset.kind = e.kind; if (e.status) li.dataset.status = e.status;
      const tm = document.createElement('time'); tm.textContent = time(e.t);
      const sp = document.createElement('span'); sp.textContent = e.text; li.append(tm, sp); return li;
    }) : [Object.assign(document.createElement('li'), { className: 'empty', textContent: 'No changes yet. Stop, freeze or degrade something to see it here.' })]));
  }
  function start(fn) {
    subs.push(sync, fn); notify();
    const s = new URLSearchParams(location.search).get('scenario'); if (scenarios[s]) setTimeout(() => run(s), 300);
    // Sample switcher: not part of any design.
    const nav = document.createElement('nav'); nav.className = 'switcher'; nav.setAttribute('aria-label', 'Design samples');
    nav.innerHTML = [['index.html', 'All samples'], ['rack.html', 'Rack'], ['map.html', 'Map'], ['timeline.html', 'Timeline']]
      .map(([h, t]) => `<a href="${h}"${location.pathname.endsWith(h) ? ' aria-current="page"' : ''}>${t}</a>`).join('');
    document.body.append(nav);
  }
  return { refresh: notify, vms, apps, scenarios, names, isVm, label, hostOf, seen, history, events, summary, start, renderLog, WORD };
})();
