import re,sys,json,unicodedata,urllib.parse
M={'janeiro':1,'fevereiro':2,'marco':3,'abril':4,'maio':5,'junho':6,'julho':7,'agosto':8,'setembro':9,'outubro':10,'novembro':11,'dezembro':12}
def na(s): return unicodedata.normalize('NFKD',s).encode('ascii','ignore').decode().lower()
out=[];seen=set()
for line in open(sys.argv[1],encoding='utf-8'):
    if ' | ' not in line: continue
    t,_,h=line.rstrip('\n').rpartition(' | '); t=t.strip(); h=h.strip()
    if not h.lower().endswith('.pdf'): continue
    u=h if h.startswith('http') else 'https://www.itaipu.gov.br'+h
    hl=na(urllib.parse.unquote(h))
    m=re.search(r'(janeiro|fevereiro|marco|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro) de\s*(\d{4})?',na(t))
    if 'convenios celebrados' in na(t): kind='conv'
    elif 'patrocin' in hl and m: kind='patr'
    else: continue
    if not m: continue
    yr=m.group(2)
    if not yr:
        y=re.search(r'(20\d\d)',hl); yr=y.group(1) if y else None
    key=(kind,u)
    if key in seen: continue
    seen.add(key); out.append(dict(kind=kind,ano=int(yr),mes=M[m.group(1)],url=u,label=t))
json.dump(out,open(sys.argv[2],'w'),ensure_ascii=False,indent=0)
from collections import Counter
print(Counter(o['kind'] for o in out))
