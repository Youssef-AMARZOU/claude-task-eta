import http.client
import json
import socket
import threading

import pytest

from claude_task_eta.cli import main
from claude_task_eta.monitor import Monitor
from claude_task_eta.web import make_server


@pytest.fixture
def get(make_log):
    make_log(text="x</script><b>: 50%|█ | 5/10 [00:05<00:05, 1.00it/s]\n")
    server = make_server(Monitor(), "fr", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    assert server.server_address[0] == "127.0.0.1"

    def request(path, host="127.0.0.1:{port}"):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        c.request("GET", path, headers={"Host": host.format(port=port)})
        return c.getresponse()

    yield request
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("host", ["evil.example", "evil.example:{port}", "127.0.0.1", "127.0.0.1:1", ""])
@pytest.mark.parametrize("path", ["/", "/events"])
def test_foreign_host_is_refused(get, path, host):
    assert get(path, host).status == 403


def test_page_is_self_contained(get):
    r = get("/", "localhost:{port}")
    html = r.read().decode()
    csp = r.getheader("Content-Security-Policy")
    assert r.status == 200 and "default-src 'none'" in csp and "script-src 'nonce-" in csp
    assert "http://" not in html and "https://" not in html and "__" not in html
    assert get("/../cli.py").status == 404


def test_events_stream_parsed_values(get):
    response = get("/events")
    v = json.loads(response.readline()[6:])
    assert v["task"]["pct"] == 50 and v["task"]["label"] == "x</script><b>"


def test_busy_port_is_an_error(capsys):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        assert main(["--web", "--no-open", "--port", str(s.getsockname()[1])]) == 1
    assert "not available" in capsys.readouterr().err
