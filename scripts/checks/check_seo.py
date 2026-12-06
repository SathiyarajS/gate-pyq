#!/usr/bin/env python3
"""Check the search-engine basics of a release build: python scripts/checks/check_seo.py _site

Every indexable page has a unique title, a meta description, a self canonical and Open Graph tags,
every question has its own page in the sitemap, and search-index pages and redirects stay out of it.
"""
import json, re, sys
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree

site = Path(sys.argv[1] if len(sys.argv) > 1 else '_site').resolve()
problems = []
report = json.loads((site / 'build-report.json').read_text())
if report.get('mode') != 'release':
    sys.exit('check_seo.py needs a release build (python scripts/build_site.py --release)')

ns = {'s': 'http://www.sitemaps.org/schemas/sitemap/0.9'}
urls = [e.text for e in ElementTree.parse(site / 'sitemap.xml').getroot().findall('s:url/s:loc', ns)]
base = re.match(r'Sitemap: (\S+)sitemap\.xml', (site / 'robots.txt').read_text().splitlines()[-1]).group(1)
if len(urls) != len(set(urls)):
    problems.append('sitemap.xml lists a page twice')
question_urls = [u for u in urls if u.startswith(base + 'q/')]
if len(question_urls) != report['questions']:
    problems.append(f"sitemap.xml has {len(question_urls)} question pages for {report['questions']} questions")

titles = Counter()
for url in urls:
    path = site / url.removeprefix(base) / 'index.html'
    if not path.exists():
        problems.append(f'sitemap.xml lists a missing page: {url}'); continue
    head = path.read_text()[:20000].split('</head>', 1)[0]
    title = re.search(r'<title>(.*?)</title>', head)
    titles[title.group(1) if title else ''] += 1
    for label, pattern in (('description', r'<meta name="description" content="[^"]{50,}"'),
                           ('canonical', r'<link rel="canonical" href="' + re.escape(url) + '"'),
                           ('og:title', r'<meta property="og:title" content="[^"]+"'),
                           ('og:image', r'<meta property="og:image" content="' + re.escape(base) + r'assets/icons/og-image\.png"')):
        if not re.search(pattern, head):
            problems.append(f'{url}: no {label}')
    if 'noindex' in head:
        problems.append(f'{url}: in sitemap.xml but marked noindex')
    for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', head, re.S):
        json.loads(block)
problems += [f'title used on {n} pages: {t}' for t, n in titles.items() if n > 1 and not t.startswith('All papers')]

for doc in list((site / 'search-docs').glob('*/index.html'))[:50]:
    if '<meta name="robots" content="noindex,follow">' not in doc.read_text()[:3000]:
        problems.append(f'{doc.relative_to(site)}: search-index page is indexable')
manifest = site / 'indexnow.json'
if manifest.exists():
    data = json.loads(manifest.read_text())
    if set(data['pages']) != set(urls):
        problems.append('indexnow.json does not list exactly the sitemap pages')
    if (site / (data['key'] + '.txt')).read_text() != data['key']:
        problems.append('IndexNow key file does not match the key')
for kind in ('analysis',):
    analyses = [u for u in urls if re.fullmatch(re.escape(base) + r'papers/[^/]+/analysis/', u)]
    if len(analyses) != len(list((site / 'papers').glob('*/index.html'))):
        problems.append(f'{len(analyses)} paper analysis pages in sitemap.xml for {len(list((site / "papers").glob("*/index.html")))} papers')
if not (site / 'assets/icons/og-image.png').exists():
    problems.append('assets/icons/og-image.png is missing')

print(f'SEO check: {len(urls)} pages in sitemap.xml ({len(question_urls)} questions), {len(problems)} problems')
for p in problems[:30]:
    print('  ' + p)
sys.exit(1 if problems else 0)
