/* Chat panel (phase 3): "Ask the data / Veriye sor" drawer on every page.
   Sends the conversation to the backend (site/config.js) with Basic auth; shows the answer and a
   Sources line built from the tool calls the backend returns. Language follows <html lang>.
   Login is kept in sessionStorage only (cleared when the tab closes). */
(function () {
  'use strict';
  const CFG = window.WS_CHAT_CONFIG || {};
  const I18N = window.WS_I18N || { en: {} };
  const SS_AUTH = 'ws_chat_auth', SS_LOG = 'ws_chat_log';
  const lang = () => (document.documentElement.lang === 'tr' ? 'tr' : 'en');
  const t = (k, p) => {
    let s = (I18N[lang()] && I18N[lang()][k]) ?? I18N.en[k] ?? k;
    if (p) for (const [a, b] of Object.entries(p)) s = s.replaceAll('{' + a + '}', b);
    return s;
  };
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const ss = {
    get(k) { try { return sessionStorage.getItem(k); } catch (e) { return null; } },
    set(k, v) { try { sessionStorage.setItem(k, v); } catch (e) { /* private mode: keep in memory only */ } },
    del(k) { try { sessionStorage.removeItem(k); } catch (e) { /* ignore */ } },
  };

  let auth = ss.get(SS_AUTH);
  let log = [];                       // [{role, content, tool_calls?, error?}]
  try { log = JSON.parse(ss.get(SS_LOG) || '[]'); } catch (e) { log = []; }
  let busy = false, open = false;

  // ------------------------------------------------------------------ DOM
  const fab = document.createElement('button');
  fab.type = 'button'; fab.className = 'chat-fab'; fab.id = 'chat-fab';
  const drawer = document.createElement('aside');
  drawer.className = 'chat'; drawer.id = 'chat'; drawer.setAttribute('aria-hidden', 'true');
  drawer.setAttribute('role', 'dialog');
  document.body.append(fab, drawer);

  function shell() {
    fab.innerHTML = `<span aria-hidden="true">💬</span> ${esc(t('chat_open'))}`;
    fab.setAttribute('aria-expanded', String(open));
    drawer.setAttribute('aria-label', t('chat_title'));
    drawer.innerHTML = `
      <header class="chat-head">
        <div><div class="chat-title">${esc(t('chat_title'))}</div><div class="chat-sub">${esc(t('chat_sub'))}</div></div>
        <div class="chat-head-btns">
          <button type="button" class="chat-clear" data-act="clear" title="${esc(t('chat_clear'))}">${esc(t('chat_clear'))}</button>
          <button type="button" class="chat-close" data-act="close" aria-label="${esc(t('chat_close'))}">✕</button>
        </div>
      </header>
      <div class="chat-body" id="chat-body" aria-live="polite"></div>
      <div class="chat-foot" id="chat-foot"></div>`;
    body(); foot();
  }

  function body() {
    const el = drawer.querySelector('#chat-body');
    if (!el) return;
    let h = '';
    if (!CFG.url) h += `<div class="chat-err">${esc(t('chat_no_backend'))}</div>`;
    if (!log.length) {
      h += `<p class="chat-intro">${esc(t('chat_intro'))}</p><div class="chat-chips">` +
        [1, 2, 3].map((i) => `<button type="button" class="chat-chip" data-q="${esc(t('chat_ex' + i))}">${esc(t('chat_ex' + i))}</button>`).join('') +
        '</div>';
    }
    for (const m of log) {
      if (m.role === 'user') h += `<div class="msg msg-user">${esc(m.content)}</div>`;
      else if (m.error) h += `<div class="msg msg-err">${esc(m.content)}</div>`;
      else h += `<div class="msg msg-bot">${md(m.content)}${sources(m.tool_calls)}</div>`;
    }
    if (busy) h += `<div class="msg msg-bot msg-wait"><span class="dots"><i></i><i></i><i></i></span> ${esc(t('chat_wait'))}</div>`;
    el.innerHTML = h;
    el.scrollTop = el.scrollHeight;
  }

  function foot() {
    const el = drawer.querySelector('#chat-foot');
    if (!el) return;
    if (!auth) {
      el.innerHTML = `<form class="chat-login" id="chat-login">
          <div class="chat-login-t">${esc(t('chat_login'))}</div>
          <label>${esc(t('chat_user'))}<input name="u" autocomplete="username" required></label>
          <label>${esc(t('chat_pass'))}<input name="p" type="password" autocomplete="current-password" required></label>
          <button type="submit" class="chat-send">${esc(t('chat_login_btn'))}</button>
        </form>`;
      return;
    }
    el.innerHTML = `<form class="chat-form" id="chat-form">
        <textarea id="chat-q" rows="2" maxlength="${CFG.maxQuestion || 500}" placeholder="${esc(t('chat_ph'))}" ${busy ? 'disabled' : ''}></textarea>
        <button type="submit" class="chat-send" ${busy ? 'disabled' : ''}>${esc(t('chat_send'))}</button>
      </form>
      <div class="chat-fine"><span>${esc(t('chat_fine'))}</span><button type="button" class="chat-logout" data-act="logout">${esc(t('chat_logout'))}</button></div>`;
  }

  // ------------------------------------------------------------------ answer text and sources
  function md(s) {
    // tiny, safe renderer: escape first, then tables, bullets and **bold**
    const lines = esc(s).split('\n');
    let out = '', i = 0;
    const inline = (x) => x.replace(/\*\*(.+?)\*\*/g, '<b>$1</b>');
    while (i < lines.length) {
      const l = lines[i];
      if (/^\s*\|.*\|\s*$/.test(l)) {
        const rows = [];
        while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) rows.push(lines[i++]);
        const cells = rows.filter((r) => !/^\s*\|[\s:|-]+\|\s*$/.test(r)).map((r) => r.trim().slice(1, -1).split('|').map((c) => inline(c.trim())));
        out += '<div class="chat-tw"><table>' + cells.map((r, k) => '<tr>' + r.map((c) => (k ? `<td>${c}</td>` : `<th>${c}</th>`)).join('') + '</tr>').join('') + '</table></div>';
        continue;
      }
      if (/^\s*[-•*]\s+/.test(l)) {
        out += '<ul>';
        while (i < lines.length && /^\s*[-•*]\s+/.test(lines[i])) out += `<li>${inline(lines[i++].replace(/^\s*[-•*]\s+/, ''))}</li>`;
        out += '</ul>';
        continue;
      }
      out += l.trim() ? `<p>${inline(l)}</p>` : '';
      i++;
    }
    return out;
  }

  function plainInput(tool, inp) {
    const parts = [];
    for (const [k, v] of Object.entries(inp || {})) {
      if (v === null || v === undefined || v === '') continue;
      if (k === 'has_store') parts.push(t(v === 'no' ? 'src_no_store' : v === 'yes' ? 'src_has_store' : 'src_any_store'));
      else if (k === 'sort_by') parts.push(t('src_sorted', { s: t('src_sort_' + v) }));
      else if (k === 'flag') parts.push(t('src_flag_' + v));
      else if (k === 'limit' || k === 'n') parts.push(t('src_top', { n: v }));
      else if (k.endsWith('_pct')) parts.push(t('src_' + k, { v: (v > 0 ? '+' : '') + v }));
      else parts.push(String(v));
    }
    return parts;
  }

  function sources(calls) {
    if (!calls || !calls.length) return `<div class="chat-src">${esc(t('chat_src_none'))}</div>`;
    const items = calls.map((c) => {
      const words = plainInput(c.tool, c.input);
      return `<li><code>${esc(c.tool)}</code>${words.length ? ' · ' + esc(words.join(' · ')) : ''}${c.source ? ' · <span class="src-file">' + esc(c.source) + '</span>' : ''}</li>`;
    }).join('');
    return `<details class="chat-src" open><summary>${esc(t('chat_sources'))}</summary><ul>${items}</ul></details>`;
  }

  // ------------------------------------------------------------------ sending
  function save() { ss.set(SS_LOG, JSON.stringify(log.slice(-30))); }

  async function ask(q) {
    q = (q || '').trim().slice(0, CFG.maxQuestion || 500);
    if (!q || busy) return;
    if (!CFG.url) { log.push({ role: 'assistant', error: true, content: t('chat_no_backend') }); body(); return; }
    log.push({ role: 'user', content: q });
    busy = true; save(); body(); foot();
    const hist = log.filter((m) => !m.error).map((m) => ({ role: m.role, content: m.content }));
    const messages = hist.slice(-((CFG.maxHistory || 10) + 1));
    while (messages.length && messages[0].role !== 'user') messages.shift();
    let res, data;
    try {
      res = await fetch(CFG.url, {
        method: 'POST',
        headers: { 'content-type': 'application/json', authorization: 'Basic ' + auth },
        body: JSON.stringify({ messages, lang: lang() }),
      });
      data = await res.json().catch(() => ({}));
    } catch (e) {
      res = null;
    }
    busy = false;
    if (res && res.ok && data && typeof data.answer === 'string') {
      log.push({ role: 'assistant', content: data.answer, tool_calls: data.tool_calls || [] });
    } else {
      const code = !res ? 'down' : res.status === 401 ? 'auth' : res.status === 429 ? 'rate' : res.status === 400 ? 'bad' : 'down';
      if (code === 'auth') { auth = null; ss.del(SS_AUTH); log.pop(); }
      log.push({ role: 'assistant', error: true, content: t('chat_err_' + code) });
    }
    save(); body(); foot();
    const ta = drawer.querySelector('#chat-q'); if (ta) ta.focus();
  }

  // ------------------------------------------------------------------ events
  function setOpen(v) {
    open = v;
    drawer.classList.toggle('open', v);
    drawer.setAttribute('aria-hidden', String(!v));
    document.body.classList.toggle('chat-on', v);
    fab.setAttribute('aria-expanded', String(v));
    if (v) {
      const f = drawer.querySelector('#chat-q') || drawer.querySelector('#chat-login input');
      if (f) setTimeout(() => f.focus(), 50);
    }
  }
  fab.addEventListener('click', () => setOpen(!open));
  drawer.addEventListener('click', (e) => {
    const b = e.target.closest('button');
    if (!b) return;
    if (b.dataset.act === 'close') setOpen(false);
    else if (b.dataset.act === 'clear') { log = []; save(); body(); }
    else if (b.dataset.act === 'logout') { auth = null; ss.del(SS_AUTH); foot(); }
    else if (b.dataset.q) {
      if (!auth) { const u = drawer.querySelector('#chat-login input'); if (u) u.focus(); return; }
      ask(b.dataset.q);
    }
  });
  drawer.addEventListener('submit', (e) => {
    e.preventDefault();
    if (e.target.id === 'chat-login') {
      const f = new FormData(e.target);
      const raw = String(f.get('u')).trim() + ':' + String(f.get('p'));
      auth = btoa(String.fromCharCode(...new TextEncoder().encode(raw)));
      ss.set(SS_AUTH, auth);
      foot();
      const q = drawer.querySelector('#chat-q'); if (q) q.focus();
    } else if (e.target.id === 'chat-form') {
      const ta = drawer.querySelector('#chat-q');
      const q = ta.value; ta.value = '';
      ask(q);
    }
  });
  drawer.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey && e.target.id === 'chat-q') { e.preventDefault(); drawer.querySelector('#chat-form').requestSubmit(); }
    if (e.key === 'Escape') setOpen(false);
  });
  new MutationObserver(shell).observe(document.documentElement, { attributes: true, attributeFilter: ['lang'] });
  shell();
  window.WS_CHAT = { open: () => setOpen(true), ask, _state: () => ({ log, auth: !!auth, busy }) };
})();
