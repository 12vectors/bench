/* Settings → Installation. */
import { esc } from '../../lib/dom.js';
import { sline, sref } from './overview.js';

/* ── installation and configuration sources ───────────────────────────── */

const SOURCE_WORD = { environment: 'environment', 'local-file': 'local .env',
                      default: 'default' };

function settingsInstallation(page, part) {
  if (part === 'appearance') return settingsAppearance(page.appearance);
  const i = page.installation;
  const app = i.git.application, work = i.git.workState;
  // the provenance and restart rule most rows share is said once, and a
  // row says only where it differs
  const restarts = page.settings.filter(s => s.appliesAt === 'restart').length;
  const common = restarts * 2 >= page.settings.length ? 'restart' : 'fresh';
  const commonWhy = (page.settings.find(s => s.appliesAt === common) || {}).appliesWhy;
  const rows = page.settings.map(s => sline({
    label: s.key, labelCode: true, code: true,
    value: (s.value || '(empty)') + (s.redacted ? ' (redacted)' : ''),
    // plain text, not markup: sline escapes every one of these fields
    help: s.why + (s.source !== 'default' && s.default !== s.value
      ? ' · default ' + (s.default || '(empty)') : ''),
    title: s.how,
    chips: `<span class="sbadge ${s.locked ? 'bad' : 'dim'}" ` +
      `title="${esc(s.how)}">${esc(SOURCE_WORD[s.source] || s.source)}` +
      `${s.locked ? ' · locked' : ''}</span>` +
      (s.appliesAt !== common
        ? `<span class="sbadge" title="${esc(s.appliesWhy)}">` +
          `${s.appliesAt === 'fresh' ? 'no restart'
            : s.appliesAt === 'next-launch' ? 'next launch' : 'needs restart'}</span>` : ''),
    // the agent keys are edited in Settings → Agents (task 77)
    section: s.editableHere ? 'agents' : null, act: s.editableHere ? 'Edit in Agents' : '',
    aria: s.editableHere ? `edit ${s.key} in the Agents settings` : '',
    problems: s.running !== null
      ? ['the running board has ' + s.running + ' — the file has moved since it started']
      : [],
  })).join('');
  return `<section class="panel"><div class="phead">` +
    `<h2 class="s-ptitle">This installation</h2>` +
    `<span class="r">${esc(i.mode)}</span></div>` +
    (i.problems.length
      ? i.problems.map(p => `<p class="bad">${esc(p)}</p>`).join('') : '') +
    `<div class="skv">` +
    `<dt>build</dt><dd>${esc(i.version)}</dd>` +
    `<dt>source revision</dt><dd>` +
    (i.revisionKnown
      ? `<code>${esc(i.revision)}</code>` +
        (i.described ? `<span class="why">${esc(i.described)}</span>` : '')
      : `unknown<span class="why">${esc(i.revisionWhy)}</span>`) + `</dd>` +
    `<dt>mode</dt><dd>${esc(i.mode)}<span class="why">${esc(i.modeWhy)}` +
    `</span></dd>` +
    `<dt>application</dt><dd>base ${esc(app.base)} · remote ` +
    `${esc(app.remote || 'none')} · merges ` +
    `${app.mergeOnOrigin ? 'on origin' : 'locally'} · gh ` +
    `${app.ghAvailable ? 'available' : 'unavailable'}</dd>` +
    `<dt>work state</dt><dd>${work.repo
      ? `base ${esc(work.base)} · remote ${esc(work.remote || 'none')}`
      : 'no repository — the board will not commit here'}</dd>` +
    `<dt>sync</dt><dd>${i.sync.enabled ? 'on' : 'off'} · moves ` +
    `${i.sync.commitMoves ? 'commit themselves' : 'do not commit'}</dd>` +
    `</div>` +
    ((i.sync.status.notes || []).length
      ? (i.sync.status.notes || []).map(n =>
          `<p class="bad">${esc(n.summary || '')}</p>`).join('') : '') +
    `</section>` +
    settingsCallers(i.callers) +
    `<section class="panel"><div class="phead">` +
    `<h2 class="s-ptitle">Settings and their sources</h2>` +
    `<span class="r">read-only here</span></div>` +
    `<p class="snote">Each value comes from the process environment, else ` +
    `<code>manager/local/.env</code>, else its default; change it where it ` +
    `is set. Unless a row says otherwise, ${esc(commonWhy || '')}.</p>` + rows +
    sref('Why these are not edited on this page',
      `<p>${esc(page.editing.envIsReadOnly)}</p>`) + `</section>` +
    sref('Roots and repositories, with their paths',
      `<div class="skv">` + i.roots.map(r =>
        `<dt>${esc(r.name)}</dt><dd><code>${esc(r.path)}</code>` +
        `<span class="why">${esc(r.holds)}</span></dd>`).join('') +
      `<dt>application repo</dt><dd><code>${esc(app.repo)}</code>` +
      `<span class="why">${esc(app.what)}</span></dd>` +
      `<dt>work-state repo</dt><dd><code>${esc(work.repo || 'none')}</code>` +
      `<span class="why">${esc(work.what)}</span></dd></div>` +
      `<p>${esc(i.sync.what)}</p>`) +
    sref('What stays local, and what is shared',
      `<pre>${esc([
        ...i.localOnly.map(x => `local: ${x.what}\n  ${x.why}`),
        ...i.shared.map(x => `shared: ${x.what}\n  ${x.why}`)].join('\n\n'))}</pre>`) +
    sref('Operations this page does not perform',
      `<div class="skv">` + i.separateOperations.map(o =>
        `<dt>${esc(o.what)}</dt><dd>${esc(o.where)}</dd>`).join('') + `</div>`);
}

/* ── Settings → Appearance (task 211) ─────────────────────────────────── */

/* Organization branding, read only: what the board serves, what the files
   on disk say now (a preview — not a saved or active configuration), who
   owns them in git, and what to do to activate, reset or share a change.
   Every value comes from branding.py on the server; the preview's colours
   are the validated hex it derived, and logos are drawn with <img> from
   /brand/<revision>/, never as markup. Opening it writes and launches
   nothing. */
const MODE_NAME = { light: 'Daylight', dark: 'Night' };
const PREVIEW_GROUND = {
  light: { canvas: '#eaf3f4', surface: '#ffffff', text: '#12323b', muted: '#4d6e77',
           border: '#c5d7db', running: '#0d6e8c', settled: '#5f7f33',
           attention: '#82510a', alarm: '#b1543a' },
  dark: { canvas: '#112329', surface: '#162c33', text: '#e9f3f3', muted: '#95afb4',
          border: '#264349', running: '#56c2d8', settled: '#a6c96f',
          attention: '#e5b866', alarm: '#e08a63' },
};
const HEX = /^#[0-9a-f]{6}$/i;
const hex = (v, fallback) => (HEX.test(v || '') ? v : fallback);

function brandPreview(reading, mode, urls, defaults) {
  const g = PREVIEW_GROUND[mode];
  const p = (reading.palette || {})[mode] || {};
  const action = hex(p.action, defaults.action[mode]);
  const ink = hex(p.onAction, mode === 'light' ? '#ffffff' : '#0a161b');
  const canvas = reading.tint && reading.tint[mode] && reading.tint[mode].ok
    ? hex(reading.tint[mode].canvas, g.canvas) : g.canvas;
  const dark = urls.dark, light = urls.light;
  const logo = !reading.active ? `<b style="color:${g.text}">bench</b>`
    : (mode === 'dark' && dark)
      ? `<img class="bp-logo" src="${esc(dark)}" alt="${esc(reading.label || '')}">`
      : light
        ? `<img class="bp-logo${mode === 'dark' ? ' bp-plated' : ''}" src="${esc(light)}" ` +
          `alt="${esc(reading.label || '')}">`
        : `<b style="color:${g.text}">${esc(reading.name || '')}</b>`;
  const state = (word, color) =>
    `<span class="bp-state" style="color:${color};border-color:${color}">${esc(word)}</span>`;
  return `<figure class="bp" aria-label="${MODE_NAME[mode]} preview">` +
    `<div class="bp-head" style="background:${canvas};border-color:${g.border};color:${g.text}">` +
    logo + (reading.active ? `<span style="color:${g.muted};font-size:11px">on <b>bench</b></span>` : '') +
    `<span class="bp-nav" style="color:${g.muted}">Board · Brain · Orchestrator · Settings</span></div>` +
    `<div class="bp-body" style="background:${g.surface};color:${g.text};border-color:${g.border}">` +
    `<p>A <span style="color:${action};text-decoration:underline">link</span>, ` +
    `<span class="bp-btn" style="background:${action};color:${ink}">Primary action</span> ` +
    `<span class="bp-focus" style="outline:2px solid ${action};outline-offset:2px;color:${g.text}">focused</span> ` +
    `<span style="background:${action};color:${ink}">selected text</span></p>` +
    `<p class="bp-states">Status stays Bench's, in words: ` +
    state('Agent working', g.running) + state('Passed', g.settled) +
    state('Needs attention', g.attention) + state('Check failed', g.alarm) +
    `</p></div><figcaption>${MODE_NAME[mode]}${p.adjusted
      ? ` — colour adjusted: ${esc(p.adjustment)}` : ''}</figcaption></figure>`;
}

function contrastRows(reading) {
  if (!reading.palette) return '';
  return ['light', 'dark'].map(mode => {
    const p = reading.palette[mode];
    return `<h3 class="s-ptitle">${MODE_NAME[mode]} contrast</h3><div class="skv">` +
      p.checks.map(c => `<dt>${esc(c.pair)}</dt><dd>` +
        `<span class="sbadge ${c.ok ? 'ok' : 'bad'}">${c.ok ? 'meets' : 'fails'}</span> ` +
        `${esc(String(c.ratio))}:1 (needs ${esc(String(c.needs))}:1)</dd>`).join('') +
      `<dt>tokens</dt><dd><code>action ${esc(p.action)} · ink ${esc(p.onAction)} · ` +
      `hover ${esc(p.hover)}</code></dd></div>`;
  }).join('');
}

function settingsAppearance(a) {
  if (!a) return `<section class="panel"><p class="bad">The board sent no ` +
    `appearance reading.</p></section>`;
  const served = a.served || {}, disk = a.disk || {}, own = a.ownership || {};
  const word = r => r.active ? (r.state === 'partial' ? 'active, with problems' : 'active')
    : r.state === 'disabled' ? 'disabled — Bench identity'
      : r.state === 'invalid' ? 'invalid — Bench identity' : 'Bench identity (default)';
  const badge = r => `<span class="sbadge ${r.state === 'invalid' || r.state === 'partial'
    ? 'bad' : r.active ? 'ok' : 'dim'}">${esc(word(r))}</span>`;
  const list = (items, cls) => (items || []).map(x =>
    `<p class="${cls}">${esc(x)}</p>`).join('');
  return `<section class="panel" id="s-appearance"><div class="phead">` +
    `<h2 class="s-ptitle">Organization branding</h2>${badge(served)}</div>` +
    `<p class="snote">A logo and one primary colour may replace the Bench ` +
    `wordmark and its interaction colour. Layout, fonts, navigation and ` +
    `every status colour stay Bench's.</p>` +
    `<div class="skv">` +
    `<dt>served now</dt><dd>${esc(served.active ? served.name : 'Bench')}` +
    (served.revision ? ` · revision <code>${esc(served.revision)}</code>` : '') + `</dd>` +
    `<dt>files on disk</dt><dd>${badge(disk)}` +
    (disk.revision ? ` revision <code>${esc(disk.revision)}</code>` : '') + `</dd>` +
    `<dt>directory</dt><dd><code>${esc(a.dir)}</code><span class="why">` +
    (a.source === 'default' ? 'the default, manager/local/branding/'
      : `from ${esc(a.setting)} in manager/local/.env`) + `</span></dd>` +
    `<dt>repository</dt><dd>${own.repository
      ? `<code>${esc(own.repository)}</code><span class="why">${esc(own.role || '')}` +
        `${own.branch ? ` · branch ${esc(own.branch)}` : ''}` +
        `${own.head ? ` · at ${esc(own.head)}` : ''}` +
        `${(own.remotes || []).length ? ` · remotes ${esc(own.remotes.join(', '))}` : ' · no remote'}</span>`
      : 'none — not versioned'}</dd>` +
    `<dt>in git</dt><dd><span class="sbadge ${own.state === 'committed' ? 'ok'
      : own.state === 'absent' || own.state === 'not-in-repository' ? 'dim' : 'warn'}">` +
    `${esc(own.state || 'unknown')}</span>` +
    ((own.files || []).length ? `<span class="why">` + own.files.map(f =>
      `${esc(f.state)}: ${esc(f.path)}`).join(' · ') + `</span>` : '') + `</dd>` +
    `</div>` +
    (a.differs ? `<p class="bad" role="status">The files on disk differ from what ` +
      `this board serves. ${esc(a.activation)}</p>` : '') +
    list(own.warnings, 'bad') + list(disk.problems, 'bad') + list(disk.notes, 'snote') +
    `</section>` +
    `<section class="panel"><div class="phead"><h2 class="s-ptitle">Preview of the ` +
    `files on disk</h2><span class="r">not saved, not active</span></div>` +
    `<p class="snote">How the branding on disk now would look in each theme. ` +
    `Your own Daylight/Night choice stays yours; the organization only sets ` +
    `the logo and colour.</p>` +
    `<div class="bp-row">${brandPreview(disk, 'light', a.urls || {}, a.defaults)}` +
    `${brandPreview(disk, 'dark', a.urls || {}, a.defaults)}</div>` +
    contrastRows(disk) + `</section>` +
    sref('Activate, reset, share and roll back',
      `<ol>` +
      `<li>Edit <code>branding.json</code> and the logos in <code>${esc(a.dir)}</code>; ` +
      `check them with <code>python3 manager/core/branding.py</code>.</li>` +
      `<li>${esc(a.activation)}</li>` +
      `<li>Commit the directory in the repository named above and push it ` +
      `the way that repository is shared. Bench commits and pushes nothing here.</li>` +
      `<li>Reset to Bench: set <code>"enabled": false</code>, or remove the ` +
      `directory, then restart. Roll back with git, then restart.</li></ol>` +
      `<p>Limits: ${esc((a.limits.formats || []).join(', '))}; raster up to ` +
      `${esc(String(a.limits.rasterKiB))} KiB, SVG up to ${esc(String(a.limits.svgKiB))} KiB ` +
      `(shapes and paths only); ${esc(String(a.limits.minSide))}–${esc(String(a.limits.maxWidth))} ` +
      `wide; between ${esc(String(a.limits.ratio[0]))}:1 and ${esc(String(a.limits.ratio[1]))}:1. ` +
      `The guide is AGENTS.md → "Organization branding".</p>`);
}

/* Who calls this board (WP05): the two caller checks, each `report` or
   `enforce`, and the Host and Origin values seen since the board started.
   The backend sends them bounded and sanitized; they are still escaped
   here, because a header is what a peer chose to send. `report` is drawn
   as an observation in the warning register, never as a pass. */
function settingsCallers(c) {
  if (!c) return '';
  const n = c.counts || {};
  const modeBadge = m => m === 'enforce'
    ? `<span class="sbadge ok">enforced</span>`
    : `<span class="sbadge warn">report only — not a security pass</span>`;
  const when = t => t ? new Date(t * 1000).toLocaleTimeString() : '';
  const seen = (list, what) => list.length
    ? `<div class="skv">` + list.map(e =>
        `<dt><code>${esc(e.value)}</code></dt><dd>` +
        `<span class="sbadge ${e.allowed ? 'ok' : 'bad'}">` +
        `${e.allowed ? 'allowed' : 'not allowed'}</span> ` +
        `${esc(String(e.count))}× · last ${esc(when(e.last))}` +
        (e.why ? `<span class="why">${esc(e.why)}</span>` : '') +
        `</dd>`).join('') + `</div>`
    : `<p class="snote">No ${what} seen since the board started.</p>`;
  const fwd = Object.entries(c.forwardedHeaders || {});
  return `<section class="panel" id="s-callers"><div class="phead">` +
    `<h2 class="s-ptitle">Who calls this board</h2>` +
    `<span class="r">since ${esc(when(c.since))}</span></div>` +
    `<p class="snote">Two checks at the board's door, each <code>report</code> ` +
    `(counts what it would refuse, refuses nothing) or <code>enforce</code>. ` +
    `Nothing switches one to the other by itself; it is an edit to ` +
    `<code>manager/local/.env</code> and a restart. Neither check ` +
    `authenticates a person or grants a peer anything.</p>` +
    `<div class="skv">` +
    `<dt>run identity</dt><dd>${modeBadge(c.runIdentity.mode)}` +
    `<span class="why">a request naming a run on ` +
    `${esc(c.runIdentity.routes.join(', '))} must carry that run's own token · ` +
    `${esc(String(n.claimsProved || 0))} proved · ` +
    `${esc(String(n.claimsUnproven || 0))} unproven · ` +
    `${esc(String(n.claimsRefused || 0))} refused · ` +
    `${esc(String(n.eventsUnlinked || 0))} events left unlinked</span>` +
    (c.runIdentity.problem ? `<span class="why bad">${esc(c.runIdentity.problem)}</span>` : '') +
    `</dd>` +
    `<dt>Host check</dt><dd>${modeBadge(c.hostCheck.mode)}` +
    `<span class="why">answers to ${esc(c.hostCheck.allowed.join(', '))} · ` +
    `${esc(String(n.hostUnlisted || 0))} requests named another Host · ` +
    `${esc(String(n.hostRefused || 0))} refused</span>` +
    (c.hostCheck.problem ? `<span class="why bad">${esc(c.hostCheck.problem)}</span>` : '') +
    `</dd></div>` +
    `<h3 class="s-ptitle">Hosts seen</h3>` + seen(c.hosts || [], 'Host values') +
    (c.dropped && c.dropped.host ? `<p class="snote">${esc(String(c.dropped.host))} ` +
      `older Host values not kept (at most ${esc(String(c.cap))}).</p>` : '') +
    `<h3 class="s-ptitle">Origins seen</h3>` + seen(c.origins || [], 'Origin values') +
    (c.dropped && c.dropped.origin ? `<p class="snote">${esc(String(c.dropped.origin))} ` +
      `older Origin values not kept (at most ${esc(String(c.cap))}).</p>` : '') +
    `<p class="snote">Proxy headers seen: ` +
    (fwd.length ? fwd.map(([k, v]) => `<code>${esc(k)}</code> ${esc(String(v))}×`).join(', ')
                : 'none') +
    ` — names only. Their values are never read to decide anything.</p>` +
    `</section>`;
}

export {
  settingsCallers, settingsInstallation, SOURCE_WORD
};
