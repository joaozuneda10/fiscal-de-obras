import json,re,csv,unicodedata,collections
B='/tmp/itaipu-fontes'
def na(s): return unicodedata.normalize('NFKD',s or '').encode('ascii','ignore').decode().lower()
def flat(s): return ' '.join((s or '').split())
def nrm(s):
    s=re.sub(r"[’´`'‘]",' ',s or '')
    t=' '.join(re.sub(r'[^a-z0-9]+',' ',na(s)).split())
    t=re.sub(r'\bd ?oeste\b','do oeste',t)
    return t
AMBIG={'rondon','nossa senhora das gracas','ivai','sertaneja','fenix','planalto','araucaria','sao joao','floresta','palmas','colorado','perola','bom sucesso','boa esperanca','nova esperanca','esperanca nova','florida','itambe','saudade do iguacu','cruzeiro do sul','bandeirantes','sao jose','alvorada do sul','sao pedro do parana','nova america da colina','campina da lagoa','agua boa'}
# ---- money
AMT=re.compile(r'\d{1,3}(?:\.\d{3})+,\d{2}|\d+,\d{2}|\d{1,3}(?:\.\d{3})+(?![\d,])')
def tonum(a): return float(a.replace('.','').replace(',','.'))
def money(cell):
    s=cell or ''
    s=re.sub(r'R\s*\$','R$',s)
    s=re.sub(r'(?<=[\d.,])[ \t]+(?=[\d.,])','',s)
    amts=[tonum(a) for a in AMT.findall(s)]
    t=' '+' '.join(na(s).split())+' '
    para=bool(re.search(r'[^a-z]para[^a-z]',t) or re.search(r'p a r a',t))
    if not amts:
        st='vazio' if not t.strip() else ('falha' if re.search(r'\d',t) else 'sem_valor')
        return dict(status=st,valor=None,de=None,para=None)
    if para and len(amts)==2: return dict(status='de_para',valor=None,de=amts[0],para=amts[1])
    if not para and len(amts)==1: return dict(status='valor',valor=amts[0],de=None,para=None)
    return dict(status='ambiguo',valor=None,de=amts[0] if para else None,para=None)
# ---- municipios
MUN=[]
for cod,nome in csv.reader(open(B+'/municipios_pr.csv',encoding='utf-8')):
    MUN.append((nrm(nome),nome))
MUNRE=[(re.compile(r'(?<![a-z0-9])'+re.escape(k)+r'(?![a-z0-9])'),k,n) for k,n in MUN]
AMBCTX=lambda k: re.compile(r'(municipio|prefeitura municipal|prefeitura|cidade) (de |do |da )?'+re.escape(k)+r'(?![a-z0-9])|(?<![a-z0-9])'+re.escape(k)+r' ?(pr|parana)\b')
AMBRE={k:AMBCTX(k) for k in AMBIG}
AMB_DESCARTADOS=collections.Counter()
def munis(text):
    t=nrm(text); hits=[]
    for rx,k,n in MUNRE:
        for m in rx.finditer(t):
            if k in AMBRE and not AMBRE[k].search(t): AMB_DESCARTADOS[n]+=1; continue
            hits.append((m.start(),m.end(),n))
    keep=[h for h in hits if not any(o!=h and o[0]<=h[0] and h[1]<=o[1] and (o[1]-o[0])>(h[1]-h[0]) for o in hits)]
    return sorted(set(h[2] for h in keep))
def tipo_cat(t):
    x=nrm(t)
    if 'encerramento' in x or 'rescis' in x or 'distrato' in x: return 'Termo de encerramento'
    if 'adit' in x: return 'Aditamento'
    if x.startswith('convenio'): return 'Convênio'
    if x.startswith('termo de compromisso'): return 'Termo de compromisso'
    return 'outros'
R={}
# ================= CONVENIOS
d=json.load(open(B+'/raw_conv.json')); rows=d['rows']
out=[]
for i,r in enumerate(rows):
    nums=re.findall(r'\d{10}',r['numero'])
    key=nums[0] if nums else flat(r['numero'])
    rec=dict(ano=r['ano'],mes=r['mes'],arquivo=r['arquivo'],pagina=r['pagina'],ordem=i,
        tipo=flat(r['tipo']),tipo_cat=tipo_cat(r['tipo']),numero=flat(r['numero']),numero_principal=key,numeros='|'.join(nums),
        objeto=flat(r['objeto']),prazo=flat(r['prazo']),conveniado=flat(r['conveniado']),autorizacao=flat(r['autorizacao']))
    for f in ['valor_total','valor_itaipu','contrapartida']:
        m=money(r[f]); rec[f+'_bruto']=flat(r[f])
        for k in ['status','valor','de','para']: rec[f'{f}_{k}']=m[k]
    rec['formato']='antigo (so Valor)' if (r['ano'],r['mes'])<(2022,11) else 'novo'
    rec['munis_conveniado']='|'.join(munis(r['conveniado'])); rec['munis_objeto']='|'.join(munis(r['objeto']))
    rec['url']=r['url']; out.append(rec)
cols=list(out[0].keys())
with open(B+'/convenios.csv','w',newline='',encoding='utf-8') as f:
    w=csv.DictWriter(f,cols); w.writeheader(); w.writerows(out)
R['conv_linhas']=len(out)
R['por_tipo']=collections.Counter(o['tipo_cat'] for o in out)
R['outros_tipos']=collections.Counter(o['tipo'] for o in out if o['tipo_cat']=='outros').most_common(15)
bykey=collections.defaultdict(list)
for o in out: bykey[o['numero_principal']].append(o)
R['distintos']=len(bykey)
R['distintos_10dig']=sum(1 for k in bykey if re.fullmatch(r'\d{10}',k))
months={k:{(o['ano'],o['mes']) for o in v} for k,v in bykey.items()}
R['em_mais_de_1_mes']=sum(1 for k in months if len(months[k])>1)
R['dist_meses']=collections.Counter(min(len(v),6) for v in months.values())
R['rows_multi_numero']=sum(1 for o in out if len(o['numeros'].split('|'))>1)
# municipio categories
PREF=re.compile(r'^(municipio|prefeitura)|prefeitura municipal|municipio de')
cat=collections.Counter(); cat_a_pr=collections.Counter(); exE=[]; top=collections.Counter(); exD=[]
for k,v in bykey.items():
    conv=' || '.join(sorted({o['conveniado'] for o in v})); obj=' || '.join(sorted({o['objeto'] for o in v}))
    mc=set(munis(conv)); mo=set(munis(obj))
    for m in mc|mo: top[m]+=1
    if PREF.search(nrm(conv)):
        c='a'; cat_a_pr['com municipio PR' if mc else 'sem municipio PR (outro estado/grafia)']+=1
        if not mc: cat_a_pr.setdefault('_ex',[]) if False else None
    elif len(mc)==1: c='b'
    elif len(mc)>1 or (not mc and len(mo)>1): c='d'; exD.append((k,conv[:70],sorted(mc|mo)))
    elif len(mo)==1: c='c'
    else: c='e'; exE.append((k,conv[:90]))
    cat[c]+=1
R['cat_munic']=cat; R['cat_a_detalhe']=cat_a_pr
R['a_sem_pr']=[(k,' || '.join(sorted({o['conveniado'] for o in v}))[:70]) for k,v in bykey.items() if PREF.search(nrm(' || '.join(o['conveniado'] for o in v))) and not munis(' || '.join(o['conveniado'] for o in v))][:10]
R['top15']=top.most_common(15); R['exE']=exE[:10]; R['exD']=exD[:5]
# sums
def yr_sum(pairs):
    s=collections.defaultdict(float); n=collections.Counter()
    for y,v in pairs:
        if v is not None: s[y]+=v; n[y]+=1
    return {y:(round(s[y],2),n[y]) for y in sorted(s)}
orig=[o for o in out if o['tipo_cat']=='Convênio']
R['soma_itaipu_original']=yr_sum((o['ano'],o['valor_itaipu_valor']) for o in orig)
R['convenio_sem_valor_itaipu']=collections.Counter((o['formato'],o['valor_itaipu_status']) for o in orig)
R['soma_total_original_formato_antigo']=yr_sum((o['ano'],o['valor_total_valor']) for o in orig if o['formato'].startswith('antigo'))
fin=[];nupd=0
for o in orig:
    later=[x for x in bykey[o['numero_principal']] if x['ordem']!=o['ordem'] and (x['ano'],x['mes'],x['ordem'])>(o['ano'],o['mes'],o['ordem']) and x['tipo_cat'] in('Aditamento','Termo de encerramento') and x['valor_itaipu_status']=='de_para']
    v=o['valor_itaipu_valor']
    if later:
        v=max(later,key=lambda x:(x['ano'],x['mes'],x['ordem']))['valor_itaipu_para']; nupd+=1
    fin.append((o['ano'],v))
R['soma_itaipu_final']=yr_sum(fin); R['convenios_atualizados_por_para']=nupd
R['orig_com_aditivo_posterior']=sum(1 for o in orig if len(months[o['numero_principal']])>1)
# non-convertible
st=collections.Counter(); bad=[];amb=[]
for o in out:
    for f in ['valor_total','valor_itaipu','contrapartida']:
        s=o[f+'_status']; st[(f,s)]+=1
        if s=='falha': bad.append((o['arquivo'],o['numero_principal'],f,o[f+'_bruto'][:90]))
        if s=='ambiguo': amb.append((o['arquivo'],o['numero_principal'],f,o[f+'_bruto'][:110]))
R['status_valores']=sorted(st.items()); R['falhas']=len(bad); R['falhas_ex']=bad[:5]; R['ambiguos']=len(amb); R['ambiguos_ex']=amb[:5]
# ================= PATROCINIOS
d=json.load(open(B+'/raw_patr.json')); prow=[]
for r in d['rows']:
    m=money(r['valor']); nums=re.findall(r'\d{10}',r['numero'])
    mp=munis(r['patrocinada']); mo=munis(r['objeto'])
    prow.append(dict(ano=r['ano'],mes=r['mes'],arquivo=r['arquivo'],pagina=r['pagina'],numero=flat(r['numero']),numero_instrumento='|'.join(nums),
        objeto=flat(r['objeto']),patrocinada=flat(r['patrocinada']),valor_bruto=flat(r['valor']),valor_status=m['status'],valor=m['valor'],
        autorizacao=flat(r['autorizacao']),munis_patrocinada='|'.join(mp),munis_objeto='|'.join(mo),url=r['url']))
with open(B+'/patrocinios.csv','w',newline='',encoding='utf-8') as f:
    w=csv.DictWriter(f,list(prow[0].keys())); w.writeheader(); w.writerows(prow)
R['patr_linhas']=len(prow); R['patr_status']=collections.Counter(p['valor_status'] for p in prow)
R['patr_bad']=[(p['arquivo'],p['valor_bruto'][:80]) for p in prow if p['valor_status']!='valor'][:8]
R['patr_soma']=yr_sum((p['ano'],p['valor']) for p in prow)
R['patr_mun_qualquer']=sum(1 for p in prow if p['munis_patrocinada'] or p['munis_objeto'])
R['patr_mun_patrocinada']=sum(1 for p in prow if p['munis_patrocinada'])
R['patr_mun_so_objeto']=sum(1 for p in prow if not p['munis_patrocinada'] and p['munis_objeto'])
R['patr_mun_multi']=sum(1 for p in prow if len(set((p['munis_patrocinada']+'|'+p['munis_objeto']).strip('|').split('|'))-{''})>1)
pt=collections.Counter()
for p in prow:
    for m in set((p['munis_patrocinada']+'|'+p['munis_objeto']).split('|'))-{''}: pt[m]+=1
R['patr_top15']=pt.most_common(15)
R['patr_instr_distintos']=len({p['numero_instrumento'] for p in prow if p['numero_instrumento']})
R['patr_sem_numero']=sum(1 for p in prow if not p['numero_instrumento'])
R['ambiguos_descartados']=AMB_DESCARTADOS.most_common()
for k,v in R.items(): print(k,':',v)
