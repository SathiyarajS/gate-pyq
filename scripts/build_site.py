#!/usr/bin/env python3
"""Build locally: python scripts/build_site.py --preview. Default is fail-closed release."""
import argparse, collections, hashlib, html, json, math, re, shutil, subprocess, sys
from pathlib import Path
from urllib.parse import quote, urlparse
from xml.sax.saxutils import escape as xml_escape
from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from transcription import load_paper, resolve
import site_features
import mock_pool
import question_groups
import seo_content
import animations
from reader_text import reader, answer
TITLES = ['Digital Logic','Computer Organization & Architecture','Programming in C','Data Structures','Algorithms','Theory of Computation','Compiler Design','Operating Systems','Database Management Systems','Computer Networks','General Aptitude','Discrete Mathematics','Engineering Mathematics & Other Topics']

SITE_URL = 'https://sathiyarajs.github.io/gate-pyq/'  # override with "site_url" in data/site-settings.json (e.g. a custom domain)

def load(path, default=None):
    return json.loads(path.read_text()) if path.exists() else default

_LATEX_WORDS = {'le':'≤','leq':'≤','ge':'≥','geq':'≥','ne':'≠','neq':'≠','times':'×','cdot':'·','to':'→','rightarrow':'→','in':'∈','cup':'∪','cap':'∩','infty':'∞','lfloor':'⌊','rfloor':'⌋','lceil':'⌈','rceil':'⌉','log':'log','lg':'lg','ln':'ln','min':'min','max':'max','mod':'mod','oplus':'⊕','land':'∧','lor':'∨','neg':'¬'}

def plain(value, limit=155):
    """One line of plain text for meta descriptions: no markup, LaTeX or code fences."""
    text = re.sub(r'```[^\n]*\n(.*?)```', r'\1', str(value or ''), flags=re.S)
    text = re.sub(r'\\[()\[\]]|\$\$', '', text)
    text = re.sub(r'\\([A-Za-z]+)', lambda m: _LATEX_WORDS.get(m.group(1), m.group(1) if len(m.group(1)) > 1 else ''), text)
    text = re.sub(r'[{}*_`#^]+|\\', ' ', text)
    text = re.sub(r'\s+', ' ', text).strip()
    text = re.sub(r'\s+([,.;:?)])', r'\1', text)
    if len(text) > limit:
        text = text[:limit - 1].rsplit(' ', 1)[0].rstrip(',;:(') + '…'
    return text

def paper_seo(paper_id):
    """CS-2014-S2 -> 'GATE CSE 2014 Set 2'."""
    m = re.match(r'CS-(\d{4})(?:-S(\d+))?$', paper_id)
    return ('GATE CSE ' + m.group(1) + (' Set ' + m.group(2) if m.group(2) else '')) if m else paper_id

def safe_url(value):
    return str(value) if value and urlparse(str(value)).scheme in ('https','http') else ''

def inline_math(text):
    """Only explicit LaTeX delimiters; preserve legacy dollar end-markers verbatim."""
    pattern = r'(\\\(.*?\\\)|\\\[.*?\\\]|\$\$.*?\$\$)'
    parts = re.split(pattern, text, flags=re.S)
    result=[]
    for part in parts:
        explicit = ((part.startswith(r'\(') and part.endswith(r'\)')) or
                    (part.startswith(r'\[') and part.endswith(r'\]')) or
                    (part.startswith('$$') and part.endswith('$$')))
        if explicit:
            display=part.startswith((r'\[','$$'))
            result.append('<span class="math-source" data-math="'+html.escape(part[2:-2],quote=True)+'" data-display="'+str(display).lower()+'">'+html.escape(part)+'</span>')
        else:result.append(html.escape(part))
    return ''.join(result)

def rich(value):
    # Escape first. Preserve text/code/paragraphs without allowing source HTML execution.
    chunks = re.split(r'(```[^\n]*\n.*?```)', str(value or ''), flags=re.S)
    result=[]
    for chunk in chunks:
        if chunk.startswith('```'):
            result.append('<pre><code>'+html.escape(chunk.split('\n',1)[-1].removesuffix('```'))+'</code></pre>')
        else:
            result.extend('<p>'+inline_math(p).replace('\n','<br>')+'</p>' for p in chunk.split('\n\n') if p.strip())
    return Markup(''.join(result))

_LABEL_LINE = re.compile(r'^(?:\*\*)?([A-Z][a-z][A-Za-z0-9 ,/&\'’-]{0,47}?)(?:\*\*)?\s*:?(?:\*\*)?\s*$')
_PRE_LINE = re.compile(r'[├└│┌┐┘┬┴┼─]|^ {2,}\S|\S {3,}\S')


_LEAD_IN = re.compile(r'^(The|A|An|Use|Now|For|On|After|Evaluate|Convert|Complete|Climb|Then|This|These|Here|With|If|When|Each|Its)\b')


def _is_label(line):
    """A short title ("Method:", "Approach", "Connection schematic:") that heads what follows; not a table header or lead-in sentence."""
    m = _LABEL_LINE.match(line.strip())
    return (bool(m) and len(m.group(1).split()) <= 5 and not re.search(r'[=<>≤≥→+]| {2,}', line.strip())
            and not _LEAD_IN.match(line.strip()))


def _is_prose(line):
    """A sentence of explanation inside a block that otherwise needs fixed spacing."""
    t = line.strip()
    words = len(t.split())
    return (not line.startswith(' ') and words >= 8 and t[-1:] in '.:' and not re.search(r':=|[{}├└│┌┐┘┬┴┼─]| {3,}', t)
            and (';' not in t or words >= 12))


def decorate(markup):
    """Bold, superscripts and simple subscripts in escaped solution text; math spans are left alone."""
    parts = re.split(r'(<span class="math-source".*?</span>)', markup, flags=re.S)
    for i in range(0, len(parts), 2):
        t = parts[i]
        t = re.sub(r'\*\*(\S(?:.*?\S)?)\*\*', r'<strong>\1</strong>', t)
        if not re.search(r'\)\s*\{|;\s*\}|==|!=|&amp;&amp;|\+\+|printf|scanf|return |#include|\bint |\bvoid |\bchar ', t):  # leave code alone
            t = re.sub(r'(?<=[\w)\]′])\^(?:\(([^()]{1,40})\)|\{([^{}]{1,40})\}|([0-9]+|[A-Za-z][A-Za-z0-9]?(?![A-Za-z0-9])|[−-][0-9A-Za-z]))',
                       lambda m: '<sup>' + (m.group(1) or m.group(2) or m.group(3)) + '</sup>', t)
            t = re.sub(r'\b(min|max|log|lim)_(?:\(([^()]{1,30})\)|\{([^{}]{1,30})\}|([0-9]{1,3}|[a-z]))', lambda m: m.group(1) + '<sub>' + (m.group(2) or m.group(3) or m.group(4)) + '</sub>', t)
            t = re.sub(r'(?<![A-Za-z0-9_])([A-Za-z])_(?:\(([^()]{1,30})\)|\{([^{}]{1,30})\}|([0-9]{1,3}|[a-z][0-9]?)(?![A-Za-z0-9_]))',
                       lambda m: m.group(1) + '<sub>' + (m.group(2) or m.group(3) or m.group(4)) + '</sub>', t)
        parts[i] = t
    return ''.join(parts)


def solution(value):
    """Solution text: like rich(), plus numbered steps, '- ' lists, headings, and diagrams/code kept monospaced."""
    chunks = re.split(r'(```[^\n]*\n.*?```)', reader(str(value or '')), flags=re.S)
    result = []
    for chunk in chunks:
        if chunk.startswith('```'):
            result.append('<pre><code>'+html.escape(chunk.split('\n',1)[-1].removesuffix('```'))+'</code></pre>')
            continue
        for para in chunk.split('\n\n'):
            if not para.strip(): continue
            lines = para.strip('\n').split('\n')
            # A title-like first line becomes a heading, whether alone or followed by its content.
            if _is_label(lines[0]) and (len(lines) > 1 or para is not chunk.split('\n\n')[-1]):
                title = lines[0].strip().strip('*').rstrip(':').strip('*').strip()
                if title not in ('Teaching detail', 'Routine'):
                    result.append('<h4 class="sol-h">'+html.escape(title)+'</h4>')
                lines = lines[1:]
                if not lines: continue
            # Diagrams, aligned tables and indented pseudocode keep their spacing; sentences around them stay text.
            if any(_PRE_LINE.search(l) for l in lines) and len(lines) > 1:
                run, kind = [], None
                def emit():
                    if not run: return
                    if kind == 'pre': result.append('<pre class="figure-text">'+html.escape('\n'.join(run))+'</pre>')
                    else: result.append('<p>'+decorate(inline_math('\n'.join(run))).replace('\n','<br>')+'</p>')
                for l in lines:
                    k = 'text' if _is_prose(l) else 'pre'
                    if k != kind: emit(); run, kind = [], k
                    run.append(l)
                emit(); continue
            buf, items = [], []
            def flush_text():
                if not buf: return
                body = decorate(inline_math('\n'.join(buf))).replace('\n','<br>'); buf.clear()
                step = re.match(r'(\d{1,2})[.)]\s+(.*)', body, flags=re.S)
                result.append('<p class="step"><span class="n">'+step[1]+'.</span> '+step[2]+'</p>' if step else '<p>'+body+'</p>')
            def flush_items():
                if items: result.append('<ul>'+''.join('<li>'+decorate(inline_math(i))+'</li>' for i in items)+'</ul>'); items.clear()
            for line in lines:
                m = re.match(r'-\s+(\S.*)', line)
                if m: flush_text(); items.append(m[1])
                else: flush_items(); buf.append(line)
            flush_items(); flush_text()
    return Markup(''.join(result))


def paper_label(paper_id):
    """CS-2014-S2 -> 'GATE 2014 · Set 2'."""
    m=re.match(r'CS-(\d{4})(?:-S(\d+))?$',paper_id)
    return ('GATE '+m.group(1)+(' · Set '+m.group(2) if m.group(2) else '')) if m else paper_id

def discrepancies():
    rows={}
    for line in (ROOT/'DISCREPANCIES.md').read_text().splitlines():
        if line.startswith('| CS-'):
            cols=[x.strip().replace('\\|','|') for x in re.split(r'(?<!\\)\|',line)[1:-1]]
            if len(cols)==9: rows[cols[0]]=dict(zip(['id','subject','year','number','type','summary','official','derived','status'],cols))
    return rows

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--preview',action='store_true');ap.add_argument('--release',action='store_true',help='Public build: no preview banner; original-question crops for every question whose source PDF is present.');ap.add_argument('--output',default='_site');ap.add_argument('--with-reviewed-crops',action='store_true',help='Private local preview only: regenerate and include reviewed source crops. Does not grant redistribution rights.');args=ap.parse_args()
    out=(ROOT/args.output).resolve()
    if out == ROOT or ROOT not in out.parents: raise SystemExit('Output must be a subdirectory of repository')
    questions=load(ROOT/'data/questions.json'); papers=load(ROOT/'data/papers.json'); topics=load(ROOT/'data/topics.json',{}); ds=discrepancies()
    inventory_years=sorted({paper['year'] for paper in papers})
    transcriptions={p['paper_id']:load_paper(ROOT,p['paper_id']) for p in papers}
    # Reviewed redrawn text is kept and checked, but only shown when switched on in data/site-settings.json.
    settings=load(ROOT/'data/site-settings.json',{})
    show_redrawn=bool(settings.get('show_redrawn_text',False))
    site_url=(settings.get('site_url') or SITE_URL).rstrip('/')+'/'
    if urlparse(site_url).scheme!='https':raise SystemExit('site_url must be an https address')
    verification=str(settings.get('google_site_verification') or '')
    pmap={p['paper_id']:p for p in papers}; groups=collections.defaultdict(list); issues=[]
    off_syllabus,syllabus=site_features.load_syllabus(ROOT,topics)
    unknown=[qid for part in syllabus['questions'].values() for qid in part if qid not in {q['question_id'] for q in questions}]
    if unknown:raise SystemExit('data/syllabus.json names unknown questions: '+', '.join(unknown[:5]))
    seen=set()
    for q in questions:
        if q['question_id'] in seen: raise SystemExit('Duplicate question ID')
        q.setdefault('question_title', q['question_id'])
        if not re.fullmatch(r'[A-Za-z0-9_-]+',q['question_id']) or not re.fullmatch(r'[A-Za-z0-9_-]+',q['paper_id']):raise SystemExit('Unsafe identifier')
        seen.add(q['question_id']); subject=q['subject'] if q['subject']!='excluded' else '13-other-topics'
        q['subject_dir']=subject;q['year']=pmap[q['paper_id']]['year'];q['display_type']=q['question_type'].upper() if q['question_type'].upper() in ('MCQ','MSQ','NAT') else ('Descriptive' if q['question_type'].lower() in ('descriptive','short-answer') else 'Other')
        q['number']=re.sub(r'^GFG','',str(q.get('printed_question_number') or q['source_question_number']));set_match=re.search(r'-S(\d+)$',q['paper_id']);q['session']='Set '+set_match.group(1) if set_match else ''
        q['source_link']=safe_url(q.get('source_page_url') or q.get('source_url'));q['key_link']=safe_url(q.get('key_url'))
        if q['key_link'] and q.get('key_page') and '#' not in q['key_link']:q['key_link']+='#page='+str(q['key_page'])
        q['topic']=topics.get(subject,{}).get('assign',{}).get(q['question_id'],'unreviewed')
        q['syllabus_status'],note=site_features.syllabus_status(q,off_syllabus,syllabus)
        q['off_syllabus']={'label':'Not in '+syllabus['syllabus']+' syllabus','note':note} if q['syllabus_status']=='out' else None
        q['discrepancies']=[]
        for did in q['discrepancy_ids']:
            if did not in ds: raise SystemExit('Missing discrepancy row: '+did)
            q['discrepancies'].append(ds[did])
        redrawn_text=resolve(ROOT,q,transcriptions[q['paper_id']])  # validated either way
        q['redrawn_search']=redrawn_text['search'] if redrawn_text else ''
        q['transcription']=redrawn_text if show_redrawn else None
        q['options_data']=q.get('options') or q.get('question_options') or None
        # Options are never invented. A paraphrase often omits the original option set.
        q['practice_key']=str(q['official_answer']) if q['official_answer'] is not None else ''
        q['key_source']='official' if q['practice_key'] else ''
        if not q['practice_key'] and q.get('verification_status')=='independently_solved' and re.fullmatch(r'[A-Z](;[A-Z])*|-?\d+(\.\d+)?( to -?\d+(\.\d+)?)?',str(q.get('derived_answer') or '')):
            # No official key: practise against our own derived answer, labelled as such. Never for open discrepancies or conditional answers.
            q['practice_key']=str(q['derived_answer']);q['key_source']='derived'
        key_letters=re.findall(r'[A-Z]',q['practice_key']) if re.fullmatch(r'[A-Z](;[A-Z])*',q['practice_key']) else []
        last=max(['D']+key_letters);q['choices']=[chr(c) for c in range(ord('A'),ord(last)+1)]
        q['permalink']='q/'+q['question_id']+'/'
        q['report']='https://github.com/SathiyarajS/gate-pyq/issues/new?'+ 'title='+quote('['+q['question_id']+'] ')+'&body='+quote('Question: '+site_url+q['permalink']+'\n\nDescribe the issue and cite the source page:\n')
        groups[subject].append(q)
    # Previously recorded repeats: links on every question and a separate folded study view.
    display=json.loads((ROOT/'data/display-answers.json').read_text()) if (ROOT/'data/display-answers.json').exists() else {}
    for q in questions:
        q['derived_display']=display.get('answers',{}).get(q['question_id'],q['derived_answer'])
        q['question_title']=display.get('titles',{}).get(q['question_id'],q['question_title'])
    steps=animations.load(ROOT,{q['question_id'] for q in questions})
    for q in questions:q['steps']=steps.get(q['question_id'])
    repeats=site_features.load_repeats(ROOT,questions);byid={q['question_id']:q for q in questions}
    for q in questions:
        info=repeats.get(q['question_id'])
        q['also']=[dict(url='q/'+o+'/',kind=kind,label='GATE '+str(byid[o]['year'])+(' '+byid[o]['session'] if byid[o]['session'] else '')+', Q'+str(byid[o]['number'])) for o,kind in info['others']] if info else []
    patterns=question_groups.load_patterns(ROOT,questions)
    repeat_studies=question_groups.repeat_groups(repeats)
    pattern_studies=question_groups.with_uncovered_repeats(patterns,repeat_studies,questions)
    missing_topics=[q['question_id'] for q in questions if q['topic']=='unreviewed']
    if missing_topics:issues.append(f'{len(missing_topics)} questions have no topic assignment; draft grouping is displayed.')
    topic_review_counts=collections.Counter()
    nonreviewed_topics=[]
    for q in questions:
        status=topics.get(q['subject_dir'],{}).get('review',{}).get(q['question_id'],'missing')
        topic_review_counts[status]+=1
        q['topic_review_status']=status
        if status!='reviewed':nonreviewed_topics.append(q['question_id'])
    if nonreviewed_topics:
        issues.append(f"Topic grouping: {topic_review_counts['reviewed']} reviewed, {topic_review_counts['candidate']} candidate, {len(nonreviewed_topics)-topic_review_counts['candidate']} other or missing; {len(nonreviewed_topics)} assignments require review.")
    redrawn=sum(bool(q['redrawn_search']) for q in questions)
    redrawn_by_paper={p['paper_id']:sum(bool(q['redrawn_search']) for q in questions if q['paper_id']==p['paper_id']) for p in papers}
    if show_redrawn:issues.append(f'{redrawn}/{len(questions)} questions are redrawn as verified text and figures; the rest show the original question image where its source PDF is available, otherwise a paraphrase with a link to the source page.')
    katex_dir=ROOT/'node_modules/katex/dist'
    has_math=(katex_dir/'katex.min.js').is_file() and (katex_dir/'katex.min.css').is_file()
    if not has_math:issues.append('Mathematical typesetting assets are unavailable; explicit LaTeX is preserved as text. Run npm ci to provision pinned local assets.')
    if not args.release:issues.append('PDF verification and Pagefind indexing must be run and checked separately after this build.')
    if args.release:args.with_reviewed_crops=True
    if not args.preview and not args.release:raise SystemExit('Release blocked:\n- '+'\n- '.join(issues))
    out.mkdir(parents=True,exist_ok=True)
    crop_assets={}
    if args.with_reviewed_crops:
        manifest=load(ROOT/'data/crops.json',{})
        approved=[qid for qid,entries in manifest.items() if entries and all(c.get('status')=='verified' for c in entries)]
        # Question images are committed in site-assets/q (the source PDFs are not kept in
        # the repository). Render only images that are missing, which needs the source
        # PDF in the repo or in .local-source-cache (e.g. a newly imported year).
        assets=load(ROOT/'site-assets/q/manifest.json',{})
        fp=lambda crop:hashlib.sha256(json.dumps(crop,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        have=lambda qid:len(assets.get(qid,[]))==len(manifest[qid]) and all((ROOT/'site-assets/q'/e['file']).is_file() and e.get('crop_sha256')==fp(c) for e,c in zip(sorted(assets[qid],key=lambda e:e['index']),manifest[qid]))
        cache=load(ROOT/'.local-source-cache/source-paths.json',{})
        renderable=lambda qid:all((ROOT/c['file']).is_file() or Path(cache.get(c['file']) or '/missing').is_file() for c in manifest[qid])
        missing=[qid for qid in approved if not have(qid)]
        to_render=[qid for qid in missing if renderable(qid)]
        if to_render:
            subprocess.run([sys.executable,str(ROOT/'scripts/render_crops.py')]+[v for qid in to_render for v in ('--question',qid)],check=True)
            assets=load(ROOT/'site-assets/q/manifest.json',{})
        unavailable=[qid for qid in approved if not have(qid)]
        if unavailable:
            if not args.release:raise SystemExit(f'{len(unavailable)} questions have no committed image and no source PDF to render one: '+', '.join(unavailable[:10]))
            approved=[qid for qid in approved if qid not in unavailable]
            issues.append(f'{len(unavailable)} questions show a paraphrase instead of the original image because no image is committed for them (papers: '+', '.join(sorted({q.rsplit("-Q",1)[0] for q in unavailable}))+').')
        if not approved:raise SystemExit('No independently reviewed crop records available')
        dest=out/'assets/questions';dest.mkdir(parents=True,exist_ok=True)
        for qid in approved:
            if qid not in seen:raise SystemExit('Crop record has unknown question ID')
            entries=assets.get(qid,[])
            if len(entries)!=len(manifest[qid]):raise SystemExit('Crop image count mismatch: '+qid)
            for entry in entries:
                name=entry['file']
                if Path(name).name!=name or entry.get('status')!='verified':raise SystemExit('Unsafe or unreviewed crop asset')
                shutil.copy2(ROOT/'site-assets/q'/name,dest/name)
            crop_assets[qid]=entries
        for q in questions:q['original_crops']=crop_assets.get(q['question_id'],[])
        issues.append(f'{len(crop_assets)} questions show the original question image cropped from its source paper.' if args.release else f'{len(crop_assets)} questions include reviewed original-source crops in this private local preview. Remaining questions retain source-linked paraphrases. No redistribution rights are asserted.')
    if has_math:
        shutil.copytree(katex_dir,out/'assets/vendor/katex',dirs_exist_ok=True)
        shutil.copy2(ROOT/'node_modules/katex/LICENSE',out/'assets/vendor/katex/LICENSE')
    shutil.copytree(ROOT/'site-static',out/'assets',dirs_exist_ok=True)
    env=Environment(loader=FileSystemLoader(ROOT/'templates/site'),autoescape=select_autoescape(['html']));env.filters['rich']=rich;env.filters['solution']=solution;env.filters['reader']=reader;env.filters['answer']=answer
    env.globals['star_url']=settings.get('star_worker_url','').rstrip('/')  # the Star button appears once its worker is deployed
    counts={s:len(qs) for s,qs in groups.items()};titles={s:TITLES[int(s[:2])-1] for s in groups}
    cards=[dict(slug=s,title=titles[s],count=counts[s],topics=len(topics.get(s,{}).get('topics',[]))) for s in sorted(groups)]
    sitemap=[]  # indexable pages, in build order
    def render(path,outfile=None,prefix=None,**ctx):
        outfile=outfile or out/path/'index.html';outfile.parent.mkdir(parents=True,exist_ok=True)
        prefix=prefix or ('../'*len(Path(path).parts) if path else './')
        kind=ctx.get('kind')
        canonical=site_url+(ctx['target'] if kind=='redirect' else (path+'/' if path else ''))
        data=[]
        if kind=='home':data.append({'@context':'https://schema.org','@type':'WebSite','name':'GATE CS Archive','alternateName':'GATE CSE Previous Year Questions','url':site_url,'description':ctx.get('description',''),'inLanguage':'en','publisher':{'@type':'Organization','name':'NL Plug Solutions','url':'https://nlplug.com/'}})
        if ctx.get('crumbs'):data.append({'@context':'https://schema.org','@type':'BreadcrumbList','itemListElement':[{'@type':'ListItem','position':i,'name':name,'item':site_url+url} for i,(name,url) in enumerate(ctx['crumbs'],1)]})
        if args.release and kind not in ('redirect','searchdoc','offline','feedback','notfound'):sitemap.append(canonical)
        outfile.write_text(env.get_template('page.html').render(prefix=prefix,canonical=canonical,site_url=site_url,verification=verification,jsonld=data,cards=cards,inventory_years=inventory_years,paper_count=len(papers),issues=issues,syllabus=syllabus,w=weights,preview=not args.release,has_math=has_math,redrawn=redrawn,redrawn_percent=round(100*redrawn/len(questions),2),**ctx))
    topic_titles={(s,t['id']):t['title'] for s in groups for t in topics.get(s,{}).get('topics',[])}
    weights=site_features.weightage(questions,titles,topic_titles,off_syllabus)
    packs=[]  # what each subject or paper needs to work offline
    def sortkey(q):return (-q['year'],q['paper_id'],tuple(int(n) for n in re.findall(r'\d+',q['source_question_number'])))
    search=[];subject_seen=[];paper_seen=[]
    marked,paper_share,subject_share,topic_share=seo_content.marks_shares(questions)
    for subject,qs in sorted(groups.items()):
        topic_list=topics.get(subject,{}).get('topics',[]) or [{'id':'unreviewed','title':'Draft grouping: topic review pending'}]
        allowed={t['id'] for t in topic_list};off_topics={t for (s,t) in off_syllabus if s==subject};urls=[subject+'/index.json','search.json']
        if any(not re.fullmatch(r'[a-zA-Z0-9_-]+',tid) for tid in allowed):raise SystemExit('Unsafe topic identifier')
        invalid=[q['question_id'] for q in qs if q['topic'] not in allowed]
        if invalid and allowed!={'unreviewed'}:raise SystemExit('Invalid topic IDs: '+str(invalid[:5]))
        qs.sort(key=sortkey)  # newest first, everywhere except paper pages
        for i,q in enumerate(qs,1):q['ordinal']=i;q['similar']=None;q['alt']=False;q['topic_title']=next((t['title'] for t in topic_list if t['id']==q['topic']),'Unreviewed')+('' if args.release else ' · '+('reviewed grouping' if q['topic_review_status']=='reviewed' else 'candidate grouping'))
        heat=[{'title':t['title'],'cells':[sum(q['topic']==t['id'] and q['year']==y for q in qs) for y in inventory_years]} for t in topic_list]
        def years(items):
            first={}
            for q in items:first.setdefault(q['year'],q['question_id'])
            return list(first.items())
        # Similar questions: each reviewed pattern (or repeat outside any pattern) gets its own page, newest first.
        # Every member links to it; all but the newest are marked so "One per method" can hide them.
        similar_pages=[]
        for u in question_groups.study_units(qs,pattern_studies,sortkey):
            if not u['alternatives']:continue
            members=sorted([u['representative']]+u['alternatives'],key=sortkey);gid=u['group']['id']
            for n,q in enumerate(members):q['similar']=dict(url=f'{subject}/similar/{gid}/#'+q['question_id'],others=len(members)-1);q['alt']=n>0
            similar_pages.append((gid,u['group'],members))
        topic_counts=sorted(((t['title'],sum(q['topic']==t['id'] for q in qs)) for t in topic_list if t['id'] not in ('other','unreviewed')),key=lambda r:-r[1])
        intro=seo_content.collection_intro(qs,titles[subject],titles[subject],papers,paper_seo,marked,subject_share.get(subject,{}),'subject',topic_rows=topic_counts)
        render(subject,title=titles[subject],kind='subject',intro=intro,seo_title=f'{titles[subject]} GATE CSE PYQs ({inventory_years[0]}–{inventory_years[-1]}) with Solutions',description=f'All {len(qs)} GATE CSE {titles[subject]} previous year questions from {inventory_years[0]}–{inventory_years[-1]}, grouped into {len(topic_list)} topics, with answer keys, step-by-step solutions and free PDFs.',crumbs=[('Home',''),(titles[subject],subject+'/')],questions=qs,subject=subject,topics=topic_list,total=len(qs),heat=heat,off_topics=off_topics,topic_weights=weights['subject_topics'][subject] if weights else None,years=years(qs),pageable=True);urls.append(subject+'/')
        subject_seen.extend(q['question_id'] for q in qs)
        for t in topic_list:
            tqs=[q for q in qs if q['topic']==t['id']];base=f'{subject}/topic/{t["id"]}'
            intro=seo_content.collection_intro(tqs,t['title'],titles[subject],papers,paper_seo,marked,topic_share.get((subject,t['id']),{}),'topic') if t['id'] not in ('other','unreviewed') else ''
            render(base,title=titles[subject]+' · '+t['title'],kind='topic',intro=intro,seo_title=f"{t['title']}: {titles[subject]} GATE CSE PYQs with Solutions",description=f"{len(tqs)} GATE CSE previous year questions on {t['title']} ({titles[subject]}), newest first, with answer keys and step-by-step solutions.",crumbs=[('Home',''),(titles[subject],subject+'/'),(t['title'],base+'/')],questions=tqs,subject=subject,topics=topic_list,total=len(tqs),off_topics=off_topics,topic_off=off_syllabus.get((subject,t['id'])),years=years(tqs),pageable=True);urls.append(base+'/')
            for n in range(2,math.ceil(len(tqs)/10)+1):render(f'{base}/page/{n}',title=t['title'],kind='redirect',target=base+'/')
        for gid,group,members in similar_pages:
            repeat_only=gid.startswith('repeat-')
            render(f'{subject}/similar/{gid}',title=group['title'],kind='similar',seo_title=f"{group['title']}: similar GATE CSE questions",description=f"{len(members)} GATE CSE questions on {group['title']} ({titles[subject]}) that are solved the same way, with answers and worked solutions.",crumbs=[('Home',''),(titles[subject],subject+'/'),(group['title'],f'{subject}/similar/{gid}/')],questions=members,subject=subject,subject_title=titles[subject],total=len(members),group_note='GATE asked this question again.' if repeat_only else '',method_note='' if repeat_only else question_groups.reader_note(group));urls.append(f'{subject}/similar/{gid}/')
        # Older paginated and study-view addresses move to the single subject page.
        for n in range(2,math.ceil(len(qs)/10)+1):render(f'{subject}/page/{n}',title=titles[subject],kind='redirect',target=subject+'/')
        for view in ('unique','patterns'):
            render(f'{subject}/{view}',title=titles[subject],kind='redirect',target=subject+'/')
            for n in range(2,math.ceil(len(qs)/10)+1):render(f'{subject}/{view}/page/{n}',title=titles[subject],kind='redirect',target=subject+'/')
        # HTML fragments generated by the same safe autoescaped template as static pages.
        records=[]
        for q in qs:
            fragment=env.get_template('question.html').render(q=q,prefix='../',paper_view=False,preview=not args.release)
            records.append(dict(id=q['question_id'],year=q['year'],marks=q.get('marks'),type=q['display_type'],discrepancy=bool(q['discrepancy_ids']),off=bool(q['off_syllabus']),html=fragment))
            urls.append(q['permalink']);urls.extend('assets/questions/'+c['file'] for c in q.get('original_crops',[]))
            search.append(dict(id=q['question_id'],title=q['question_title'],text=q['question_text']+('\n'+q['redrawn_search'] if q['redrawn_search'] else ''),year=q['year'],subject=titles[subject],type=q['display_type'],url=q['permalink']))
        (out/subject/'index.json').write_text(json.dumps(records,ensure_ascii=False))
        packs.append(dict(id=subject,title=titles[subject],group='subject',note=f'{len(qs)} questions',urls=urls))
    for paper in papers:
        qs=[q for q in questions if q['paper_id']==paper['paper_id']];qs.sort(key=lambda q:tuple(int(n) for n in re.findall(r'\d+',q['source_question_number'])))
        paper_seen.extend(q['question_id'] for q in qs)
        render('papers/'+paper['paper_id'],title=paper_label(paper['paper_id']),kind='paper',seo_title=paper_seo(paper['paper_id'])+' Question Paper with Answer Key & Solutions',description=f"All {len(qs)} questions of the {paper_seo(paper['paper_id'])} paper in exam order, with the official answer key where published and step-by-step solutions.",crumbs=[('Home',''),('Papers','papers/'),(paper_seo(paper['paper_id']),'papers/'+paper['paper_id']+'/')],questions=qs,paper_view=True,total=len(qs))
        pname=paper_seo(paper['paper_id']);a=seo_content.paper_analysis(paper,qs,questions,titles,topic_titles,paper_share,pname)
        render('papers/'+paper['paper_id']+'/analysis',title=pname+' paper analysis',kind='analysis',a=a,paper_id=paper['paper_id'],paper_name=pname,
               seo_title=pname+' Paper Analysis: Subject-wise Marks, Topics and Repeats',description=plain(a['summary'],158),
               crumbs=[('Home',''),('Papers','papers/'),(pname,'papers/'+paper['paper_id']+'/'),('Analysis','papers/'+paper['paper_id']+'/analysis/')])
        packs.append(dict(id=paper['paper_id'],title=paper_label(paper['paper_id']),group='paper',note=f'{len(qs)} questions',urls=['papers/'+paper['paper_id']+'/']+['assets/questions/'+c['file'] for q in qs for c in q.get('original_crops',[])]))
    # One page per question, in paper order with previous/next: the address that "Copy link" shares and search engines index.
    for paper in papers:
        qs=[q for q in questions if q['paper_id']==paper['paper_id']];qs.sort(key=lambda q:tuple(int(n) for n in re.findall(r'\d+',q['source_question_number'])))
        pname=paper_seo(paper['paper_id'])
        for i,q in enumerate(qs):
            subject=q['subject_dir'];named=q['question_title'] and q['question_title']!=q['question_id']
            label=f"{pname} Q{q['number']}";topic=q['topic'] if q['topic']!='unreviewed' else None
            crumbs=[('Home',''),(titles[subject],subject+'/')]+([(topic_titles[(subject,topic)],f'{subject}/topic/{topic}/')] if topic and (subject,topic) in topic_titles else [])+[(f"Q{q['number']} ({paper['year']}{' '+q['session'] if q['session'] else ''})",q['permalink'])]
            render(q['permalink'].rstrip('/'),title=q['question_title'] if named else label,kind='question',q=q,subject=subject,subject_title=titles[subject],paper_name=pname,
                   topic_title=topic_titles.get((subject,topic)) if topic else None,prev=qs[i-1] if i else None,next=qs[i+1] if i+1<len(qs) else None,
                   seo_title=(f"{q['question_title']}: {label}" if named else f'{label}: {titles[subject]}'),
                   description=plain(f"{label} ({titles[subject]}): {q['question_text']}",158),crumbs=crumbs,paper_view=False)
    render('',title='GATE CS previous year questions',kind='home',seo_title=f'GATE CSE Previous Year Questions ({inventory_years[0]}–{inventory_years[-1]}) with Solutions',description=f'All {len(questions):,} GATE Computer Science questions from {inventory_years[0]}–{inventory_years[-1]} with answer keys, step-by-step solutions, animated walk-throughs and free GATE-pattern mock tests. No sign-up.',total=len(questions))
    render('papers',title='All papers',kind='papers',seo_title=f'All GATE CSE Question Papers ({inventory_years[0]}–{inventory_years[-1]}) with Answer Keys',description=f'Every GATE Computer Science question paper from {inventory_years[0]}–{inventory_years[-1]} ({len(papers)} papers), each in exam order with answer keys and worked solutions.',crumbs=[('Home',''),('Papers','papers/')],papers=[dict(p,label=paper_label(p['paper_id'])) for p in sorted(papers,key=lambda p:p['paper_id'],reverse=True)])
    render('about',title='About this archive',kind='about',description='How the GATE CS Archive was built: sources, official answer keys, how solutions were checked, known discrepancies and licences.',total_questions=len(questions))
    imp=seo_content.important_topics(marked,topic_share,titles,topic_titles,off_syllabus)
    if weights:render('weightage',title=f"Important topics for GATE CSE {inventory_years[-1]+1}",kind='weightage',imp=imp,seo_title=f"Important Topics for GATE CSE {inventory_years[-1]+1}: Subject and Topic Weightage",description=plain(f"Which GATE CSE subjects and topics carry the most marks, counted from every paper since {weights['years'][0]}: topic ranking, trends and year-by-year weightage. "+(imp['summary'] if imp else ''),158),crumbs=[('Home',''),('Important topics','weightage/')],total=len(questions))
    # Mock test: pool and weights at build time; sampling, exam UI and marking run in the browser.
    mock=mock_pool.write_mock(out,questions,titles,topic_titles,ds)
    mock_counts=collections.Counter(p['s'] for p in mock['pool'])
    # Answers and solutions for the post-mock review, one small file per pool question, cut from the
    # same template as the subject pages (the step-through player stays on the question's own page).
    mock_byid={q['question_id']:q for q in questions};(out/'mock'/'a').mkdir(parents=True,exist_ok=True)
    for p in mock['pool']:
        html=env.get_template('question.html').render(q=mock_byid[p['i']],prefix='../',paper_view=False,preview=not args.release)
        m=re.search(r'<details class="answer" data-pagefind-ignore><summary>Answer & solution</summary>(.*)</details></article>\s*$',html,re.S)
        if not m:raise SystemExit('Mock review: no answer block for '+p['i'])
        body=m.group(1);steps=re.search(r'<details class="steps js-only">.*?</details>',body,re.S)
        (out/'mock'/'a'/(p['i']+'.json')).write_text(json.dumps(dict(html=(body[:steps.start()]+body[steps.end():] if steps else body).strip(),steps=bool(steps)),ensure_ascii=False))
    render('mock',title='GATE CS mock test',kind='mock',seo_title='Free GATE CSE Mock Test: 65 Questions, GATE Pattern',description='A free, full-length GATE CSE mock test drawn from real previous year questions: 65 questions, 100 marks, 3-hour timer, virtual calculator, negative marking and a topic-wise score report.',crumbs=[('Home',''),('Mock test','mock/')],mock=dict(total=len(mock['pool']),official=sum(p['ks']=='o' for p in mock['pool']),borderline=sum(p['b'] for p in mock['pool']),recent_from=mock['recent_from'],latest=mock['latest'],recent_papers=mock['recent_papers'],mix_from=mock['mix_from'],subjects=sorted(((mock['names'][s],mock_counts[s],mock['weights']['subjects'].get(s)) for s in mock_counts),key=lambda r:-(r[2] or 15))))
    render('feedback',title='Feedback',kind='feedback')
    # GitHub Pages serves this for any missing address at any depth, so its links are absolute (the site's own path).
    render('',outfile=out/'404.html',prefix=urlparse(site_url).path,title='Page not found',kind='notfound')
    render('discrepancies',title='About this archive',kind='redirect',target='about/')  # former page; notes now sit with each answer
    guide_url = 'https://medium.com/@sathy.shanmugam/gate-cse-2027-36-years-pyq-analysis-2d9b2102b8a5'
    guide_title = "What 3,406 GATE CSE Questions Reveal for 2027"
    guide_description = "Analysis of 3,406 GATE CSE questions from 1991–2026 reveals recurring solution methods, topic trends and practical preparation strategies."
    guide_image = "https://miro.medium.com/v2/resize:fit:640/1*1SFms5aN3XFvTXo2DwCj7Q.png"
    guide_image_alt = "GATE CSE 2027, what 36 years of GATE papers reveal. The analysis covers 3,406 questions across 46 papers and finds 22 topics worth nearly half the marks and 376 recurring solution patterns."
    guide_redirect = out / 'gate2027' / 'index.html'
    guide_redirect.parent.mkdir(parents=True, exist_ok=True)
    guide_redirect.write_text(
        f'''<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="robots" content="noindex">
  <meta http-equiv="refresh" content="0; url={guide_url}">
  <title>{guide_title}</title>
  <meta name="description" content="{guide_description}">
  <meta property="og:type" content="article">
  <meta property="og:url" content="{site_url}gate2027">
  <meta property="og:title" content="{guide_title}">
  <meta property="og:description" content="{guide_description}">
  <meta property="og:image" content="{guide_image}">
  <meta property="og:image:width" content="640">
  <meta property="og:image:height" content="400">
  <meta property="og:image:alt" content="{guide_image_alt}">
  <meta name="twitter:card" content="summary_large_image">
  <meta name="twitter:title" content="{guide_title}">
  <meta name="twitter:description" content="{guide_description}">
  <meta name="twitter:image" content="{guide_image}">
  <meta name="twitter:image:alt" content="{guide_image_alt}">
</head>
<body>
  <p><a href="{guide_url}">Read the GATE CSE 2027 preparation guide on Medium</a></p>
</body>
</html>
''',
        encoding='utf-8',
    )
    (out/'search.json').write_text(json.dumps(search,ensure_ascii=False))
    for item in search:
        render('search-docs/'+item['id'],title=item['title'],kind='searchdoc',item=item)
    # Offline: per-subject and per-paper packs, the always-cached core, the web app manifest and the service worker.
    (out/'manifest.webmanifest').write_text(json.dumps({'name':'GATE CS Archive','short_name':'GATE CS','description':f'GATE Computer Science previous-year questions, {inventory_years[0]}–{inventory_years[-1]}, with sources, answers and solutions.','start_url':'./','scope':'./','display':'standalone','background_color':'#f7f7f1','theme_color':'#006a51','icons':[{'src':'assets/icons/icon-192.png','sizes':'192x192','type':'image/png'},{'src':'assets/icons/icon-512.png','sizes':'512x512','type':'image/png'},{'src':'assets/icons/maskable-512.png','sizes':'512x512','type':'image/png','purpose':'maskable'}]},indent=1))
    core=['','papers/','about/','mock/','mock/pool.json','assets/mock.css','assets/mock-core.js','assets/mock.js']+(['weightage/'] if weights else [])+['manifest.webmanifest','assets/style.css','assets/app.js','assets/offline.js','assets/steps.js']+sorted('assets/steps/'+f.name for f in (ROOT/'site-static/steps').glob('*.js'))+['assets/icons/icon-192.png','assets/icons/nlplug-mark.svg']
    if has_math:core+=['assets/vendor/katex/katex.min.css','assets/vendor/katex/katex.min.js']+['assets/vendor/katex/fonts/'+f.name for f in sorted((katex_dir/'fonts').glob('*.woff2'))]
    pack_index,core_files,offline_total=site_features.write_offline(out,packs,core)
    render('offline',title='Study without a connection.',kind='offline',packs=pack_index,offline_total=offline_total)
    site_features.finish_offline(out,core_files,(ROOT/'templates/site/sw.js').read_text())
    assert collections.Counter(subject_seen)==collections.Counter(seen)==collections.Counter(paper_seen)
    if args.release:
        # Search engines: every indexable page, plus a robots.txt that points to it (read only at a domain root, so it matters once the site has its own domain).
        (out/'sitemap.xml').write_text('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'+''.join(f'<url><loc>{xml_escape(u)}</loc></url>\n' for u in sitemap)+'</urlset>\n')
        (out/'robots.txt').write_text(f'User-agent: *\nAllow: /\nSitemap: {site_url}sitemap.xml\n')
        # IndexNow (Bing, Yandex and others): the key file proves the site is ours; indexnow.json lets the
        # deploy workflow submit only the pages whose HTML changed since the last deploy (scripts/indexnow.py).
        key=str(settings.get('indexnow_key') or '')
        if key:
            if not re.fullmatch(r'[A-Za-z0-9-]{8,128}',key):raise SystemExit('indexnow_key must be 8-128 letters, digits or dashes')
            (out/(key+'.txt')).write_text(key)
            pages={u:hashlib.sha256((out/u.removeprefix(site_url)/'index.html').read_bytes()).hexdigest()[:16] for u in sitemap}
            (out/'indexnow.json').write_text(json.dumps({'key':key,'pages':pages},separators=(',',':')))
    (out/'build-report.json').write_text(json.dumps({'mode':'release' if args.release else 'private-preview','redrawn_questions':redrawn,'redrawn_text_shown':show_redrawn,'redrawn_by_paper':redrawn_by_paper,'questions':len(questions),'papers':len(papers),'subject_counts':counts,'limitations':issues,'original_crop_questions':len(crop_assets),'original_crop_parts':sum(map(len,crop_assets.values())),'topic_review_counts':dict(topic_review_counts),'topic_nonreviewed_ids':nonreviewed_topics},indent=2))
    print(f'Built {"RELEASE" if args.release else "PRIVATE PREVIEW"}: {len(questions)} questions, {len(papers)} papers, {len(groups)} subjects in {out}')
    print('\n'.join(issues))
if __name__=='__main__':main()
