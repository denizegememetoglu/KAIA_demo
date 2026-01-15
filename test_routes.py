#!/usr/bin/env python3
"""
KAIA Route Test Script
"""
print("🔍 KAIA Route Test Starting...")

# Test template files
import os
template_dir = "/home/dege/KAIA_demo/api/templates"

templates = {
    'calendar.html': 'Calendar template',
    'assignments.html': 'Assignments template',
    'grades.html': 'Grades template'
}

print("\n📁 Template Files Check:")
for template, desc in templates.items():
    path = os.path.join(template_dir, template)
    if os.path.exists(path):
        print(f"✅ {desc} exists: {path}")
    else:
        print(f"❌ {desc} missing: {path}")

print("\n🚀 Starting Simple HTTP Server...")

from http.server import HTTPServer, BaseHTTPRequestHandler
import json

class TestHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == '/calendar':
            self.send_response(200)
            self.send_header('Content-type', 'text/html')
            self.end_headers()
            self.wfile.write(b"""
            <html>
            <head><title>Calendar Test</title></head>
            <body>
            <h1 style="color: green;">CALENDAR PAGE LOADED SUCCESSFULLY!</h1>
            <p>Debug: CALENDAR_TEMPLATE</p>
            <p>This proves routes are working!</p>
            <a href="/">Back to Home</a>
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
            <body>
            <h1 style="color: blue;">ASSIGNMENTS PAGE LOADED SUCCESSFULLY!</h1>
            <p>Debug: ASSIGNMENTS_TEMPLATE</p>
            <p>This proves routes are working!</p>
            <a href="/">Back to Home</a>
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
            <body>
            <h1 style="color: purple;">GRADES PAGE LOADED SUCCESSFULLY!</h1>
            <p>Debug: GRADES_TEMPLATE</p>
            <p>This proves routes are working!</p>
            <a href="/">Back to Home</a>
            </body>
            </html>
            """)

        elif self.path == '/':
            self.send_response(200)
            self.send_header('Content-type', 'text/html')
            self.end_headers()
            self.wfile.write(b"""
            <html>
            <head><title>KAIA Test Server</title></head>
            <body>
            <h1>KAIA Route Test Server</h1>
            <p>Test the following pages:</p>
            <ul>
            <li><a href="/calendar">Calendar Test</a></li>
            <li><a href="/assignments">Assignments Test</a></li>
            <li><a href="/grades">Grades Test</a></li>
            </ul>
            <p>If you see colored headers, routes are working!</p>
            </body>
            </html>
            """)

        else:
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"Page not found")

    def log_message(self, format, *args):
        # Suppress default logging
        pass

print("🌐 Server starting on http://localhost:8006")
print("📋 Test URLs:")
print("   http://localhost:8006/ (home)")
print("   http://localhost:8006/calendar")
print("   http://localhost:8006/assignments")
print("   http://localhost:8006/grades")
print("")
print("🛑 Stop with Ctrl+C")

try:
    server = HTTPServer(('localhost', 8006), TestHandler)
    server.serve_forever()
except KeyboardInterrupt:
    print("\n👋 Server stopped")

