/* Settings → MCP services: which MCP services bench's agents may use, who
   may see each one, and its sign-in.

   Everything here is read from `GET /api/mcp` — the registry as the
   server validated it, the roles, and the gateway's own reading (runtime,
   process, token store, each service's sign-in). Every write is one
   explicit act through `POST /api/mcp/…` behind the policy door, and the
   ones that change what agents can do arm before they fire. Credentials
   never reach this page: an API key typed here is sent once, to the
   gateway's token store, and an OAuth token is only ever the gateway's.

   The add flow is a sequence of separate acts — discover, save (disabled),
   sign in, review the tools, choose roles and enable — so nothing is
   granted to any run until the last step, and every step can stop. */
import { S } from '../../app/state.js';
import { fetch } from '../../lib/api.js';
import { $, esc } from '../../lib/dom.js';
import { toast } from '../../lib/toast.js';
import { spanel, sref } from './overview.js';

async function call(action, body) {
  try {
    const res = await fetch(`/api/mcp/${action}`, {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Bench-Settings': '1' },
      body: JSON.stringify(body || {}) });
    const data = await res.json().catch(() => ({}));
    return { ok: res.ok, status: res.status, data };
  } catch (e) {
    return { ok: false, status: 0, data: { error: 'the board could not be asked' } };
  }
}

async function fetchMcp() {
  S.mcpFetching = true;
  try {
    const res = await fetch('/api/mcp');
    const data = await res.json();
    S.mcp = data.mcp || null;
    S.mcpError = res.ok ? null : (data.error || 'MCP services could not be read');
  } catch (e) {
    S.mcpError = 'the board could not be asked';
  } finally {
    S.mcpFetching = false;
    rerender();
  }
}

function rerender() {
  if (S.view === 'settings' && S.settingsSection === 'mcp' && S.mcpRender) S.mcpRender();
}

/* ── words ──────────────────────────────────────────────────────────── */
/* The secret names a stdio service needs from the token store. */
function secretNames(svc) {
  return Object.entries(svc.env || {}).filter(([, v]) => v && typeof v === 'object').map(([k]) => k).sort();
}

function authWords(svc, gw) {
  const kind = (svc.auth || {}).kind || 'none';
  const st = ((gw && gw.services) || {})[svc.name] || {};
  if (svc.transport === 'stdio') {
    const wanted = secretNames(svc);
    const missing = wanted.filter(n => !(st.secrets || {})[n]);
    if (!wanted.length) return ['Program — no secrets', 'configured'];
    return missing.length ? [`Program — secrets not stored: ${missing.join(', ')}`, 'blocked']
      : ['Program — secrets stored', 'configured'];
  }
  if (kind === 'none') return ['None', 'configured'];
  if (kind === 'header') return st.credential ? ['API key — stored', 'configured']
    : ['API key — none stored', 'blocked'];
  const pre = (svc.auth || {}).registration === 'pre-registered';
  if (pre && (svc.auth || {}).clientAuth && svc.auth.clientAuth !== 'none' && st.clientSecret === false)
    return ['OAuth — client secret not stored', 'blocked'];
  if (st.pending) return ['OAuth — signing in', 'configured-untested'];
  if (st.needsScope) return [`OAuth — a call needs the scope ${st.needsScope}: sign in again`, 'blocked'];
  if (st.rejected) return ['OAuth — the service refused the token: sign in again', 'failed'];
  if (st.signedIn && st.renewing) return ['OAuth — signed in; renewal failing', 'configured-untested'];
  if (st.signedIn) return ['OAuth — signed in', 'verified'];
  return st.refreshError ? ['OAuth — sign-in needed', 'failed'] : ['OAuth — sign-in needed', 'blocked'];
}

function expiryWords(svc, gw) {
  const st = ((gw && gw.services) || {})[svc.name] || {};
  if (!st.expiresAt) return st.signedIn && st.expiryKnown === false
    ? (st.canRenew ? 'no expiry stated · renewed when the service refuses it' : 'no expiry stated')
    : '';
  const mins = Math.round((st.expiresAt * 1000 - Date.now()) / 60000);
  const when = mins < 0 ? 'expired' : mins < 90 ? `expires in ${mins} min`
    : `expires in ${Math.round(mins / 60)} h`;
  return st.canRenew ? `${when} · renews automatically` : `${when} · no refresh token`;
}

function roleChips(svc, roles) {
  const on = new Set(svc.roles || []);
  const chips = roles.filter(r => on.has(r.id))
    .map(r => `<span class="sbadge">${esc(r.label)}</span>`);
  return chips.length ? chips.join(' ') : '<span class="shelp">Visible to no role</span>';
}

/* ── the runtime, gateway and token store ───────────────────────────── */
function gatewayPanel(m) {
  const gw = m.gateway || {}, rt = gw.runtime || {};
  const store = gw.store || {};
  const rows = [];
  rows.push(`<div class="srow sline"><span class="sname">Gateway runtime</span>` +
    `<span class="sval">${rt.state === 'current' ? 'Installed and current'
      : rt.state === 'out-of-date' ? 'Out of date' : 'Not installed'}` +
    (rt.why ? `<span class="shelp">${esc(rt.why)}</span>` : '') + `</span>` +
    (rt.state === 'current' ? '' :
      `<button class="sb${S.mcpArmed === 'install' ? ' armed' : ''}" data-mcpact="install" ` +
      `aria-label="${S.mcpArmed === 'install' ? 'confirm: install' : 'install'} the gateway runtime">` +
      `${S.mcpArmed === 'install' ? 'Confirm: download and install' : 'Install gateway runtime'}</button>`) +
    `</div>`);
  rows.push(`<div class="srow sline"><span class="sname">Gateway</span>` +
    `<span class="sval">${gw.running ? `Running on 127.0.0.1:${esc(gw.port)}`
      : 'Not running'}<span class="shelp">${gw.running
      ? 'Agents reach their granted services through it; it holds every credential.'
      : 'It starts when a service is enabled and the runtime is installed.'}</span></span></div>`);
  const storeText = store.problem
    ? `<span class="bad">${esc(store.problem)}</span>`
    : store.kind ? esc(store.note || store.kind) : esc(gw.tokenStore || 'keyring');
  const unlock = store.problem && /passphrase/.test(store.problem)
    ? `<div class="frow"><label for="mcp-pass">Passphrase</label>` +
      `<input id="mcp-pass" type="password" autocomplete="off">` +
      `<button class="sb" data-mcpact="unlock">Unlock</button></div>` : '';
  rows.push(`<div class="srow sline"><span class="sname">Token store</span>` +
    `<span class="sval">${storeText}${unlock}</span></div>`);
  return spanel('Gateway', '', rows.join('') +
    sref('What the gateway is, and what it is not',
      `<p>A separate process on loopback that ends each agent's MCP session and opens its ` +
      `own to the service. Agents hold a per-run token; the service's credential stays in ` +
      `the gateway. A grant names tools, and a tool whose definition changed since it was ` +
      `approved is withheld until it is reviewed again.</p>` +
      `<p>Installing the runtime downloads pinned packages from PyPI into ` +
      `<code>manager/local/state/mcp/runtime/</code>. Bench core never imports them.</p>`));
}

/* What the gateway last saw of a service, beyond sign-in: approved tools
   whose definition changed (withheld from every run until reviewed again)
   and whether the last attempt to reach it failed. Both are observations,
   made when a run or this page last asked; nothing probes for them. */
function healthNotes(svc, gw) {
  const st = ((gw && gw.services) || {})[svc.name] || {};
  const out = [];
  const drift = Object.keys(st.drift || {});
  if (drift.length)
    out.push(`<span class="sbadge warn">Tools changed — withheld until reviewed</span> ` +
      `<button class="sb link" data-mcpact="review" data-mcpname="${esc(svc.name)}">` +
      `Review tools<span class="sronly"> of ${esc(svc.name)}: ${esc(drift.join(', '))}</span></button>`);
  if (st.lastError && (!st.lastOk || st.lastError.at > st.lastOk))
    out.push(`<span class="sbadge warn">${st.lastError.code === 'sign-in-needed'
      ? 'Sign-in needed' : 'Unreachable'}</span> ` +
      `<span class="shelp">${esc(st.lastError.detail || '')}</span>`);
  return out.length ? `<span class="shelp mcphealth">${out.join(' ')}</span>` : '';
}

/* ── the list ──────────────────────────────────────────────────────── */
function serviceRow(svc, m) {
  const [auth, word] = authWords(svc, m.gateway);
  const expiry = expiryWords(svc, m.gateway);
  const health = healthNotes(svc, m.gateway);
  const armKey = `enable:${svc.name}`;
  const armed = S.mcpArmed === armKey;
  const next = !svc.enabled;
  const tools = Object.keys(svc.tools || {}).length;
  return `<div class="srow mcprow" data-mcprow="${esc(svc.name)}">` +
    `<span class="sname"><b>${esc(svc.name)}</b>` +
    (svc.description ? `<span class="shelp">${esc(svc.description)}</span>` : '') + `</span>` +
    `<span class="sval"><span class="mono">${esc(svc.transport === 'stdio'
      ? `stdio: ${(svc.command || []).join(' ')}` : svc.url)}</span>` +
    `<span class="shelp"><span class="sw ${esc(word)}">${esc(auth)}</span>` +
    (expiry ? ` ${esc(expiry)}` : '') + ` · ${tools} tool${tools === 1 ? '' : 's'}</span>` +
    `<span class="shelp">${roleChips(svc, m.roles)}</span>${health}</span>` +
    `<span class="acts">` +
    `<button class="sb${armed ? ' armed' : ''}" data-mcpact="enable" data-mcpname="${esc(svc.name)}" ` +
    `role="switch" aria-checked="${svc.enabled ? 'true' : 'false'}" ` +
    `aria-label="${armed ? 'confirm: ' : ''}${next ? 'enable' : 'disable'} ${esc(svc.name)}">` +
    `${armed ? `Confirm: ${next ? 'enable' : 'disable'}` : svc.enabled ? 'Enabled' : 'Disabled'}</button>` +
    `<button class="sb link" data-mcpact="open" data-mcpname="${esc(svc.name)}" ` +
    `aria-expanded="${S.mcpOpen === svc.name ? 'true' : 'false'}">` +
    `${S.mcpOpen === svc.name ? 'Close' : 'Open'}</button></span></div>` +
    (S.mcpOpen === svc.name ? serviceDetail(svc, m) : '');
}

/* ── one service, opened ────────────────────────────────────────────── */
/* The editor's copy of one service. It follows the registry while nobody
   has changed anything in it, so a repaint landing mid-save never shows an
   older reading; once a person edits, their edit is kept across repaints
   until it is saved or the service is closed. */
function editFor(svc) {
  const rev = (S.mcp && S.mcp.revision) || '';
  const e = S.mcpEdit;
  if (!e || e.name !== svc.name || (e.rev !== rev && !e.dirty)) {
    S.mcpEdit = { name: svc.name, rev, dirty: false,
                  description: svc.description || '', usage: svc.usage || '',
                  roles: [...(svc.roles || [])],
                  tools: JSON.parse(JSON.stringify(svc.tools || {})),
                  live: e && e.name === svc.name ? e.live : null };
  }
  return S.mcpEdit;
}

function toolRows(e, m) {
  const live = e.live && e.live.tools ? Object.fromEntries(e.live.tools.map(t => [t.name, t])) : null;
  const names = new Set([...Object.keys(e.tools), ...(live ? Object.keys(live) : [])]);
  if (!names.size) return `<p class="shelp">No tools approved yet. Inspect the service to list them.</p>`;
  return [...names].sort().map(name => {
    const t = e.tools[name];
    const l = live && live[name];
    const drift = t && l && t.sha256 !== l.sha256;
    const status = l && l.unusable ? `<span class="sbadge warn">Cannot be given to an agent: ${esc(l.unusable)}</span>`
      : !t ? '<span class="sbadge">New — not approved</span>'
      : drift ? '<span class="sbadge warn">Changed since approved — withheld until you approve it again</span>'
      : live && !l ? '<span class="sbadge warn">No longer offered</span>' : '';
    const desc = (l && l.description) || (t && t.description) || '';
    const id = `mcp-t-${name.replace(/[^A-Za-z0-9_-]/g, '_')}`;
    return `<div class="frow mcptool">` +
      `<label class="cb" for="${id}"><input type="checkbox" id="${id}" data-mcptool="${esc(name)}"` +
      `${t && t.enabled !== false && !drift && !(l && l.unusable) ? ' checked' : ''}` +
      `${(!l && !t) || (l && l.unusable) ? ' disabled' : ''}> ` +
      `<code>${esc(name)}</code></label>` +
      `<select data-mcpeffect="${esc(name)}" aria-label="what ${esc(name)} does">` +
      ['read', 'write'].map(v => `<option value="${v}"${((t && t.effect) || 'write') === v ? ' selected' : ''}>` +
        `${v === 'read' ? 'Reads' : 'Writes'}</option>`).join('') + `</select>` +
      `<span class="shelp">${status} ${!t && l && l.annotations && l.annotations.readOnlyHint
        ? '<span class="sbadge">The service says it only reads — mark it Reads only if you agree</span> ' : ''}` +
      `${desc ? `The service says: “${esc(desc.slice(0, 200))}”` : ''}</span></div>`;
  }).join('') +
    `<p class="shelp">A read-only role (Reviewer, Planning, Brain) is given only tools marked Reads. ` +
    `A new tool starts as Writes: a service's own claim that a tool only reads is shown, not trusted. ` +
    `The service's own descriptions are shown to agents as data, never as instructions.</p>`;
}

function serviceDetail(svc, m) {
  const e = editFor(svc);
  const kind = (svc.auth || {}).kind || 'none';
  const st = ((m.gateway || {}).services || {})[svc.name] || {};
  const removeArmed = S.mcpArmed === `remove:${svc.name}`;
  const saveArmed = S.mcpArmed === `save:${svc.name}`;
  return `<div class="panel mcpdetail s-edit" data-mcpdetail="${esc(svc.name)}">` +
    `<div class="fgrid">` +
    `<div class="frow"><label for="mcp-desc">Description</label>` +
    `<input id="mcp-desc" maxlength="200" value="${esc(e.description)}"></div>` +
    `<div class="frow"><label for="mcp-usage">Usage — told to every agent that is given it</label>` +
    `<textarea id="mcp-usage" rows="3" maxlength="2000">${esc(e.usage)}</textarea></div>` +
    `<fieldset class="frow"><legend>Visible to</legend>` +
    m.roles.map(r => `<label class="cb"><input type="checkbox" data-mcprole="${esc(r.id)}"` +
      `${e.roles.includes(r.id) ? ' checked' : ''}> ${esc(r.label)}` +
      `${r.readOnly ? ' <span class="shelp">(reads only)</span>' : ''}</label>`).join(' ') +
    `</fieldset></div>` +
    (svc.transport === 'stdio' ? stdioDetail(svc, st) : '') +
    (kind === 'oauth' ? oauthDetail(svc, st, m) : '') +
    `<h3>Tools</h3>${toolRows(e, m)}` +
    `<div class="acts">` +
    `<button class="sb" data-mcpact="inspect" data-mcpname="${esc(svc.name)}">Inspect tools</button>` +
    (kind === 'oauth' ? `<button class="sb" data-mcpact="signin" data-mcpname="${esc(svc.name)}">` +
      `${st.signedIn ? 'Sign in again' : 'Sign in'}</button>` +
      (st.signedIn ? `<button class="sb link" data-mcpact="signout" data-mcpname="${esc(svc.name)}">Sign out</button>` : '')
      : '') +
    `<button class="sb primary${saveArmed ? ' armed' : ''}" data-mcpact="save" data-mcpname="${esc(svc.name)}">` +
    `${saveArmed ? 'Confirm: save' : 'Save changes'}</button>` +
    `<button class="sb danger${removeArmed ? ' armed' : ''}" data-mcpact="remove" data-mcpname="${esc(svc.name)}">` +
    `${removeArmed ? 'Confirm: remove and forget its credential' : 'Remove'}</button></div>` +
    `<p class="shelp">Saving changes the next launch; a run already under way keeps what it was given.</p>` +
    `</div>`;
}

/* The redirect URI a provider must hold for this board, with a copy
   button: it is what a client registered in advance is registered with. */
function redirectLine(m) {
  return `<div class="frow"><span class="sname">Redirect URI</span>` +
    `<span class="sval"><code class="mono" id="mcp-redirect">${esc(m.redirectUri || '')}</code> ` +
    `<button class="sb link" data-mcpact="copy-redirect">Copy</button>` +
    (m.redirectProblem ? `<span class="bad">${esc(m.redirectProblem)}</span>` : '') +
    `<span class="shelp">Sign-in returns here, so finish it in a browser that reaches this address ` +
    `(set BOARD_MCP_REDIRECT_BASE to use a proxy or tailnet name).</span></span></div>`;
}

/* An OAuth service, opened: how its client is registered, the scopes it
   asks for, and — for a client registered in advance — its secret, kept
   in the token store and never shown back. */
function oauthDetail(svc, st, m) {
  const a = svc.auth || {};
  const pre = a.registration === 'pre-registered';
  const needsSecret = pre && a.clientAuth && a.clientAuth !== 'none';
  return `<div class="fgrid">` +
    `<div class="frow"><span class="sname">Client</span><span class="sval">` +
    (pre ? `Registered at the provider in advance: <code>${esc(a.clientId || '')}</code>, ` +
      `token endpoint auth <code>${esc(a.clientAuth || 'none')}</code>`
      : 'Registered automatically (dynamic client registration)') + `</span></div>` +
    `<div class="frow"><span class="sname">Scopes asked for</span><span class="sval">` +
    `${(a.scopes || []).length ? `<code>${esc(a.scopes.join(' '))}</code>` : 'what the service advertises'}` +
    (st.needsScope ? `<span class="shelp">A call was refused for the scope <code>${esc(st.needsScope)}</code>; ` +
      `the next sign-in asks for it too.</span>` : '') + `</span></div>` +
    redirectLine(m) +
    (needsSecret ? `<div class="frow"><label for="mcp-client-secret">Client secret ` +
      `<span class="shelp">${st.clientSecret ? 'stored' : 'not stored'}</span></label>` +
      `<input id="mcp-client-secret" type="password" autocomplete="off" ` +
      `placeholder="${st.clientSecret ? 'leave empty to keep it' : 'the secret the provider gave'}">` +
      `<button class="sb" data-mcpact="client-secret" data-mcpname="${esc(svc.name)}">Store secret</button></div>` : '') +
    `</div>`;
}

/* A stdio service, opened: the program bench starts (read-only here —
   remove and add it again to change it), and its secrets, each stored
   in the gateway's token store and never shown back. */
function stdioDetail(svc, st) {
  const names = secretNames(svc);
  const literals = Object.entries(svc.env || {}).filter(([, v]) => typeof v === 'string');
  return `<div class="frow"><span class="sname">Program</span>` +
    `<pre class="mono">${esc((svc.command || []).join('\n'))}</pre>` +
    `<span class="shelp">Runs on this machine, inside the gateway's environment, with no sandbox. ` +
    `One process per run, stopped when the run ends or sits idle.</span></div>` +
    (literals.length ? `<div class="frow"><span class="sname">Environment</span>` +
      `<pre class="mono">${esc(literals.map(([k, v]) => `${k}=${v}`).join('\n'))}</pre></div>` : '') +
    (names.length ? `<fieldset class="frow"><legend>Secrets — kept in the token store</legend>` +
      names.map(n => `<div class="frow"><label for="mcp-sec-${esc(n)}">${esc(n)}` +
        ` <span class="shelp">${(st.secrets || {})[n] ? 'stored' : 'not stored'}</span></label>` +
        `<input id="mcp-sec-${esc(n)}" data-mcpsecret="${esc(n)}" type="password" autocomplete="off" ` +
        `placeholder="${(st.secrets || {})[n] ? 'leave empty to keep it' : 'value'}"></div>`).join('') +
      `<div class="acts"><button class="sb" data-mcpact="secrets" data-mcpname="${esc(svc.name)}">` +
      `Store secrets</button></div></fieldset>` : '');
}

function stdioAddFields(a) {
  return `<div class="fgrid">` +
    `<div class="frow"><label for="mcp-add-command">Program and arguments — one per line</label>` +
    `<textarea id="mcp-add-command" rows="3" placeholder="/usr/local/bin/notes-server&#10;--stdio">` +
    `${esc(a.command || '')}</textarea><span class="shelp">The first line is the program, named ` +
    `on PATH or by an absolute path. It is started with no shell.</span></div>` +
    `<div class="frow"><label for="mcp-add-env">Environment — NAME=value per line</label>` +
    `<textarea id="mcp-add-env" rows="2" placeholder="LOG_LEVEL=info">${esc(a.env || '')}</textarea>` +
    `<span class="shelp">Non-secret settings only; a value that looks like a credential is refused.</span></div>` +
    `<div class="frow"><label for="mcp-add-secrets">Secrets — NAME=value per line</label>` +
    `<textarea id="mcp-add-secrets" class="secret" rows="2" placeholder="NOTES_TOKEN=…" ` +
    `autocomplete="off" spellcheck="false"></textarea>` +
    `<span class="shelp">Sent once to the gateway's token store; the registry keeps only the names.</span></div></div>` +
    `<label class="cb mcpack"><input type="checkbox" id="mcp-add-ack"${a.ack ? ' checked' : ''}> ` +
    `<span>I understand this <b>runs a program on this machine</b>, inside the gateway's environment, ` +
    `with no sandbox.</span></label>` +
    `<div class="acts"><button class="sb primary" data-mcpact="add-stdio">Save and list its tools</button>` +
    `<button class="sb link" data-mcpact="cancel-add">Cancel</button></div>` +
    `<p class="shelp">The service is saved disabled and visible to no role. Listing its tools starts ` +
    `the program once; then you review its tools and choose who may use it.</p>`;
}

/* ── + Add ─────────────────────────────────────────────────────────── */
function addPanel(m) {
  const a = S.mcpAdd;
  if (!a) return '';
  const d = a.discover;
  const kind = `<fieldset class="frow"><legend>Kind of service</legend>` +
    `<label class="cb"><input type="radio" name="mcp-add-kind" data-mcpkind="http"` +
    `${a.transport !== 'stdio' ? ' checked' : ''}${d ? ' disabled' : ''}> A service at a URL</label> ` +
    `<label class="cb"><input type="radio" name="mcp-add-kind" data-mcpkind="stdio"` +
    `${a.transport === 'stdio' ? ' checked' : ''}${d ? ' disabled' : ''}> A program on this machine (stdio)</label></fieldset>`;
  if (a.transport === 'stdio') {
    return spanel('Add an MCP service', '', `<div class="s-edit">${kind}<div class="fgrid">` +
      `<div class="frow"><label for="mcp-add-name">Name</label>` +
      `<input id="mcp-add-name" maxlength="48" placeholder="notes" value="${esc(a.name || '')}">` +
      `<span class="shelp">Lower-case letters, digits, - and _. Agents see it in tool names.</span></div></div>` +
      stdioAddFields(a) + `</div>`, 'mcpadd');
  }
  const step1 = `<div class="fgrid">` +
    `<div class="frow"><label for="mcp-add-name">Name</label>` +
    `<input id="mcp-add-name" maxlength="48" placeholder="github" value="${esc(a.name || '')}"` +
    `${d ? ' disabled' : ''}><span class="shelp">Lower-case letters, digits, - and _. ` +
    `Agents see it in tool names.</span></div>` +
    `<div class="frow"><label for="mcp-add-url">Service URL</label>` +
    `<input id="mcp-add-url" type="url" placeholder="https://example.com/mcp" value="${esc(a.url || '')}"` +
    `${d ? ' disabled' : ''}></div></div>`;
  let body = kind + step1;
  if (!d) {
    body += `<div class="acts"><button class="sb primary" data-mcpact="discover">Discover</button>` +
      `<button class="sb link" data-mcpact="cancel-add">Cancel</button></div>` +
      `<p class="shelp">Discovery asks the service what authentication it needs. Nothing is saved.</p>`;
  } else if (!d.ok) {
    body += `<p class="bad" role="alert">${esc(d.why || 'discovery failed')}</p>` +
      `<div class="acts"><button class="sb" data-mcpact="rediscover">Change the URL</button></div>`;
  } else {
    const why = String(d.why || '');
    body += `<p class="lead" role="status">${esc(why.charAt(0).toUpperCase() + why.slice(1))}</p>` +
      (d.url && d.url !== a.url ? `<p class="shelp">The service redirected to <code>${esc(d.url)}</code>; ` +
        `that address is the one saved.</p>` : '') +
      connectionFields(a, d, m);
    body += `<div class="acts"><button class="sb primary" data-mcpact="add-save">` +
      `${authChoice(a, d) === 'oauth' ? 'Save and sign in' : 'Save and list its tools'}</button>` +
      `<button class="sb link" data-mcpact="cancel-add">Cancel</button></div>` +
      `<p class="shelp">The service is saved disabled and visible to no role. After signing in you ` +
      `review its tools and choose who may use it.</p>`;
  }
  return spanel('Add an MCP service', '', `<div class="s-edit">${body}</div>`, 'mcpadd');
}

/* What discovery proposed, every answer of which the operator may change:
   transport, authentication, the scopes asked for, and how the client is
   registered. */
function authChoice(a, d) {
  return a.authKind || (d.auth === 'unknown' ? 'none' : d.auth);
}

function connectionFields(a, d, m) {
  const auth = authChoice(a, d);
  const transport = a.transportChoice || d.transport || 'http';
  const reg = a.registration || (d.registration === 'dynamic' ? 'dynamic' : 'pre-registered');
  const radio = (v, label) => `<label class="cb"><input type="radio" name="mcp-add-auth" ` +
    `data-mcpauth="${v}"${auth === v ? ' checked' : ''}> ${label}</label>`;
  let out = `<div class="fgrid">` +
    `<div class="frow"><label for="mcp-add-transport">Transport</label>` +
    `<select id="mcp-add-transport">` +
    [['http', 'Streamable HTTP'], ['sse', 'Server-sent events (legacy)']].map(([v, l]) =>
      `<option value="${v}"${transport === v ? ' selected' : ''}>${l}</option>`).join('') +
    `</select></div>` +
    `<fieldset class="frow"><legend>Authentication</legend>` +
    radio('none', 'None') + ' ' + radio('oauth', 'OAuth sign-in') + ' ' + radio('header', 'API key') +
    `<span class="shelp">Discovery's answer is preselected; change it if you know better.</span></fieldset></div>`;
  if (auth === 'header') {
    out += `<div class="fgrid"><div class="frow"><label for="mcp-add-header">Header</label>` +
      `<input id="mcp-add-header" value="${esc(a.header || 'Authorization')}"></div>` +
      `<div class="frow"><label for="mcp-add-prefix">Prefix</label><select id="mcp-add-prefix">` +
      ['Bearer', '', 'Token', 'Key', 'ApiKey'].map(p => `<option value="${p}"${(a.prefix ?? 'Bearer') === p ? ' selected' : ''}>` +
        `${p || '(none)'}</option>`).join('') + `</select></div>` +
      `<div class="frow"><label for="mcp-add-key">API key</label>` +
      `<input id="mcp-add-key" type="password" autocomplete="off">` +
      `<span class="shelp">Sent once to the gateway's token store; it is not written anywhere else. ` +
      `A key passed in the URL's query string is not supported.</span></div></div>`;
  }
  if (auth === 'oauth') {
    const scopes = a.scopes ?? (d.scopes || []).join(' ');
    out += `<div class="fgrid">` +
      `<div class="frow"><label for="mcp-add-scopes">Scopes to ask for — space-separated</label>` +
      `<input id="mcp-add-scopes" value="${esc(scopes)}" spellcheck="false">` +
      `<span class="shelp">Empty asks for what the service advertises. ` +
      ((d.scopesSupported || []).length ? `The authorization server lists: <code>${esc(d.scopesSupported.join(' '))}</code>.` : '') +
      `</span></div>` +
      `<div class="frow"><label for="mcp-add-registration">Client registration</label>` +
      `<select id="mcp-add-registration">` +
      `<option value="dynamic"${reg === 'dynamic' ? ' selected' : ''}>Automatic (dynamic client registration)</option>` +
      `<option value="pre-registered"${reg === 'pre-registered' ? ' selected' : ''}>Registered at the provider in advance</option>` +
      `</select><span class="shelp">${d.auth === 'oauth' && d.registration !== 'dynamic'
        ? 'This provider offers no automatic registration: register an OAuth app there first. ' : ''}` +
      `${d.metadataDocument ? 'It accepts a client-ID metadata document, which a board on loopback cannot publish. ' : ''}` +
      `</span></div>`;
    if (reg === 'pre-registered') {
      const method = a.clientAuth || ((d.authMethods || []).includes('client_secret_basic') ? 'client_secret_basic'
        : (d.authMethods || [])[0] || 'client_secret_basic');
      out += `<div class="frow"><label for="mcp-add-client-id">Client id</label>` +
        `<input id="mcp-add-client-id" value="${esc(a.clientId || '')}" spellcheck="false" autocomplete="off"></div>` +
        `<div class="frow"><label for="mcp-add-client-auth">How the token endpoint authenticates the client</label>` +
        `<select id="mcp-add-client-auth">` +
        [['client_secret_basic', 'Client secret, HTTP Basic'], ['client_secret_post', 'Client secret, in the form'],
         ['none', 'None (a public client, PKCE only)']].map(([v, l]) =>
          `<option value="${v}"${method === v ? ' selected' : ''}>${l}</option>`).join('') +
        `</select><span class="shelp">Signing with a private key (private_key_jwt) is not supported.</span></div>` +
        `<div class="frow"><label for="mcp-add-client-secret">Client secret</label>` +
        `<input id="mcp-add-client-secret" type="password" autocomplete="off">` +
        `<span class="shelp">Sent once to the gateway's token store; the registry keeps only the client id.</span></div>` +
        redirectLine(m);
    }
    out += `</div>`;
  }
  return out;
}

/* When the browser blocked the sign-in tab, the authorization page is a
   link a person opens. */
function signInLinkPanel() {
  const l = S.mcpSignInLink;
  if (!l) return '';
  return `<div class="panel" role="status"><p class="lead">Your browser did not open the sign-in ` +
    `page for <b>${esc(l.name)}</b>. <a href="${esc(l.url)}" target="_blank" rel="noopener noreferrer">` +
    `Open the sign-in page</a>, then come back here.</p></div>`;
}

function callbackPanel() {
  const c = S.mcpCallbackResult;
  if (!c) return '';
  return `<div class="panel" role="status"><p class="lead ${c.ok ? '' : 'bad'}">${esc(c.text)}</p></div>`;
}

function settingsMcp() {
  if (!S.mcp && !S.mcpFetching) fetchMcp();
  if (S.mcpCallback && !S.mcpCallbackBusy) completeCallback();
  const m = S.mcp;
  if (!m) return `<div class="panel"><p>${esc(S.mcpError || 'Reading the MCP services…')}</p></div>`;
  const problems = (m.problems || []).map(p =>
    `<p class="bad">${esc(p.field ? p.field + ': ' : '')}${esc(p.why)}</p>`).join('');
  const list = (m.services || []).length
    ? m.services.map(svc => serviceRow(svc, m)).join('')
    : `<p>No MCP services yet. Agents are given none, and the operator's own MCP ` +
      `configuration never reaches them.</p>`;
  return callbackPanel() + signInLinkPanel() + gatewayPanel(m) + addPanel(m) +
    spanel('Services', `<button class="sb primary" data-mcpact="add" aria-label="add an MCP service">` +
      `+ Add service</button>`, problems + list +
      sref('How roles map to agents', `<ul>` + m.roles.map(r =>
        `<li><b>${esc(r.label)}</b> — ${esc(r.intents.join(', '))}` +
        `${r.readOnly ? ' (reads only: tools marked Writes are never given)' : ''}</li>`).join('') +
        `</ul><p>Every agent given a service is told, in one common block of its prompt, which ` +
        `services and tools it may use and how; the same block for every harness.</p>`));
}

/* ── acts ──────────────────────────────────────────────────────────── */
function arm(key) {
  if (S.mcpArmed === key) { S.mcpArmed = null; return true; }
  S.mcpArmed = key;
  rerender();
  return false;
}

/* A tab for the sign-in page, opened while the click is still the
   browser's user gesture — `begin` can take seconds, and a tab opened after
   it is a blocked popup. It is pointed at the authorization page once
   `begin` answers, or closed. */
function signInTab() {
  let tab = null;
  try { tab = window.open('', '_blank'); } catch (e) { tab = null; }
  if (tab) {
    try { tab.opener = null; tab.document.title = 'Signing in…'; } catch (e) { /* cross-origin later */ }
  }
  return tab;
}

async function signIn(name, tab) {
  S.mcpSignInLink = null;
  const r = await call('oauth/begin', { name });
  const begun = r.data.begin || {};
  if (!r.ok || !begun.ok) {
    if (tab) tab.close();
    toast(begun.why || r.data.error || 'sign-in could not start', true);
    return;
  }
  if (begun.signedIn) { if (tab) tab.close(); toast(`${name}: already signed in`); fetchMcp(); return; }
  // the authorization page opens in the new tab; it returns to
  // /settings/mcp/callback, whose page finishes the sign-in
  if (tab && !tab.closed) {
    tab.location.href = begun.authorizationUrl;
    toast(`${name}: finish signing in on the page that opened`);
  } else {
    S.mcpSignInLink = { name, url: begun.authorizationUrl };
    rerender();
  }
}

async function completeCallback() {
  const c = S.mcpCallback;
  S.mcpCallbackBusy = true;
  S.mcpCallback = null;
  if (c.error) {
    // the provider's answer ends the waiting sign-in; the tokens held
    // before (if any) are kept
    if (c.state) await call('oauth/complete', { state: c.state, error: String(c.error).slice(0, 200) });
    S.mcpCallbackResult = { ok: false, text: `Sign-in was not completed: ${c.description || c.error}. ` +
      `Nothing changed — a service that was signed in still is.` };
  } else if (!c.code || !c.state) {
    S.mcpCallbackResult = { ok: false, text: 'This sign-in answer carries no code — start the sign-in again.' };
  } else {
    const r = await call('oauth/complete', { code: c.code, state: c.state, iss: c.iss || undefined });
    const done = r.data.complete || {};
    S.mcpCallbackResult = done.ok
      ? { ok: true, text: `Signed in to ${done.service}. Its tokens are in the gateway's token store.` }
      : { ok: false, text: `Sign-in failed: ${done.why || r.data.error || 'the gateway did not finish it'}` };
    // the sign-in page returns here, often in a tab of its own: open the
    // service and list its tools, which is the next step whichever tab
    // this is
    if (done.ok) {
      S.mcpOpen = done.service;
      S.mcpAdd = null;
      S.mcpEdit = null;
      await fetchMcp();
      await inspect(done.service);
    }
  }
  S.mcpCallbackBusy = false;
  fetchMcp();
}

async function inspect(name) {
  const r = await call('tools', { name });
  const found = r.data.tools || {};
  if (!r.ok) { toast(found.error || r.data.error || 'the tools could not be listed', true); return; }
  const svc = (S.mcp.services || []).find(s => s.name === name);
  if (svc) {
    const e = editFor(svc);
    e.live = found;
    if (!e.usage && found.instructions) e.usage = String(found.instructions).slice(0, 2000);
  }
  S.mcpOpen = name;
  rerender();
  // listing the tools is also when the gateway sees drift and reachability:
  // read its status again so the row says what it found
  fetchMcp();
}

function readEdit(name) {
  const e = S.mcpEdit;
  const root = document.querySelector(`[data-mcpdetail="${CSS.escape(name)}"]`);
  if (!e || !root) return null;
  e.description = root.querySelector('#mcp-desc').value;
  e.usage = root.querySelector('#mcp-usage').value;
  e.roles = [...root.querySelectorAll('[data-mcprole]')].filter(x => x.checked).map(x => x.dataset.mcprole);
  const live = e.live && e.live.tools ? Object.fromEntries(e.live.tools.map(t => [t.name, t])) : {};
  const tools = {};
  root.querySelectorAll('[data-mcptool]').forEach(box => {
    const t = box.dataset.mcptool;
    const effect = root.querySelector(`[data-mcpeffect="${CSS.escape(t)}"]`).value;
    const approved = e.tools[t], l = live[t];
    if (!box.checked && !approved) return;
    // ticking a tool approves the definition listed now
    const sha = box.checked && l ? l.sha256 : approved && approved.sha256;
    if (!sha) return;
    tools[t] = { effect, enabled: box.checked, sha256: sha,
                 description: (l && l.description) || (approved && approved.description) || '' };
  });
  e.tools = tools;
  e.dirty = true;
  return e;
}

async function save(name, extra) {
  const svc = (S.mcp.services || []).find(s => s.name === name);
  const e = readEdit(name) || editFor(svc);
  const r = await call('save', { expected: S.mcp.revision, ...svc, description: e.description,
                                 usage: e.usage, roles: e.roles, tools: e.tools, ...(extra || {}) });
  if (!r.ok) { toast(r.data.error || 'not saved', true); if (r.data.conflict) fetchMcp(); return false; }
  toast(`${name} saved — it applies to the next launch`);
  S.mcpEdit = null;
  await fetchMcp();
  return true;
}

async function act(btn) {
  const what = btn.dataset.mcpact, name = btn.dataset.mcpname;
  if (what === 'add') { S.mcpAdd = { }; S.mcpArmed = null; rerender(); $('#mcp-add-name')?.focus(); return; }
  if (what === 'cancel-add') { S.mcpAdd = null; rerender(); return; }
  if (what === 'rediscover') { S.mcpAdd.discover = null; rerender(); return; }
  if (what === 'open') {
    S.mcpOpen = S.mcpOpen === name ? null : name; S.mcpEdit = null; rerender(); return;
  }
  if (what === 'review') {
    // open the service with its live tools beside the approved ones: the
    // changed tools are marked there, and saving approves them again
    S.mcpOpen = name; S.mcpEdit = null; rerender(); await inspect(name); return;
  }
  if (what === 'install') {
    if (!arm('install')) return;
    toast('installing the gateway runtime — this downloads packages and can take a minute');
    const r = await call('install-runtime', { approve: true });
    toast(r.ok ? 'gateway runtime installed' : (r.data.install || {}).why || r.data.error || 'install failed', !r.ok);
    fetchMcp();
    return;
  }
  if (what === 'unlock') {
    const r = await call('unlock', { passphrase: $('#mcp-pass').value });
    toast(r.ok ? 'token store unlocked' : 'the passphrase did not open the token store', !r.ok);
    fetchMcp();
    return;
  }
  if (what === 'discover') {
    const a = S.mcpAdd;
    a.name = $('#mcp-add-name').value.trim();
    a.url = $('#mcp-add-url').value.trim();
    if (!/^[a-z0-9][a-z0-9_-]{0,47}$/.test(a.name)) { toast('name: lower-case letters, digits, - and _', true); return; }
    if ((S.mcp.services || []).some(s => s.name === a.name)) { toast(`a service is already named ${a.name}`, true); return; }
    btn.disabled = true;
    const r = await call('discover', { url: a.url });
    a.discover = r.data.discover || { ok: false, why: r.data.error || 'discovery failed' };
    rerender();
    return;
  }
  if (what === 'add-save') {
    const a = S.mcpAdd, d = a.discover;
    const kind = authChoice(a, d);
    // opened now, while the click still counts as the person's gesture
    const tab = kind === 'oauth' ? signInTab() : null;
    const reg = kind === 'oauth' ? $('#mcp-add-registration').value : null;
    const auth = kind === 'oauth'
      ? { kind: 'oauth', scopes: $('#mcp-add-scopes').value.split(/\s+/).filter(Boolean),
          registration: reg,
          ...(d.auth === 'oauth' ? { issuer: d.issuer, tokenEndpoint: d.tokenEndpoint,
                                     ...(d.resource ? { resource: d.resource } : {}) } : {}),
          ...(reg === 'pre-registered' ? { clientId: $('#mcp-add-client-id').value.trim(),
                                           clientAuth: $('#mcp-add-client-auth').value } : {}) }
      : kind === 'header' ? { kind: 'header', header: $('#mcp-add-header').value.trim() || 'Authorization',
                              prefix: $('#mcp-add-prefix').value }
      : { kind: 'none' };
    const apiKey = kind === 'header' ? $('#mcp-add-key').value : undefined;
    const clientSecret = reg === 'pre-registered' ? $('#mcp-add-client-secret').value : undefined;
    const url = d.url || a.url;
    const r = await call('save', { expected: S.mcp.revision, name: a.name, url,
                                   transport: $('#mcp-add-transport').value,
                                   auth, enabled: false, roles: [], tools: {}, apiKey, clientSecret });
    if (!r.ok) { if (tab) tab.close(); toast(r.data.error || 'not saved', true); return; }
    await fetchMcp();
    if (kind === 'oauth') { await signIn(a.name, tab); return; }
    S.mcpAdd = null;
    await inspect(a.name);
    return;
  }
  if (what === 'copy-redirect') {
    const text = (S.mcp && S.mcp.redirectUri) || '';
    try { await navigator.clipboard.writeText(text); toast('redirect URI copied'); }
    catch (e) { toast(`copy it by hand: ${text}`, true); }
    return;
  }
  if (what === 'client-secret') {
    const svc = (S.mcp.services || []).find(s => s.name === name);
    const value = $('#mcp-client-secret').value;
    if (!value.trim()) { toast('type the client secret to store', true); return; }
    readEdit(name);
    const e = editFor(svc);
    const r = await call('save', { expected: S.mcp.revision, ...svc, description: e.description,
                                   usage: e.usage, roles: e.roles, tools: e.tools, clientSecret: value });
    const ok = r.ok && r.data.saved.credential !== false;
    toast(ok ? `${name}: client secret stored in the token store`
      : (r.data.saved || {}).credentialWhy || r.data.error || 'not stored', !ok);
    await fetchMcp();
    return;
  }
  if (what === 'add-stdio') {
    const a = S.mcpAdd;
    a.name = $('#mcp-add-name').value.trim();
    a.command = $('#mcp-add-command').value;
    a.env = $('#mcp-add-env').value;
    a.ack = $('#mcp-add-ack').checked;
    if (!/^[a-z0-9][a-z0-9_-]{0,47}$/.test(a.name)) { toast('name: lower-case letters, digits, - and _', true); return; }
    if ((S.mcp.services || []).some(s => s.name === a.name)) { toast(`a service is already named ${a.name}`, true); return; }
    if (!a.ack) { toast('acknowledge that this runs a program on this machine', true); return; }
    const lines = t => t.split('\n').map(l => l.trim()).filter(Boolean);
    const pairs = t => Object.fromEntries(lines(t).map(l => { const i = l.indexOf('='); return i < 1 ? [l, ''] : [l.slice(0, i).trim(), l.slice(i + 1)]; }));
    const literals = pairs(a.env);
    const secrets = pairs($('#mcp-add-secrets').value);
    const env = { ...literals };
    for (const k of Object.keys(secrets)) env[k] = { secret: true };
    const r = await call('save', { expected: S.mcp.revision, name: a.name, transport: 'stdio',
                                   command: lines(a.command), env, acknowledged: ['runs-program'],
                                   auth: { kind: 'none' }, enabled: false, roles: [], tools: {}, secrets });
    if (!r.ok) { toast(r.data.error || 'not saved', true); return; }
    S.mcpAdd = null;
    await fetchMcp();
    await inspect(a.name);
    return;
  }
  if (what === 'secrets') {
    const svc = (S.mcp.services || []).find(s => s.name === name);
    const secrets = {};
    document.querySelectorAll('[data-mcpsecret]').forEach(i => { if (i.value) secrets[i.dataset.mcpsecret] = i.value; });
    if (!Object.keys(secrets).length) { toast('type a value to store', true); return; }
    readEdit(name);
    const e = editFor(svc);
    const r = await call('save', { expected: S.mcp.revision, ...svc, description: e.description,
                                   usage: e.usage, roles: e.roles, tools: e.tools, secrets });
    toast(r.ok && r.data.saved.credential !== false ? `${name}: secrets stored in the token store`
      : (r.data.saved || {}).credentialWhy || r.data.error || 'not stored', !(r.ok && r.data.saved.credential !== false));
    await fetchMcp();
    return;
  }
  if (what === 'signin') { await signIn(name, signInTab()); return; }
  if (what === 'signout') {
    const r = await call('signout', { name });
    toast(r.ok ? `${name}: signed out — its tokens were removed` : 'sign-out failed', !r.ok);
    fetchMcp();
    return;
  }
  if (what === 'inspect') { readEdit(name); await inspect(name); return; }
  if (what === 'save') {
    readEdit(name);
    if (!arm(`save:${name}`)) return;
    await save(name);
    return;
  }
  if (what === 'enable') {
    if (!arm(`enable:${name}`)) return;
    const svc = (S.mcp.services || []).find(s => s.name === name);
    const r = await call('enable', { name, enabled: !svc.enabled, expected: S.mcp.revision });
    toast(r.ok ? `${name} ${svc.enabled ? 'disabled' : 'enabled'} — from the next launch` : r.data.error || 'not changed', !r.ok);
    fetchMcp();
    return;
  }
  if (what === 'remove') {
    if (!arm(`remove:${name}`)) return;
    const r = await call('remove', { name, expected: S.mcp.revision });
    toast(r.ok ? `${name} removed, with its stored credential` : r.data.error || 'not removed', !r.ok);
    S.mcpOpen = null; S.mcpEdit = null;
    fetchMcp();
  }
}

function wireMcp(render) {
  S.mcpRender = render;
  const body = $('#sbody');
  body.querySelectorAll('[data-mcpact]').forEach(btn =>
    btn.addEventListener('click', () => act(btn)));
  // an edit is read into the editor's copy as it is made, so a repaint
  // (the stream, a refetch) never takes it back
  body.querySelectorAll('[data-mcpdetail]').forEach(root => {
    const keep = () => readEdit(root.dataset.mcpdetail);
    root.addEventListener('input', keep);
    root.addEventListener('change', keep);
  });
  // + Add: the kind of service, and what was typed so far, survive a
  // repaint (secrets are not kept: they are typed again)
  body.querySelectorAll('[data-mcpauth]').forEach(radio =>
    radio.addEventListener('change', () => {
      if (!S.mcpAdd) return;
      S.mcpAdd.authKind = radio.dataset.mcpauth;
      rerender();
    }));
  const reg = body.querySelector('#mcp-add-registration');
  if (reg) reg.addEventListener('change', () => {
    if (!S.mcpAdd) return;
    S.mcpAdd.registration = reg.value;
    rerender();
  });
  body.querySelectorAll('[data-mcpkind]').forEach(radio =>
    radio.addEventListener('change', () => {
      if (!S.mcpAdd) return;
      S.mcpAdd.transport = radio.dataset.mcpkind;
      rerender();
    }));
  const add = body.querySelector('.mcpadd');
  if (add) add.addEventListener('input', ev => {
    const a = S.mcpAdd, t = ev.target;
    if (!a || !t || !t.id) return;
    if (t.id === 'mcp-add-name') a.name = t.value;
    if (t.id === 'mcp-add-url') a.url = t.value;
    if (t.id === 'mcp-add-command') a.command = t.value;
    if (t.id === 'mcp-add-env') a.env = t.value;
    if (t.id === 'mcp-add-ack') a.ack = t.checked;
    if (t.id === 'mcp-add-scopes') a.scopes = t.value;
    if (t.id === 'mcp-add-client-id') a.clientId = t.value;
  });
  if (add) add.addEventListener('change', ev => {
    const a = S.mcpAdd, t = ev.target;
    if (!a || !t || !t.id) return;
    if (t.id === 'mcp-add-transport') a.transportChoice = t.value;
    if (t.id === 'mcp-add-client-auth') a.clientAuth = t.value;
    if (t.id === 'mcp-add-prefix') a.prefix = t.value;
  });
}

export { fetchMcp, settingsMcp, wireMcp };
