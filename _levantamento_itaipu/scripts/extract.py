import sys,re,glob,os,csv,json,unicodedata,pdfplumber
BASE='/tmp/itaipu-fontes'
CID=re.compile(r'\(cid:(\d+)\)')
def dec(s):
    if s is None: return ''
    return CID.sub(lambda m: chr(int(m.group(1))), s)
def na(s): return unicodedata.normalize('NFKD',s).encode('ascii','ignore').decode().lower()
def flat(s): return ' '.join(s.split())
man={ (o['kind'],'%d-%02d'%(o['ano'],o['mes'])):o for o in json.load(open(BASE+'/manifest.json'))}

CONV_FIELDS=[('tipo',['tipo']),('numero',['n do conv','no do conv']),('objeto',['objeto']),('prazo',['prazo']),
 ('conveniado',['conveniad']),('contrapartida',['valor de']),('valor_itaipu',['valor itaipu']),('valor_total',['valor total','valor']),('autorizacao',['autoriza'])]
PATR_FIELDS=[('numero',['numero do instr']),('objeto',['objeto']),('patrocinada',['patrocinad']),('valor',['valor do patr']),('autorizacao',['decisao'])]

def header_map(row,fields):
    m=[];cur=None
    for c in row:
        h=na(flat(dec(c))).replace('º','').replace('°','')
        h=h.replace('n do','n do').replace('nº','n')
        f=None
        if h:
            for name,keys in fields:
                if any(h.startswith(k) or (k in h and len(k)>5) for k in keys):
                    f=name;break
            # 'valor itaipu' before generic valor
            if h.startswith('valor itaipu'): f='valor_itaipu'
            if f is None: f='?'+h
        cur=f if f else cur
        m.append(cur)
    return m
def is_header(row):
    cells=[na(flat(dec(c))) for c in row if c and flat(dec(c))]
    j=' '.join(cells)
    return bool(cells) and (cells[0].startswith('tipo') or cells[0].startswith('numero do')) and 'objeto' in j and len(j)<400
def is_title(row):
    cells=[flat(dec(c)) for c in row if c and flat(dec(c))]
    return len(cells)<=1

import itertools
NUMRE=re.compile(r'\d{10}|JD|^\s*$')
AUTRE=re.compile(r'(DET|RDE|RCA|AUT|RD|n[aã]o se aplica)',re.I)
MONRE=re.compile(r'R\s?\$|sem altera|n[aã]o se aplica|^\s*$|de\s*para',re.I)
def align(hm,blanks,n,tb):
    k=len(hm)-n; best=None
    for combo in itertools.combinations(blanks,k):
        cand=[h for i,h in enumerate(hm) if i not in combo]
        sc=0
        for row in tb:
            for c,h in zip(row,cand):
                v=flat(dec(c))
                if not v: continue
                if h=='numero': sc+= 1 if re.search(r'\d{10}|JD',v) else -1
                elif h=='autorizacao': sc+= 1 if AUTRE.search(v) else -1
                elif h in('valor_total','valor_itaipu','contrapartida'): sc+= 1 if MONRE.search(v) else -1
                elif h=='conveniado': sc+= -1 if re.search(r'R\s?\$|^de\s*para$',v,re.I) else 1
        if best is None or sc>best[0]: best=(sc,cand)
    return best[1] if best else hm
def extract(kind):
    fields=CONV_FIELDS if kind=='conv' else PATR_FIELDS
    out=[];log=[]
    for f in sorted(glob.glob(f'{BASE}/{kind}/*.pdf')):
        ym=os.path.basename(f)[:-4]; ano,mes=map(int,ym.split('-'))
        hdrs={}; last=None; n=0; issues=[]
        try:
            with pdfplumber.open(f) as p:
                for pi,pg in enumerate(p.pages):
                    for tb in pg.extract_tables():
                        tb_hm=None
                        for row in tb:
                            if not any(c and c.strip() for c in row): continue
                            if is_title(row): continue
                            if is_header(row):
                                last=header_map(row,fields); hdrs[len(row)]=last
                                lastblank=[i for i,c in enumerate(row) if not flat(dec(c))]; continue
                            hm=hdrs.get(len(row))
                            if hm is None and last is not None and len(row)<len(last):
                                if tb_hm is None or len(tb_hm)!=len(row): tb_hm=align(last,lastblank,len(row),tb)
                                hm=tb_hm; issues.append('alinhado sem cabeçalho')
                            hm=hm or last
                            if hm is None: issues.append('linha sem cabeçalho'); continue
                            if len(hm)!=len(row): issues.append(f'ncols {len(row)}!=hdr {len(hm)}')
                            rec={k:'' for k,_ in fields}
                            for c,h in zip(row,hm):
                                if h is None: continue
                                v=dec(c).strip()
                                if not v: continue
                                key=h if h in rec else None
                                if key is None: issues.append('col desconhecida '+h); continue
                                rec[key]=(rec[key]+'\n'+v) if rec[key] else v
                            rec.update(ano=ano,mes=mes,arquivo=ym+'.pdf',pagina=pi+1,url=man[(kind,ym)]['url'])
                            out.append(rec); n+=1
        except Exception as e:
            issues.append('ERRO '+repr(e))
        log.append(dict(arquivo=ym,linhas=n,problemas=sorted(set(issues))))
    return out,log

if __name__=='__main__':
    kind=sys.argv[1]
    rows,log=extract(kind)
    json.dump(dict(rows=rows,log=log),open(f'{BASE}/raw_{kind}.json','w'),ensure_ascii=False)
    print(kind,'linhas',len(rows))
    for l in log:
        if l['problemas'] or l['linhas']==0: print(l)
