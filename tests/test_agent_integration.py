import http.client
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from engine.web import CinemaHandler


class AgentDouble(BaseHTTPRequestHandler):
    seen = None

    def do_GET(self):
        type(self).seen = {
            "path": self.path,
            "gateway": self.headers.get("X-Agent-Gateway"),
            "actor": self.headers.get("X-Agent-Actor"),
            "host": self.headers.get("Host"),
        }
        body = b"agent-ok"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


def _serve(server):
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return thread


def test_same_origin_agent_proxy_strips_browser_identity_and_injects_gateway():
    gateway = "g" * 40
    with ThreadingHTTPServer(("127.0.0.1", 0), AgentDouble) as agent:
        agent_thread = _serve(agent)
        with ThreadingHTTPServer(("127.0.0.1", 0), CinemaHandler) as cinema:
            cinema.allowed_hosts = {"127.0.0.1", "localhost"}
            cinema.behind_proxy = False
            cinema.tls = False
            cinema.auth = None
            cinema.agent_port = agent.server_port
            cinema.agent_gateway_token = gateway
            cinema_thread = _serve(cinema)
            connection = http.client.HTTPConnection("127.0.0.1", cinema.server_port, timeout=5)
            try:
                connection.request(
                    "GET", "/agent/test?x=1",
                    headers={
                        "Host": f"127.0.0.1:{cinema.server_port}",
                        "X-Agent-Gateway": "browser-spoof",
                        "X-Agent-Actor": "browser-spoof",
                    },
                )
                response = connection.getresponse()
                assert response.status == 200
                assert response.read() == b"agent-ok"
            finally:
                connection.close()
                cinema.shutdown()
                cinema_thread.join()
        agent.shutdown()
        agent_thread.join()

    assert AgentDouble.seen == {
        "path": "/agent/test?x=1",
        "gateway": gateway,
        "actor": "local-demo",
        "host": f"127.0.0.1:{cinema.server_port}",
    }


def test_homepage_contains_same_origin_agent_entry():
    root = Path(__file__).resolve().parents[1]
    page = (root / "web" / "index.html").read_text(encoding="utf-8")
    assert 'href="/agent/"' in page
    assert "影灯" in page
