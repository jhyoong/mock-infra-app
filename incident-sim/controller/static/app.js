// Draws the rack once, then keeps it in step with GET /api/status.
const WORDS = { healthy: 'Healthy', degraded: 'Degraded', impacted: 'Impacted', down: 'Down' };
const rack = document.getElementById('rack');
const log = document.getElementById('log');
const alertBox = document.getElementById('alert');
const find = (name, part) => rack.querySelector(`[data-name="${name}"] [data-part="${part}"]`);

function appHtml(name, app, apps) {
  const uses = app.depends_on.length ? `, uses ${app.depends_on.map(d => apps[d].label).join(', ')}` : '';
  return `<article class="app" data-name="${name}" data-status>
    <div>
      <h3>${app.label}<small>${app.role}, port ${app.port}${uses}</small></h3>
      <p class="state"><span class="led"></span><span data-part="word"></span></p>
      <p class="why" data-part="reason"></p>
      <button class="key" data-part="power"></button>
    </div>
    <div class="faders">
      <label>Delay<output data-part="latency_ms-text"></output>
        <input type="range" min="0" max="5000" step="250" data-part="latency_ms"></label>
      <label>Errors<output data-part="error_rate-text"></output>
        <input type="range" min="0" max="100" step="5" data-part="error_rate"></label>
    </div>
  </article>`;
}

function vmHtml(name, vm, apps) {
  return `<section class="unit" aria-label="${vm.label}">
    <div class="vm" data-name="${name}" data-status>
      <h2>${vm.label}</h2>
      <p class="state"><span class="led"></span><span data-part="word"></span></p>
      <div class="row">
        <button class="rocker" data-part="power"></button>
        <button class="key" data-part="freeze"></button>
      </div>
    </div>
    <div class="slots">${vm.apps.map(app => appHtml(app, apps[app], apps)).join('')}</div>
  </section>`;
}

function setButton(button, verb, path, label, enabled = true) {
  button.textContent = verb;
  button.setAttribute('aria-label', `${verb} ${label}`);
  button.dataset.do = `${path}/${verb.toLowerCase()}`;
  button.disabled = !enabled || 'busy' in button.dataset;
}

const faderText = (part, value) => part === 'latency_ms' ? `${value} ms` : `${value}%`;

function showStatus({ vms, apps }) {
  if (!rack.querySelector('[data-name]')) {
    rack.insertAdjacentHTML('beforeend', Object.entries(vms).map(([name, vm]) => vmHtml(name, vm, apps)).join(''));
  }
  for (const [name, vm] of Object.entries(vms)) {
    rack.querySelector(`[data-name="${name}"]`).dataset.status = vm.status;
    find(name, 'word').textContent = vm.state === 'frozen' ? 'Frozen' : WORDS[vm.status];
    const power = find(name, 'power');
    power.dataset.on = vm.state !== 'stopped';
    setButton(power, vm.state === 'stopped' ? 'Start' : 'Stop', `vms/${name}`, vm.label);
    setButton(find(name, 'freeze'), vm.state === 'frozen' ? 'Unfreeze' : 'Freeze', `vms/${name}`, vm.label, vm.state !== 'stopped');
  }
  for (const [name, app] of Object.entries(apps)) {
    rack.querySelector(`[data-name="${name}"]`).dataset.status = app.status;
    find(name, 'word').textContent = WORDS[app.status];
    find(name, 'reason').textContent = app.reason;
    const vmUp = vms[app.vm].state === 'running';
    setButton(find(name, 'power'), app.running ? 'Stop' : 'Start', `apps/${name}`, app.label, vmUp);
    for (const part of ['latency_ms', 'error_rate']) {
      const fader = find(name, part);
      fader.disabled = !app.running;
      if ('busy' in fader.dataset) continue; // being dragged, or its change is on the way
      fader.value = app[part];
      find(name, `${part}-text`).textContent = faderText(part, app[part]);
    }
  }
}

function showEvents(events) {
  if (!events.length) {
    log.innerHTML = '<li>No changes yet. Stop, freeze or degrade something to see it here.</li>';
    return;
  }
  log.replaceChildren(...events.slice(0, 40).map(event => {
    const li = document.createElement('li');
    li.dataset.kind = event.kind;
    if (event.status) li.dataset.status = event.status;
    const time = document.createElement('time');
    time.textContent = new Date(event.time).toLocaleTimeString('en-GB');
    const text = document.createElement('span');
    text.textContent = event.text;
    li.append(time, text);
    return li;
  }));
}

function showError(message) {
  alertBox.textContent = message;
  alertBox.hidden = !message;
}

async function refresh() {
  const [status, events] = await Promise.all(['status', 'events'].map(async path => {
    const response = await fetch(`/api/${path}`);
    if (!response.ok) throw new Error(`Controller answered ${response.status}`);
    return response.json();
  }));
  showStatus(status);
  showEvents(events);
}

async function send(control, path, body) {
  control.dataset.busy = '';
  if (control.tagName === 'BUTTON') control.disabled = true;
  showError('');
  try {
    const response = await fetch(`/api/${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: body && JSON.stringify(body),
    });
    if (!response.ok) showError((await response.json()).detail);
  } catch {
    showError('The controller is not responding');
  }
  delete control.dataset.busy;
  control.disabled = false;
  await refresh().catch(() => {});
}

document.addEventListener('click', event => {
  const button = event.target.closest('button[data-do]');
  if (button) send(button, button.dataset.do);
});
document.addEventListener('input', event => {
  const { part } = event.target.dataset;
  event.target.dataset.busy = '';
  event.target.previousElementSibling.textContent = faderText(part, event.target.value);
});
document.addEventListener('change', event => {
  const app = event.target.closest('[data-name]').dataset.name;
  send(event.target, `apps/${app}/degrade`, { [event.target.dataset.part]: +event.target.value });
});

const UNREACHABLE = 'Cannot reach the controller. Retrying.';
async function keepRefreshing() {
  try {
    await refresh();
    if (alertBox.textContent === UNREACHABLE) showError('');
  } catch {
    showError(UNREACHABLE);
  }
  setTimeout(keepRefreshing, 1000);
}
keepRefreshing();
