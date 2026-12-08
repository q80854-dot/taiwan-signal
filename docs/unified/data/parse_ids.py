import re, json, sys, hashlib
F = sys.argv[1]
raw = open(F, 'rb').read()
txt = raw.decode('utf-8')
L = txt.split('\n')
items = {}
def add(i, wp, pri, cat, req, acc, extra=None):
    assert i not in items, ("dup", i)
    items[i] = dict(id=i, wp=wp, pri=pri, cat=cat, req=req.strip(), acc=acc.strip(), extra=extra or "")
sec = None
for n, l in enumerate(L, 1):
    if l.startswith('### A.2'): sec = 'A2'
    elif l.startswith('### A.3'): sec = 'A3'
    elif l.startswith('### A.4'): sec = 'A4'
    elif l.startswith('## 最終執行指示'): sec = None
    if sec == 'A2':
        m = re.match(r'^\| ([A-Z]\d{2}) \| (W\d{2}) \| (P\d) \| ([^|]*)\| ([^|]*)\| ([^|]*)\|', l)
        if m: add(m[1], m[2], m[3], '118', m[5], m[6], m[4].strip())
    elif sec == 'A3':
        if re.match(r'^\| V\d{2} ', l):
            c = [x.strip() for x in l.strip().strip('|').split('|')]
            i, pri = c[0].split(' ', 1)
            add(i, c[1], pri, '50', c[3], c[4] if len(c) > 4 else '', c[2] + (" ｜原對應：" + c[5] if len(c) > 5 else ''))
    elif sec == 'A4':
        m = re.match(r'^#### (TS-\d{3})｜([^｜]+)｜([^｜]+)｜主包 (W\d{2})', l)
        if m:
            # collect bullets until next heading
            body = []
            k = n
            while k < len(L) and not L[k].startswith('####') and not L[k].startswith('## '):
                body.append(L[k]); k += 1
            b = '\n'.join(body)
            g = lambda key: (re.search(r'- ' + key + r'：(.*)', b) or [None, ''])[1]
            add(m[1], m[4], m[2], '62', g('修正'), g('驗收'), m[3] + " ｜位置：" + g('位置') + " ｜觀察：" + g('觀察'))
        if re.match(r'^\| TS-\d{3} ', l):
            c = [x.strip() for x in l.strip().strip('|').split('|')]
            i, pri = c[0].split(' ', 1)
            if len(c) >= 5: add(i, c[1], pri, '62', c[3], c[4], c[2])
            elif len(c) == 4: add(i, c[1], pri, '62', c[3], '', c[2])
            else: add(i, c[1], pri, '62', c[2], '', '')
# W section declared IDs
wdecl = {}
cur = None
for l in L:
    m = re.match(r'^### (W\d{2})｜(.*)', l)
    if m: cur = m[1]; wdecl[cur] = {'title': m[2], 'ids': []}
    m2 = re.match(r'^- 原始 ID：(.*)', l)
    if m2 and cur:
        wdecl[cur]['ids'] = [x.strip().rstrip('。') for x in m2[1].split(',')]
cnt = {c: sum(1 for v in items.values() if v['cat'] == c) for c in ('118', '50', '62')}
print("counts", cnt, "total", len(items))
declared = {}
for w, d in wdecl.items():
    for i in d['ids']:
        declared.setdefault(i, []).append(w)
probs = []
for i, v in items.items():
    if declared.get(i) != [v['wp']]:
        probs.append((i, v['wp'], declared.get(i)))
extra_decl = [i for i in declared if i not in items]
print("W sections:", len(wdecl), "mismatch:", probs[:20], "declared-not-in-appendix:", extra_decl)
json.dump({'sha256': hashlib.sha256(raw).hexdigest(), 'items': items, 'wp': wdecl}, open(sys.argv[2], 'w'), ensure_ascii=False, indent=1)
print("sha256", hashlib.sha256(raw).hexdigest())
