import http.server, socketserver
class H(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header('Cache-Control','no-store'); super().end_headers()
socketserver.TCPServer.allow_reuse_address=True
with socketserver.TCPServer(('',8765),H) as s:
    print('Bird Migration Explorer on http://localhost:8765/index.html'); s.serve_forever()
