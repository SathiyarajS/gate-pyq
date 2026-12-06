import http.server, json, sys, tempfile, threading, unittest
from pathlib import Path
from unittest import mock
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import indexnow


class Server:
    """A local HTTP server: GET returns `body`, POST records the request."""
    def __init__(self, body=b'', status=200):
        posts = self.posts = []
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(self):
                self.send_response(status); self.end_headers(); self.wfile.write(body)
            def do_POST(self):
                posts.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                self.send_response(200); self.end_headers()
        self.httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = f'http://127.0.0.1:{self.httpd.server_port}/'
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
    def close(self): self.httpd.shutdown(); self.httpd.server_close()


class IndexNowTest(unittest.TestCase):
    def site(self, base, pages):
        d = Path(tempfile.mkdtemp())
        (d / 'indexnow.json').write_text(json.dumps({'key': 'abc12345', 'pages': {base + p: h for p, h in pages.items()}}))
        return d

    def test_lists_only_new_and_changed_pages(self):
        server = Server()
        try:
            old = {'key': 'abc12345', 'pages': {server.url + 'a/': '1', server.url + 'b/': '2', server.url + 'gone/': '9'}}
            server.httpd.RequestHandlerClass.do_GET = lambda h: (h.send_response(200), h.end_headers(), h.wfile.write(json.dumps(old).encode()))
            site = self.site(server.url, {'a/': '1', 'b/': 'changed', 'c/': 'new'})
            out = site / 'list.txt'
            indexnow.changed(site, out)
            self.assertEqual(out.read_text().split(), [server.url + 'b/', server.url + 'c/'])
        finally:
            server.close()

    def test_lists_every_page_without_a_live_manifest(self):
        server = Server(status=404)
        try:
            site = self.site(server.url, {'a/': '1', 'b/': '2'})
            indexnow.changed(site, site / 'list.txt')
            self.assertEqual(len((site / 'list.txt').read_text().split()), 2)
        finally:
            server.close()

    def test_submits_in_batches_with_key_location(self):
        server = Server()
        try:
            site = self.site('https://gate.example.org/', {'a/': '1'})
            urls = [f'https://gate.example.org/q/{i}/' for i in range(10_005)]
            (site / 'list.txt').write_text('\n'.join(urls))
            with mock.patch.object(indexnow, 'ENDPOINT', server.url + 'indexnow'):
                indexnow.submit(site / 'list.txt', site)
            self.assertEqual([len(p['urlList']) for p in server.posts], [10_000, 5])
            self.assertEqual(server.posts[0]['host'], 'gate.example.org')
            self.assertEqual(server.posts[0]['keyLocation'], 'https://gate.example.org/abc12345.txt')
        finally:
            server.close()


if __name__ == '__main__': unittest.main()
