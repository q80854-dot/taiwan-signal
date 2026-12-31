/* 無障礙自動掃描（2027-01-01）：只看畫面上看得到的元素，回傳 [[種類, 元素, 說明]…]。
   tests/a11y_0101.py 逐頁執行；規則依 WCAG 2.2 AA：名稱（4.1.2、1.1.1）、對比（1.4.3）、鍵盤（2.1.1、2.4.3）、關聯（1.3.1）。 */
(root) => {
  const out = [], R = root || document.body, add = (k, e, t) => out.push([k, nm(e), String(t || '').replace(/\s+/g, ' ').trim().slice(0, 40)]);
  const nm = e => (e.closest('[id]') && e.closest('[id]') !== e ? '#' + e.closest('[id]').id + ' ' : '') + e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') +
    (typeof e.className === 'string' && e.className ? '.' + e.className.trim().split(/\s+/).slice(0, 2).join('.') : '');
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 1 && r.height > 1 && e.checkVisibility({ visibilityProperty: true, opacityProperty: true }); };
  const hid = e => !!e.closest('[aria-hidden="true"],[inert]');
  const byId = s => (s || '').split(/\s+/).filter(Boolean).map(i => document.getElementById(i)).filter(Boolean).map(x => x.textContent).join(' ').trim();
  const text = e => { let s = ''; for (const n of e.childNodes) { if (n.nodeType === 3) s += n.data; else if (n.nodeType === 1 && n.getAttribute('aria-hidden') !== 'true' && getComputedStyle(n).display !== 'none') s += n.getAttribute('aria-label') || n.getAttribute('alt') || text(n); } return s; };
  const name = e => (byId(e.getAttribute('aria-labelledby')) || e.getAttribute('aria-label') || (e.labels && [...e.labels].map(text).join(' ')) || (/^(INPUT|SELECT|TEXTAREA)$/.test(e.tagName) ? (/^(submit|button|reset)$/.test(e.type) ? e.value : '') : text(e)) || e.getAttribute('title') || e.getAttribute('alt') || '').trim();
  const FOC = 'a[href],button,input:not([type=hidden]),select,textarea,summary,[tabindex],[role=button],[role=tab],[role=switch],[role=checkbox]';
  for (const e of R.querySelectorAll(FOC)) {
    if (!vis(e)) continue;
    if (hid(e)) { if (!e.closest('[inert]') && e.tabIndex >= 0 && !e.disabled) add('隱藏卻可聚焦', e, e.textContent); continue; }
    if (e.matches('[tabindex]:not(button):not(a):not(input):not([role])')) continue;      /* 只是可以捲動或接收焦點的容器 */
    if (!name(e)) add('沒有名稱', e, e.getAttribute('placeholder') || e.innerHTML);
    if (e.tabIndex > 0) add('自訂聚焦順序', e, e.tabIndex);
    const p = e.parentElement && e.parentElement.closest('a[href],button,[role=button]'); if (p && e.matches('a[href],button,input,select,textarea')) add('可點的包在可點的裡面', e, e.textContent);
  }
  for (const e of R.querySelectorAll('[onclick]')) if (vis(e) && !hid(e) && !e.matches(FOC + ',label,option,dialog') && !e.querySelector(FOC)) add('只能用滑鼠點', e, e.textContent);
  for (const e of R.querySelectorAll('img')) if (vis(e) && !e.hasAttribute('alt') && !hid(e)) add('圖片沒有說明', e, e.src.slice(0, 30));
  for (const e of R.querySelectorAll('svg[role=img],canvas')) if (vis(e) && !hid(e) && !name(e) && !(e.tagName === 'CANVAS' && e.closest('[aria-label],[role=img]'))) add('圖形沒有說明', e, '');
  const ids = {}; for (const e of document.querySelectorAll('[id]')) ids[e.id] = (ids[e.id] || 0) + 1; for (const k in ids) if (ids[k] > 1 && R.querySelector('#' + CSS.escape(k))) add('編號重複', document.getElementById(k), ids[k]);
  for (const a of ['aria-labelledby', 'aria-describedby']) for (const e of R.querySelectorAll('[' + a + ']')) if (vis(e)) for (const i of e.getAttribute(a).split(/\s+/)) if (i && !document.getElementById(i)) add('關聯對象不存在', e, a + '=' + i);
  for (const t of R.querySelectorAll('table')) if (vis(t) && !hid(t) && t.rows.length > 1 && !t.querySelector('th') && !t.matches('[role=presentation]')) add('表格沒有標題格', t, t.textContent);
  /* 對比：底色逐層合成；有底圖、漸層、半透明外層的不判斷 */
  const P = c => { const m = (c || '').match(/[\d.]+/g); if (!m) return null; const a = m.map(Number); return /^color\(srgb/.test(c) ? [a[0] * 255, a[1] * 255, a[2] * 255, a[3] ?? 1] : /^rgb/.test(c) ? [a[0], a[1], a[2], a[3] ?? 1] : null; };
  const mix = (f, b) => [0, 1, 2].map(i => f[i] * f[3] + b[i] * (1 - f[3])).concat(1), L = c => { const f = c.slice(0, 3).map(v => (v /= 255) <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4); return .2126 * f[0] + .7152 * f[1] + .0722 * f[2]; };
  const under = x => ['::before', '::after'].some(q => { const s = getComputedStyle(x, q); return s.content !== 'none' && s.content !== 'normal' && s.position === 'absolute' && (P(s.backgroundColor) || [0, 0, 0, 0])[3] > 0 && parseFloat(s.width) >= x.clientWidth * .9 && parseFloat(s.height) >= x.clientHeight * .9; });      /* 底色畫在偽元素上 */
  const bgOf = e => { const st = []; for (let x = e; x; x = x.parentElement) { const s = getComputedStyle(x); if (s.backgroundImage !== 'none' || +s.opacity < 1 || under(x)) return null; const c = P(s.backgroundColor); if (!c) return null; if (c[3] > 0) st.push(c); if (c[3] >= 1) break; } if (!st.length || st[st.length - 1][3] < 1) st.push([255, 255, 255, 1]); return st.reduceRight((b, f) => mix(f, b)); };
  const seen = new Set(), chk = (e, col, t, k) => { const s = getComputedStyle(e), b = bgOf(e), c = P(col); if (!b || !c) return; const f = mix(c, b), a = L(f), d = L(b), r = (Math.max(a, d) + .05) / (Math.min(a, d) + .05), z = parseFloat(s.fontSize), big = z >= 24 || z >= 18.66 && +s.fontWeight >= 700; if (r < (big ? 3 : 4.5) - .02) { const key = nm(e) + k; if (!seen.has(key)) { seen.add(key); add(k, e, r.toFixed(2) + ' ' + t); } } };
  const w = document.createTreeWalker(R, 4); while (w.nextNode()) { const n = w.currentNode, e = n.parentElement; if (!n.data.trim() || !e || e.closest('svg,script,style,option,noscript') || !vis(e) || hid(e) || e.closest(':disabled,[aria-disabled=true]')) continue; chk(e, getComputedStyle(e).color, n.data, '文字對比不足'); }
  for (const e of R.querySelectorAll('input[placeholder],textarea[placeholder]')) if (vis(e) && !e.value && !e.disabled) chk(e, getComputedStyle(e, '::placeholder').color, e.placeholder, '提示字對比不足');
  return out;
}
