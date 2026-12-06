const byId = id => document.getElementById(id);
const files = byId('files');
const status = byId('status');
const queue = byId('queue');
const progress = byId('progress');
const surfaces = [...document.querySelectorAll('.surface')];
const images = [byId('original'), byId('vector')];
const empty = [byId('original-empty'), byId('vector-empty')];
const jobs = [];
let active;
let working = false;
let scale = 1;
let offset = {x: 0, y: 0};
let drag;

function message(text, error = false) {
  status.hidden = !text;
  status.textContent = text;
  status.classList.toggle('error', error);
}
function transform() {
  const view = `translate(calc(-50% + ${offset.x}px), calc(-50% + ${offset.y}px))`;
  images.forEach(img => {
    img.style.width = `${scale * 100}%`;
    img.style.height = `${scale * 100}%`;
    img.style.transform = view;
  });
  byId('zoom').textContent = `${Math.round(scale * 100)}%`;
}
function reset() {
  scale = 1;
  offset = {x: 0, y: 0};
  transform();
}
function zoom(factor, point = {x: 0, y: 0}) {
  const next = Math.max(.25, Math.min(32, scale * factor));
  const ratio = next / scale;
  offset = {x: point.x + (offset.x - point.x) * ratio, y: point.y + (offset.y - point.y) * ratio};
  scale = next;
  transform();
}
function select(job, shouldReset = true) {
  active = job;
  jobs.forEach(item => item.button.setAttribute('aria-pressed', String(item === job)));
  const result = job.result;
  byId('selected-name').textContent = job.file.name;
  images[0].src = job.url;
  images[0].hidden = false;
  empty[0].hidden = true;
  empty[1].hidden = Boolean(result);
  empty[1].textContent = job.error || (job.started ? 'Tracing paths…' : 'Waiting to convert…');
  if (result) images[1].src = result.preview;
  else images[1].removeAttribute('src');
  images[1].hidden = !result;
  surfaces.forEach(surface => surface.classList.add('active'));
  byId('download').hidden = !result;
  byId('export-controls').hidden = !jobs.some(item => item.result);
  byId('metrics').textContent = result
    ? `${result.width} × ${result.height} px source · ${result.paths} editable paths · ${result.seconds} s`
    : 'Zoom and pan are synchronized.';
  if (shouldReset) reset();
}
async function responseError(response) {
  const body = await response.json().catch(() => null);
  return new Error(typeof body?.detail === 'string' ? body.detail : `Request failed (${response.status}).`);
}
async function drain() {
  if (working) return;
  working = true;
  for (const job of jobs) {
    if (job.started) continue;
    job.started = true;
    job.button.textContent = `${job.file.name} · Tracing…`;
    progress.hidden = false;
    progress.max = jobs.length;
    progress.value = jobs.indexOf(job);
    message(`Converting ${jobs.indexOf(job) + 1} of ${jobs.length}`);
    if (job === active) select(job, false);
    try {
      const endpoint = `api/convert?filename=${encodeURIComponent(job.file.name)}`;
      let response = await fetch(endpoint, {method: 'POST', body: job.file});
      for (let retry = 0; response.status === 429 && retry < 3; retry++) {
        await new Promise(resolve => setTimeout(resolve, 1800));
        response = await fetch(endpoint, {method: 'POST', body: job.file});
      }
      if (!response.ok) throw await responseError(response);
      job.result = await response.json();
      job.button.textContent = `${job.file.name} · Ready`;
    } catch (error) {
      job.error = error.message;
      job.button.textContent = `${job.file.name} · Failed`;
    }
    if (job === active) select(job, false);
    else byId('export-controls').hidden = !jobs.some(item => item.result);
  }
  working = false;
  progress.hidden = true;
  const passed = jobs.filter(job => job.result).length;
  const failed = jobs.length - passed;
  message(failed ? `${passed} ready · ${failed} failed. Select a failed image for details.` :
    `${passed} ${passed === 1 ? 'image' : 'images'} ready to download.`, Boolean(failed));
}
function add(incoming) {
  const selected = [...incoming];
  if (!selected.length) return;
  const room = 12 - jobs.length;
  if (selected.length > room) {
    message('This workspace holds 12 images. Reload the page to start a new batch.', true);
    return;
  }
  if (selected.some(file => !/\.(png|jpe?g|webp)$/i.test(file.name) || file.size > 12 * 1024 * 1024)) {
    message('Use PNG, JPG, JPEG or WebP files up to 12 MB each.', true);
    return;
  }
  for (const file of selected) {
    const job = {file, url: URL.createObjectURL(file), button: document.createElement('button')};
    job.button.type = 'button';
    job.button.className = 'job';
    job.button.setAttribute('aria-pressed', 'false');
    job.button.textContent = `${file.name} · Queued`;
    job.button.addEventListener('click', () => select(job));
    jobs.push(job);
    queue.append(job.button);
    if (!active) select(job);
  }
  queue.hidden = false;
  void drain();
}
function save(blob, name) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = name;
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}
async function download(button, operation, name) {
  button.disabled = true;
  try {
    const response = await operation();
    if (!response.ok) throw await responseError(response);
    save(await response.blob(), name);
  } catch (error) {
    message(error.message, true);
  } finally {
    button.disabled = false;
  }
}
for (const id of ['choose', 'header-upload']) byId(id).addEventListener('click', () => files.click());
files.addEventListener('change', () => { add(files.files); files.value = ''; });
const drop = byId('drop');
drop.addEventListener('dragover', event => { event.preventDefault(); drop.classList.add('drag'); });
drop.addEventListener('dragleave', event => { if (!drop.contains(event.relatedTarget)) drop.classList.remove('drag'); });
drop.addEventListener('drop', event => {
  event.preventDefault();
  drop.classList.remove('drag');
  add(event.dataTransfer.files);
});
byId('sample').addEventListener('click', async event => {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    const response = await fetch('assets/sample.png');
    if (!response.ok) throw await responseError(response);
    add([new File([await response.blob()], 'Alpine-Peak.png', {type: 'image/png'})]);
  } catch (error) {
    message(error.message, true);
  } finally {
    button.disabled = false;
  }
});
byId('download').addEventListener('click', event => {
  const item = active.result;
  const kind = byId('format').value;
  const extension = kind.startsWith('png') ? 'png' : kind;
  void download(event.currentTarget, () => fetch(`api/result/${item.token}/download/${kind}`), `${item.filename}.${extension}`);
});
byId('zip').addEventListener('click', event => {
  const tokens = jobs.filter(job => job.result).map(job => job.result.token);
  const body = JSON.stringify({tokens, format: byId('format').value});
  void download(event.currentTarget, () => fetch('api/batch', {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body,
  }), 'Contour-Studio.zip');
});
byId('minus').addEventListener('click', () => zoom(.8));
byId('plus').addEventListener('click', () => zoom(1.25));
byId('fit').addEventListener('click', reset);
surfaces.forEach(surface => {
  surface.addEventListener('wheel', event => {
    if (!active) return;
    event.preventDefault();
    const rect = surface.getBoundingClientRect();
    zoom(event.deltaY < 0 ? 1.15 : 1 / 1.15,
      {x: event.clientX - rect.x - rect.width / 2, y: event.clientY - rect.y - rect.height / 2});
  }, {passive: false});
  surface.addEventListener('pointerdown', event => {
    if (!active || event.button !== 0) return;
    surface.setPointerCapture(event.pointerId);
    drag = {id: event.pointerId, x: event.clientX - offset.x, y: event.clientY - offset.y};
    surface.classList.add('panning');
  });
  surface.addEventListener('pointermove', event => {
    if (drag?.id !== event.pointerId) return;
    offset = {x: event.clientX - drag.x, y: event.clientY - drag.y};
    transform();
  });
  surface.addEventListener('lostpointercapture', () => {
    drag = undefined;
    surface.classList.remove('panning');
  });
  surface.addEventListener('keydown', event => {
    const moves = {ArrowLeft: [-20, 0], ArrowRight: [20, 0], ArrowUp: [0, -20], ArrowDown: [0, 20]};
    if (Object.hasOwn(moves, event.key)) {
      event.preventDefault();
      const [x, y] = moves[event.key];
      offset = {x: offset.x + x, y: offset.y + y};
      transform();
    } else if (event.key === '+' || event.key === '-') {
      event.preventDefault();
      zoom(event.key === '+' ? 1.25 : .8);
    }
  });
});
