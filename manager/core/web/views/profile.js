/* What a run may do, and what it is guaranteed to have read. */
import { agentOnTask } from '../app/data.js';
import { S } from '../app/state.js';
import { fetch } from '../lib/api.js';
import { $, esc } from '../lib/dom.js';
import { markScroll, restoreScroll } from '../lib/keep.js';
import { fmtShort } from '../lib/time.js';
import { planSheet } from './board.js';
import { actLabel, closeSheet, fireAgent, wireAction } from './card.js';

/* ── what a run may do, and what it is guaranteed to have read ─────────
   The profile preflight, on demand: the resolved policy for one card and
   one launch intent, read from the same resolver the launch rides. It is
   read-only — it resolves and hashes, and pins nothing — so opening it
   before a launch costs nothing and is the point.

   Three things are kept visually apart because conflating them is the
   mistake this exists to end: what is *configured*, what is actually
   *enforced* (and by whom — a prefix rule is not a sandbox), and what is
   merely asked for in the prompt or owed to a later gate. Hashes and the
   settings precedence are real but secondary, so they fold away. */

const PROFILE_INTENT_FOR = { 'in-progress': 'work', review: 'act-pr' };

/* Has a review come in on this card's PR? The card's own action slot
   reads the same answer: until one has, a review card offers ◔ review PR
   and not ↻ act on PR, so its launch check opens on Review. */
function reviewIsIn(task) {
  // the server's combined reading (`changes.card_verdict`, task 125)
  return !!((S.state.verdicts || {})[task.file] || {}).reviewIn;
}

function profileIntentFor(task) {
  if (task.stage === 'review' && !(task.pr && reviewIsIn(task))) return 'review';
  return PROFILE_INTENT_FOR[task.stage] || 'review';
}

/* The purposes, in the words Settings → Agents uses (task 77). A launch
   check offers the three a card can launch; `refine` is listed only where
   every purpose is — the board-wide configuration check. */
const INTENT_LABEL = { work: 'Implementation', 'act-pr': 'PR fixes',
                       review: 'Review', 'refine': 'Card refinement',
                       'reason': 'Orchestrator reasoning' };
const LAUNCH_INTENTS = ['work', 'act-pr', 'review'];

/* An input's readable status, as the row's own state. `pinned` is the
   strong one: bench holds a read-only copy, so the run's bytes cannot
   change under it. `resolved` is the pre-launch reading of the same file
   — validated and hashed, not yet copied. */
const INPUT_STATE = {
  pinned: ['pass', '✓', 'pinned read-only for the run'],
  resolved: ['pass', '✓', 'readable — pinned at launch'],
  missing: ['fail', '✕', 'not there'],
  unreadable: ['fail', '✕', 'cannot be read'],
  refused: ['fail', '✕', 'refused'],
  unresolved: ['none', '—', 'not resolved'],
};

/* `opts.handbook` adds the run's handbook summary after the rows (the
   Focus view's reading of a frozen run, with `opts.now`, the handbook as
   it reads today, kept beside it rather than merged into it). */
function inputRows(found, opts) {
  const items = found.context || [];
  const hb = opts && opts.handbook
    ? `<div class="lrows">${handbookPanel(found.handbook, opts.now)}` +
      `${mcpPanel(found.mcp, opts.mcpCalls)}</div>` : '';
  if (!items.length) {
    return `<div class="check-row none"><span class="glyph">—</span>` +
      `<span class="name">no approved context selected</span>` +
      `<span class="state">the run reads the repository it is in</span></div>` + hb;
  }
  return items.map(i => {
    let [cls, glyph, word] = INPUT_STATE[i.status] || INPUT_STATE.unresolved;
    // the handbook is guidance: one that did not land is a note, not a failure
    if (i.kind === 'handbook' && cls === 'fail') [cls, glyph, word] = ['none', '·', 'not delivered'];
    const need = i.required ? '' : ' · optional';
    return `<div class="check-row ${cls}" title="${esc(i.source)}">` +
      `<span class="glyph">${glyph}</span>` +
      `<span class="name">${esc(i.name)}</span>` +
      `<span class="state">${esc(word)}${need}</span></div>`;
  }).join('') + hb;
}

function grantRows(found) {
  const grants = found.commands || [];
  if (!grants.length) {
    return `<div class="check-row none"><span class="glyph">—</span>` +
      `<span class="name">no command grants</span>` +
      `<span class="state">this run may run nothing of the project's</span></div>`;
  }
  return grants.map(g =>
    `<div class="check-row" title="runs in the ${esc(g.root)} root">` +
    `<span class="glyph">$</span><span class="name">${esc(g.name)}</span>` +
    `<span class="state">${esc(g.prefix)}</span></div>`).join('');
}

function deniedRow(found) {
  const words = (found.denied || []).map(d => d.capability);
  const pub = found.publication || {};
  const allowed = ['commit', 'push', 'publish'].filter(k => pub[k]);
  return `<div class="prow"><span class="k">Blocked</span>` +
    `<span class="v">${esc(words.join(', ') || 'nothing named')}</span>` +
    `<span class="why">may ${esc(allowed.join(' and ') || 'change nothing')}</span></div>`;
}

/* Configured is not enforced, and the difference is the whole point. Each
   line names who answers for it; a prefix allow-rule says so in those
   words rather than borrowing the word "sandbox". */
function guaranteeLines(found) {
  const g = found.guarantees || {};
  const table = found.capabilities || {};
  const say = (list, lead) => (list || []).length
    ? `${lead}: ${list.map(n => `${n} (${(table[n] || {}).by || '—'})`).join(', ')}`
    : '';
  return [
    say(g.enforced, 'Enforced'),
    say(g.prefixMatched, 'Narrowed by prefix match, not confined'),
    say(g.pending, 'Asked for, enforced by nothing yet'),
    ...(g.promptOnly || []),
    g.caveat,
  ].filter(Boolean);
}

/* Where a run is meant to write is not where it is held. The intended
   scope and the OS isolation are two rows, and the second says plainly
   that nothing enforces it — read from the profile's own `isolation`, or,
   for a record frozen before that existed, from the capability table. */
function isolated(p) {
  if (p.isolation) return !!p.isolation.enforced;
  const cap = (p.capabilities || {})['filesystem-sandbox'] || {};
  return cap.enforcement === 'enforced';
}

function isolationLine(p) {
  if (p.isolation) return p.isolation.why;
  return isolated(p)
    ? 'filesystem-sandbox is enforced here'
    : 'not enforced — no filesystem-sandbox, so the writable scope is '
      + 'intended rather than a boundary';
}

/* Which existing action launches this purpose on this card, or why none
   does right now. The specs are the card's own — same label, same
   confirmation, same endpoint and the same `<file>::<label>` key — so
   the launch check reuses the card's arm-then-fire rather than adding a
   confirmation of its own, and an armed window is one window wherever
   the second click lands. The endpoint is sent the card and nothing the
   sheet resolved: the launch runs its own preflight again. */
function launchActionFor(task, intent) {
  if (agentOnTask(task.file))
    return { why: 'An agent is already working on this card. ‖ hold it first to launch another.' };
  if (intent === 'work') {
    if (task.stage !== 'in-progress')
      return { why: 'Implementation launches from in-progress/. Move the card there first.' };
    if (task.isPhase)
      return { why: 'A phase card is queued by moving it into To Do; the Orchestrator runs its members, whose work it is.' };
    const held = task.assignee && S.state.me && task.assignee !== S.state.me
      ? task.assignee : null;
    return { act: held
      ? { glyph: '▸', label: 'take over', confirm: `take from ${held}?`, busy: 'starting…',
          run: () => fireAgent(task, '/api/agent/start', { takeover: true }) }
      : { glyph: '▸', label: 'start work', confirm: 'start it?', busy: 'starting…',
          run: () => fireAgent(task, '/api/agent/start') } };
  }
  if (intent === 'act-pr') {
    if (task.stage !== 'review' || !task.pr)
      return { why: 'PR fixes need a card in review/ with an open PR.' };
    if (!reviewIsIn(task))
      return { why: 'PR fixes are offered once a review is in. Run ◔ review PR first.' };
    return { act: { glyph: '↻', label: 'act on PR', confirm: 'act on it?', busy: 'acting…',
                    run: () => fireAgent(task, '/api/agent/act-pr') } };
  }
  if (task.stage === 'review' && task.pr)
    return { act: { glyph: '◔', label: 'review PR', confirm: 'review it?', busy: 'reviewing…',
                    run: () => fireAgent(task, '/api/agent/review-pr') } };
  return { act: { glyph: '◔', label: 'still true?', confirm: 'check it?', busy: 'checking…',
                  run: () => fireAgent(task, '/api/agent/review') } };
}

/* The harness and model a launch of this purpose would ride, as the
   resolver gave them. An empty model is the harness's own default, and
   the page says so rather than naming a model nobody chose. */
function selectionRows(p) {
  const sel = p.selection;
  if (!sel) return [['Harness', 'not reported by this resolution', '']];
  const h = sel.harness || {}, m = sel.model || {};
  return [
    ['Harness', h.name || '—', h.inherited ? 'inherits the default' : (h.setting || '')],
    ['Model', m.value || 'harness default', m.value
      ? (m.inherited ? 'inherits the default' : (m.setting || ''))
      : 'bench passes no model; the vendor chooses'],
  ];
}

/* One left-aligned row: a short label, then its value wrapping in its
   own column. `copy` adds a labelled copy control for a path. */
function lrow(k, v, opts) {
  const o = opts || {};
  return `<div class="lrow${o.bad ? ' bad' : ''}"><span class="k">${esc(k)}</span>` +
    `<span class="v${o.mono === false ? ' prose' : ''}">${o.html ? v : esc(v)}` +
    (o.why ? `<small>${esc(o.why)}</small>` : '') + `</span>` +
    (o.copy ? copyButton(o.copy, k) : '') + `</div>`;
}

function copyButton(value, label) {
  return `<button class="chip2 ccopy" data-copy="${esc(value)}" ` +
    `aria-label="Copy ${esc(label)}">Copy</button>`;
}

/* The launch check: one card, one purpose, read from the resolvers the
   launch itself rides — `/api/plan` for where the work starts and what
   its PR targets, `/api/profile` for the harness, model, access and
   anything that stops it. Opening it fetches and resolves; it creates no
   branch, pins nothing and starts nothing, and it authorises nothing
   either: the launch below is the card's own action, which resolves and
   refuses again for itself. Launch readiness is its own question, so
   merge rules, Bench checks, CI and review stay on their own chips. */
async function profileSheet(task, intent) {
  intent = LAUNCH_INTENTS.includes(intent) ? intent : profileIntentFor(task);
  const wrap = $('#sheetwrap');
  if (!wrap.classList.contains('open')) S.sheetReturn = document.activeElement;
  const ref = task.number ? '#' + task.number : task.file;
  const head = (tail) =>
    `<div class="stitle"><span id="lc-title" tabindex="-1">Launch check</span>` +
    `<span class="mono">${esc(ref)} · ${esc(tail)}</span></div>`;
  const label = `launch check for ${ref}`;
  wrap.innerHTML = `<div class="sheet wide" role="dialog" aria-label="${esc(label)}">` +
    `${head(INTENT_LABEL[intent])}<p>Resolving…</p></div>`;
  wrap.classList.add('open');
  wrap.onclick = (e) => { if (e.target === wrap) closeSheet(); };

  const q = 'file=' + encodeURIComponent(task.file) +
            '&stage=' + encodeURIComponent(task.stage);
  // a relevance check reviews no branch, so it has no plan to show
  const wantsPlan = intent !== 'review' || !!task.pr;
  const read = async (url) => {
    try {
      const res = await fetch(url);
      return { ok: res.ok, data: await res.json() };
    } catch (e) {
      return { ok: false, data: { error: e.message || 'the board could not be asked' } };
    }
  };
  const [prof, plan] = await Promise.all([
    read('/api/profile?' + q + '&intent=' + encodeURIComponent(intent)),
    wantsPlan ? read('/api/plan?' + q) : Promise.resolve(null),
  ]);
  const p = prof.data.profile;
  const switcher = LAUNCH_INTENTS.map(key =>
    `<button class="chip2 ${key === intent ? 'accent' : ''}" data-intent="${key}" ` +
    `aria-pressed="${key === intent}">${esc(INTENT_LABEL[key])}</button>`).join('');
  if (!prof.ok || !p) {
    wrap.innerHTML = `<div class="sheet wide" role="dialog" aria-label="${esc(label)}">` +
      `${head(INTENT_LABEL[intent])}<div class="chiprow" role="group" ` +
      `aria-label="purpose">${switcher}</div>` +
      `<div class="cissue" role="alert"><b>Could not be checked</b>` +
      `<span>${esc(prof.data.error || 'the profile could not be resolved')}</span></div>` +
      `<div class="sbtns"><button id="sh-noprof">Close<small>Nothing was ` +
      `started, and nothing was pinned.</small></button></div></div>`;
    $('#sh-noprof').addEventListener('click', closeSheet);
    wrap.querySelectorAll('[data-intent]').forEach(btn =>
      btn.addEventListener('click', () => profileSheet(task, btn.dataset.intent)));
    return;
  }
  const pl = plan && plan.ok ? plan.data.plan : null;

  // What stops it, from either resolver, each with what to do about it.
  // The profile's diagnostics carry their remedy; the plan's refusals are
  // already sentences that name their way out.
  const stops = [];
  (p.diagnostics || []).forEach(d =>
    stops.push({ what: d.why || d.title, fix: d.remedy, code: d.code }));
  if (!(p.diagnostics || []).length)
    (p.blockers || []).forEach(b => stops.push({ what: b }));
  if (plan && !plan.ok)
    stops.push({ what: plan.data.error || 'the branch plan does not resolve',
                 fix: 'Open the branch plan (⌖) for the whole preflight.' });
  (pl && pl.blockers || []).forEach(b =>
    stops.push({ what: b, fix: 'Settle the card\'s branch headers, or ⌖ replan.' }));

  const pr = (S.state.prs || {})[task.file] || {};
  const rows = [
    lrow('Task', `${ref} — ${task.title}`, { mono: false }),
    lrow('Purpose', INTENT_LABEL[intent], { mono: false,
      why: intent === 'review'
        ? (task.pr ? 'PR review — the review intent, read-only'
                   : 'relevance check (◔ still true?) — the review intent, read-only')
        : `the ${intent} intent` }),
    ...selectionRows(p).map(([k, v, why]) => lrow(k, v, { why })),
  ];
  if (intent === 'review' && task.pr) {
    rows.push(lrow('Reviews', pr.head
      ? `PR head ${pr.head.slice(0, 12)}`
      : 'the PR head, read when the review starts',
      { why: 'pinned in a detached checkout of that commit at launch' }));
    if (pl) rows.push(lrow('PR target', pl.prBase, { why: pl.prSource }));
  } else if (intent === 'review') {
    rows.push(lrow('Reads', 'the application checkout',
      { mono: false, why: 'a relevance check pins nothing and reviews no branch' }));
  } else if (pl) {
    rows.push(
      // the branch a person chose (or the default), then the ref and
      // commit it resolved to — "HEAD" alone says nothing about where
      lrow('Starts from', pl.startBranch +
        (pl.startRef && pl.startRef !== pl.startBranch ? ` (${pl.startRef})` : '') +
        (pl.startCommit ? ` · ${pl.startCommit.slice(0, 9)}` : ''), { why: pl.source }),
      lrow('Branch', pl.branch, { why: pl.continuing
        ? 'already exists — the run continues on it' : 'cut when the run starts' }),
      lrow('PR target', pl.prBase, { why: pl.prSource }));
  }
  rows.push(
    lrow('Access', !(p.publication || {}).commit
      ? 'read-only — no edits, commits or pushes'
      : `edits and commits${(p.publication || {}).push ? ', pushes' : ''} in its worktree`,
      { mono: false }),
    lrow('Runs in', p.cwd.path || `the ${p.cwd.policy} root`, { why: `${p.cwd.policy} root` }),
    // a limitation stays beside the decision it qualifies
    lrow('Intended writes', (p.writable || []).map(w => w.path).join(', ') || 'nothing',
      { why: 'intended scope, not a boundary' }),
    lrow('OS isolation', isolated(p) ? 'enforced' : 'none enforced',
      { mono: false, why: isolationLine(p) }));

  const action = launchActionFor(task, intent);
  const next = stops.length
    ? `<div class="cissue" role="alert"><b>Blocked — this launch would be refused</b>` +
      stops.map(s => `<span>${esc(s.what)}</span>` +
        (s.fix ? `<span class="fix"><b>Fix:</b> ${esc(s.fix)}</span>` : '') +
        (s.code ? `<code>${esc(s.code)}</code>` : '')).join('') + `</div>`
    : action.act
      ? `<div class="lnext"><button class="primary" id="lc-launch" ` +
        `aria-label="${esc(action.act.glyph + ' ' + action.act.label)}">` +
        `<span class="g">${action.act.glyph}</span>` +
        `${actLabel(action.act.label, action.act.confirm, action.act.busy)}</button>` +
        `<small>Configuration allows this launch. It arms on the first click ` +
        `and starts on the second; the launch checks the branch and policy ` +
        `again, so this summary authorises nothing.</small></div>`
      : `<div class="lnext"><small>${esc(action.why)}</small></div>`;

  markScroll('v:sheet:launch', wrap.querySelector('.sheet'));
  wrap.innerHTML =
    `<div class="sheet wide" role="dialog" aria-label="${esc(label)}">` +
    head(stops.length ? 'blocked' : INTENT_LABEL[intent]) +
    `<div class="chiprow" role="group" aria-label="purpose">${switcher}</div>` +
    `<p class="cscope">${stops.length ? 'Blocked.' : 'Configuration valid for this launch.'} ` +
    `Checked ${esc(fmtShort(Date.now() / 1000))} against current settings. ` +
    `This is not proof the run will succeed.</p>` +
    next +
    `<div class="lrows">${rows.join('')}${handbookPanel(p.handbook)}${mcpPanel(p.mcp)}</div>` +
    `<p class="cscope">Launch only. Merge rules, Bench checks, CI and review ` +
    `are separate signals on the card.</p>` +
    `<details class="fold"><summary>Access details — commands, files and blocked capabilities</summary>` +
    `<div class="panel"><div class="phead"><span class="label">Commands it may run</span>` +
    `<span class="r">prefix rules</span></div>${grantRows(p)}</div>` +
    `<div class="panel"><div class="phead"><span class="label">Files it is given</span>` +
    `<span class="r">read-only</span></div>${inputRows(p)}</div>` +
    `<div class="prows">${deniedRow(p)}</div>` +
    `<pre>${esc(guaranteeLines(p).join('\n\n'))}</pre></details>` +
    (pl ? `<details class="fold"><summary>Branch plan details</summary>` +
      `<div class="lrows">` +
      lrow('Delivery', pl.delivery === 'pr' ? 'a PR is opened automatically' : 'local-only',
        { mono: false }) +
      (pl.notes || []).map(n => lrow('Note', n, { mono: false })).join('') +
      `</div><button class="chip2" id="lc-plan">⌖ open the branch plan</button></details>` : '') +
    `<details class="fold"><summary>Policy, revisions and provenance</summary>` +
    `<div class="lrows">` +
    lrow('Policy', p.source.kind === 'legacy' ? 'the legacy settings'
      : (p.source.identity || 'a profile document'), { why: p.source.describes || '' }) +
    `</div><pre>${esc(profileDetail(p))}` +
    `${p.selection && !p.selection.model.value ? '\nmodel       ' + p.selection.model.words : ''}` +
    `</pre></details>` +
    `<div class="sbtns"><button id="lc-again">Check again<small>Resolves the ` +
    `current settings again. Starts nothing.</small></button>` +
    `<button id="sh-noprof">Close<small>Nothing is written.</small></button></div></div>`;
  restoreScroll('v:sheet:launch', wrap.querySelector('.sheet'));
  $('#sh-noprof').addEventListener('click', closeSheet);
  $('#lc-again').addEventListener('click', () => profileSheet(task, intent));
  const toPlan = $('#lc-plan');
  if (toPlan) toPlan.addEventListener('click', () => planSheet(task));
  wrap.querySelectorAll('[data-intent]').forEach(btn =>
    btn.addEventListener('click', () => profileSheet(task, btn.dataset.intent)));
  const launch = $('#lc-launch');
  if (launch && action.act) {
    const act = action.act;
    wireAction(launch, `${task.file}::${act.label}`, { ...act,
      run: async () => {
        const ok = await act.run();
        if (ok !== false) closeSheet();
        return ok;
      } });
  }
  const t = $('#lc-title');
  if (t && !wrap.contains(document.activeElement)) t.focus();
}

/* The project handbook a run is (or was) given (task 203): one quiet
   line in neutral words, and the selection one fold away — which entries,
   at which revision, what was left out and why, and any diagnostic. It is
   guidance, so nothing here is drawn as a failure or an alert, and it says
   plainly that supplied bytes are not proof the run read or followed
   them. `now` is the handbook as it reads today, beside a frozen run's. */
const HANDBOOK_ITEM_WORD = {
  supplied: 'supplied', omitted: 'listed, not supplied', 'not-operative': 'indexed only',
  retired: 'indexed only', empty: 'no body text yet', missing: 'linked entry missing',
  duplicate: 'duplicate id', candidate: 'not yet selected',
};

function handbookLine(hb) {
  if (!hb) return 'not recorded for this run';
  const bits = [];
  if (hb.supplied) bits.push(`${hb.supplied} ${hb.supplied === 1 ? 'entry' : 'entries'} supplied`);
  if ((hb.omitted || []).length) bits.push(`${hb.omitted.length} listed, not supplied`);
  if ((hb.diagnostics || []).length)
    bits.push(`${hb.diagnostics.length} ${hb.diagnostics.length === 1 ? 'note' : 'notes'}`);
  if (hb.state === 'none') bits.push('nothing to supply; the run starts normally');
  if (hb.state === 'not-supplied' && hb.why) bits.push(hb.why);
  if (hb.supplied && hb.delivery) bits.push(hb.deliveryNote || hb.delivery);
  return bits.join(' · ');
}

function handbookDetail(hb, now) {
  if (!hb) return '';
  const lines = [];
  for (const s of hb.sections || []) {
    if (!(s.items || []).length) continue;
    lines.push(`${s.title}`);
    for (const i of s.items) {
      lines.push(`  ${HANDBOOK_ITEM_WORD[i.state] || i.state}  ${i.title || i.id}  ` +
        `(${i.id}${i.revision ? ' @ ' + i.revision.slice(0, 12) : ''})` +
        (i.note ? `\n      ${i.note}` : '') +
        (i.qualifications || []).map(q => `\n      qualified: ${q}`).join('') +
        (i.reason && !i.supplied ? `\n      ${i.reason}` : ''));
    }
  }
  if (!lines.length) lines.push('no entries are linked in the handbook');
  for (const d of hb.diagnostics || [])
    lines.push(`note  ${d.code}: ${d.message}` + (d.remedy ? `\n      ${d.remedy}` : ''));
  if (hb.sinceImplementation) lines.push(`since implementation: ${hb.sinceImplementation.message}`);
  if (hb.revision) lines.push(`handbook revision ${hb.revision} · Brain revision ${hb.brainRevision || '—'}`);
  if (hb.pinnedSha256) lines.push(`pinned sha256 ${hb.pinnedSha256.slice(0, 16)}`);
  if (hb.limits) lines.push(`limits ${hb.limits.bytes} bytes a run, ${hb.limits.entryBytes} an entry; ` +
    `read first: ${(hb.limits.order || []).join(', ')}`);
  if (now && now.revision !== hb.revision)
    lines.push(`today the handbook reads ${now.label.toLowerCase()} at revision ${now.revision}; ` +
               'this run keeps what it was given');
  if (hb.observed) lines.push(hb.observed);
  return lines.join('\n');
}

function handbookPanel(hb, now) {
  const label = hb ? hb.label : 'Not recorded';
  return `<div class="hbctx" data-state="${esc(hb ? hb.state : 'unknown')}">` +
    lrow('Handbook', label, { mono: false, why: handbookLine(hb) }) +
    (hb ? `<details class="fold"><summary>Handbook selection — entries, revisions, ` +
      `omissions</summary><pre>${esc(handbookDetail(hb, now))}</pre></details>` : '') +
    `</div>`;
}

/* The MCP services a run is (or would be) given through bench's gateway:
   the role its purpose maps to, each granted service and its tools by the
   name the run calls them, and what was left out and why. `calls` (the
   Focus reading of a frozen run) adds the gateway's audit of what the run
   actually called. Tokens are in no manifest, so none can be shown. */
const MCP_ROLE = { coding: 'Coding agent', reviewer: 'Reviewer', planning: 'Planning',
                   brain: 'Brain / knowledge' };

function mcpCallLine(c) {
  const when = c.at ? new Date(c.at * 1000).toISOString().slice(11, 19) : '--:--:--';
  const what = c.outcome === 'ok' || c.outcome === 'error'
    ? `${c.outcome}${c.ms != null ? ` · ${c.ms} ms` : ''}${c.bytes != null ? ` · ${c.bytes} B` : ''}`
    : `${c.outcome || '?'} (${c.code || 'no code'})`;
  return `${when}  ${c.service || '?'} / ${c.tool || '?'}  ${what}`;
}

function mcpPanel(m, calls) {
  if (!m) return '';
  const granted = m.services || [];
  const omitted = m.omitted || [];
  if (!granted.length && !omitted.length) return '';
  const role = MCP_ROLE[m.role] || m.role || 'no role';
  const tools = granted.reduce((n, s) => n + (s.tools || []).length, 0);
  const label = granted.length
    ? `${granted.length} service${granted.length === 1 ? '' : 's'}, ${tools} tool${tools === 1 ? '' : 's'}`
    : 'none granted';
  const why = `as ${role}` + (omitted.length ? ` · ${omitted.length} left out` : '') +
    ' · reached only through bench\'s MCP gateway';
  const fmt = m.toolName || '{server}__{tool}';
  const lines = [];
  for (const s of granted) {
    lines.push(`${s.name}${s.description ? ' — ' + s.description : ''}`);
    for (const t of s.tools || [])
      lines.push(`  ${fmt.replace('{server}', s.name).replace('{tool}', t.name)}  (${t.effect})`);
  }
  for (const o of omitted) lines.push(`left out: ${o.name} — ${o.why}`);
  let callsHtml = '';
  if (calls) {
    callsHtml = calls.length
      ? `<details class="fold"><summary>MCP calls — ${calls.length} recorded by the gateway</summary>` +
        `<pre>${esc(calls.map(mcpCallLine).join('\n'))}</pre>` +
        `<details class="fold"><summary>Argument previews (scrubbed)</summary>` +
        `<pre>${esc(calls.map(c => `${mcpCallLine(c)}\n    ${c.argsPreview || '(no arguments)'}` +
          (c.detail ? `\n    ${c.detail}` : '')).join('\n'))}</pre></details></details>`
      : lrow('MCP calls', 'no MCP calls', { mono: false, why: 'the gateway recorded none for this run' });
  }
  return `<div class="mcpctx">` +
    lrow('MCP services', label, { mono: false, why }) +
    (lines.length ? `<details class="fold"><summary>MCP services — tools and what was left out</summary>` +
      `<pre>${esc(lines.join('\n'))}</pre></details>` : '') +
    callsHtml + `</div>`;
}

/* The technical half: identities, hashes, where the policy came from. Real
   and checkable, and nobody reads it first — so it folds. Contents never
   appear here; the server's allowlist has none to send. */
function profileDetail(p) {
  const lines = [
    `policy      ${p.policyId}`,
    `revision    ${p.revision}`,
    `resolver    ${p.runner.module} v${p.runner.version} · schema v${p.v}`,
    `adapter     ${p.adapter.name}${p.adapter.version ? ' v' + p.adapter.version : ''}` +
      `${p.adapter.declared ? '' : ' (declares no capabilities)'}`,
    `source      ${p.source.kind}${p.source.identity ? ' · ' + p.source.identity : ''}` +
      ` · ${(p.source.revision || '').slice(0, 12)}`,
    `precedence  ${(p.source.precedence || []).join('  >  ')}`,
    `request     ${p.requestId || '—'}`,
  ];
  if (p.requires && p.requires.length)
    lines.push(`requires    ${p.requires.join(', ')}`);
  for (const i of p.context || []) {
    lines.push(`input       ${i.name}  ${i.source}  ${i.revision || '—'}  ` +
               `sha256 ${(i.sha256 || '').slice(0, 16)}`);
    if (i.why) lines.push(`            ${i.why}`);
    if (i.remedy) lines.push(`            remedy: ${i.remedy}`);
  }
  if (p.bundle) lines.push(`bundle      ${p.bundle.path}`);
  for (const v of p.verify || [])
    lines.push(`verify      ${v.name} — ${v.status}: ${v.why}`);
  for (const v of p.prepare || [])
    lines.push(`prepare     ${v.name} — ${v.status}: ${v.why}`);
  for (const c of p.uiCommands || [])
    lines.push(`ui command  ${c.name} — ${c.why}`);
  return lines.join('\n');
}

export {
  copyButton, deniedRow, grantRows, guaranteeLines, handbookDetail, handbookLine,
  handbookPanel, INPUT_STATE, inputRows, mcpCallLine, mcpPanel,
  INTENT_LABEL, isolated, isolationLine, LAUNCH_INTENTS, launchActionFor,
  lrow, PROFILE_INTENT_FOR, profileDetail, profileIntentFor, profileSheet,
  reviewIsIn, selectionRows
};
