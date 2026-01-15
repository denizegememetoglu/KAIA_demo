#!/usr/bin/env python3
"""
Basit HTTP Server Test
"""
import http.server
import socketserver
import threading
import time

PORT = 8008

class TestHandler(http.server.SimpleHTTPRequestHandler):
    def do_GET(self):
        if self.path == '/':
            self.send_response(200)
            self.send_header('Content-type', 'text/html')
            self.end_headers()
            self.wfile.write(b"""
            <html>
            <head><title>KAIA Test</title></head>
            <body style="background: #f0f9ff; padding: 20px;">
                <h1 style="color: #059669;">✅ NETWORK TEST SUCCESSFUL!</h1>
                <h2>Server çalışıyor ve bağlantı kurulabiliyor!</h2>
                <p>Test sayfaları:</p>
                <ul>
                <li><a href="/calendar">Calendar Test</a></li>
                <li><a href="/assignments">Assignments Test</a></li>
                <li><a href="/grades">Grades Test</a></li>
                </ul>
                <p>Port: 8008</p>
            </body>
            </html>
            """)

        elif self.path == '/calendar':
            self.send_response(200)
            self.send_header('Content-type', 'text/html')
            self.end_headers()
            self.wfile.write(b"""
            <html>
            <head><title>Calendar Test</title></head>
            <body style="background: #fef3c7; padding: 20px;">
                <h1 style="color: #dc2626;">✅ CALENDAR PAGE WORKS!</h1>
                <p>Bu sayfa çalışıyor demek ki network sorunsuz!</p>
                <a href="/">← Back</a>
            </body>
            </html>
            """)

        elif self.path == '/assignments':
            self.send_response(200)
            self.send_header('Content-type', 'text/html')
            self.end_headers()
            self.wfile.write(b"""
            <html>
            <head><title>Assignments Test</title></head>
            <body style="background: #fee2e2; padding: 20px;">
                <h1 style="color: #b91c1c;">✅ ASSIGNMENTS PAGE WORKS!</h1>
                <p>Bu sayfa çalışıyor demek ki network sorunsuz!</p>
                <a href="/">← Back</a>
            </body>
            </html>
            """)

        elif self.path == '/grades':
            self.send_response(200)
            self.send_header('Content-type', 'text/html')
            self.end_headers()
            self.wfile.write(b"""
            <html>
            <head><title>Grades Test</title></head>
            <body style="background: #f3e8ff; padding: 20px;">
                <h1 style="color: #7c3aed;">✅ GRADES PAGE WORKS!</h1>
                <p>Bu sayfa çalışıyor demek ki network sorunsuz!</p>
                <a href="/">← Back</a>
            </body>
            </html>
            """)

        else:
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"Page not found")

    def log_message(self, format, *args):
        pass  # Suppress logs

print("🚀 Starting simple HTTP server on port 8008...")
print("🌐 Test URLs:")
print("   http://localhost:8008/")
print("   http://localhost:8008/calendar")
print("   http://localhost:8008/assignments")
print("   http://localhost:8008/grades")
print("")
print("🛑 Press Ctrl+C to stop")

try:
    with socketserver.TCPServer(("", PORT), TestHandler) as httpd:
        httpd.serve_forever()
except KeyboardInterrupt:
    print("\n👋 Server stopped")

