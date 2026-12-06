#!/usr/bin/env python3
"""Tell IndexNow search engines (Bing, Yandex, Seznam, Naver…) which pages changed.

  python scripts/indexnow.py changed _site OUT.txt   # compare with the live site's indexnow.json
  python scripts/indexnow.py submit OUT.txt _site    # send the list; run after the deploy
  python scripts/indexnow.py all https://gate.nlplug.com/ DIR   # resubmit every live page (manual workflow)

The build writes indexnow.json ({"key":…, "pages": {url: hash}}). `changed` downloads the copy
that is live now and lists every page that is new or whose HTML changed; if the live site has
none (first deploy), every page is listed. `submit` posts the list in batches of 10,000.
Neither step ever fails the workflow because of the network: they print what happened.
"""
import json, sys, urllib.error, urllib.request
from pathlib import Path
from urllib.parse import urlparse

ENDPOINT = 'https://api.indexnow.org/indexnow'
BATCH = 10_000


def manifest(site):
    return json.loads((Path(site) / 'indexnow.json').read_text())


def site_url(pages):
    first = next(iter(pages))
    parsed = urlparse(first)
    return f'{parsed.scheme}://{parsed.netloc}/'


def changed(site, out):
    new = manifest(site)['pages']
    if not new:
        Path(out).write_text(''); print('IndexNow: no pages'); return
    live = site_url(new) + 'indexnow.json'
    try:
        with urllib.request.urlopen(urllib.request.Request(live, headers={'User-Agent': 'gate-pyq-deploy'}), timeout=30) as r:
            old = json.loads(r.read()).get('pages', {})
    except (urllib.error.URLError, ValueError, TimeoutError) as e:
        print(f'IndexNow: no live manifest at {live} ({e}); listing every page'); old = {}
    urls = [u for u, h in new.items() if old.get(u) != h]
    Path(out).write_text(''.join(u + '\n' for u in urls))
    print(f'IndexNow: {len(urls)} of {len(new)} pages are new or changed')


def submit(listing, site):
    urls = [u for u in Path(listing).read_text().split() if u]
    if not urls:
        print('IndexNow: nothing to submit'); return
    key = manifest(site)['key']; base = site_url({u: 1 for u in urls})
    for i in range(0, len(urls), BATCH):
        body = json.dumps({'host': urlparse(base).netloc, 'key': key, 'keyLocation': f'{base}{key}.txt', 'urlList': urls[i:i + BATCH]}).encode()
        request = urllib.request.Request(ENDPOINT, data=body, headers={'Content-Type': 'application/json; charset=utf-8'})
        try:
            with urllib.request.urlopen(request, timeout=60) as r:
                print(f'IndexNow: submitted {len(urls[i:i + BATCH])} URLs, HTTP {r.status}')
        except urllib.error.HTTPError as e:
            print(f'IndexNow: HTTP {e.code} for {len(urls[i:i + BATCH])} URLs: {e.read()[:300]!r}')
        except (urllib.error.URLError, TimeoutError) as e:
            print(f'IndexNow: request failed: {e}')


def everything(base, folder):
    """Download the live indexnow.json into folder and submit every page in it."""
    folder = Path(folder); folder.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(urllib.request.Request(base.rstrip('/') + '/indexnow.json', headers={'User-Agent': 'gate-pyq-deploy'}), timeout=30) as r:
        (folder / 'indexnow.json').write_bytes(r.read())
    (folder / 'indexnow.txt').write_text(''.join(u + '\n' for u in manifest(folder)['pages']))
    submit(folder / 'indexnow.txt', folder)


if __name__ == '__main__':
    if len(sys.argv) != 4 or sys.argv[1] not in ('changed', 'submit', 'all'):
        sys.exit(__doc__)
    {'changed': changed, 'submit': submit, 'all': everything}[sys.argv[1]](sys.argv[2], sys.argv[3])
