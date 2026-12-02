"""The OBS overlay server: who may connect, what it serves, when it sends."""
import http.client
import json

import pytest

from echotype import overlay


@pytest.fixture
def server():
    srv = overlay.OverlayServer(port=0)
    assert srv.start() == ''
    yield srv
    srv.stop()


def get(srv, path, host=None):
    connection = http.client.HTTPConnection('127.0.0.1', srv.port, timeout=5)
    connection.request('GET', path, headers={'Host': host or '127.0.0.1:%d' % srv.port})
    response = connection.getresponse()
    body = response.read()
    connection.close()
    return response, body


def test_serves_the_page_and_font_only_to_this_computer(server):
    response, body = get(server, '/')
    assert response.status == 200 and b'EventSource' in body
    assert response.getheader('Access-Control-Allow-Origin') is None
    assert "default-src 'none'" in response.getheader('Content-Security-Policy')
    assert get(server, '/', 'localhost:%d' % server.port)[0].status == 200
    assert get(server, '/font.ttf')[0].getheader('Content-Type') == 'font/ttf'
    # A web page that renamed itself to point at 127.0.0.1 (DNS rebinding) is refused.
    assert get(server, '/', 'attacker.example:%d' % server.port)[0].status == 403
    assert get(server, '/state', 'attacker.example')[0].status == 403
    assert get(server, '/nothing')[0].status == 404
    assert get(server, '/favicon.ico')[0].status == 204


def test_listens_on_loopback_only(server):
    assert server.httpd.server_address[0] == '127.0.0.1'


def test_a_taken_port_is_reported():
    first = overlay.OverlayServer(port=0)
    assert first.start() == ''
    try:
        second = overlay.OverlayServer(port=first.port)
        assert second.start() != '' and not second.running
    finally:
        first.stop()


def test_events_stream_the_latest_message_then_new_ones(server):
    server.publish({'caption': 'FIRST'})
    connection = http.client.HTTPConnection('127.0.0.1', server.port, timeout=5)
    connection.request('GET', '/events', headers={'Host': '127.0.0.1:%d' % server.port})
    response = connection.getresponse()
    assert response.getheader('Content-Type').startswith('text/event-stream')

    def message():
        while True:
            line = response.fp.readline().decode()
            if line.startswith('data: '):
                return json.loads(line[6:])
    assert message() == {'caption': 'FIRST'}
    server.publish({'caption': 'SECOND WORDS'})
    assert message() == {'caption': 'SECOND WORDS'}
    assert server.connected() == 1
    server.stop()
    assert response.fp.readline() in (b'', b'\r\n', b'\n')
    connection.close()


class Recorder:
    def __init__(self):
        self.sent = []

    def publish(self, message):
        self.sent.append(message)


def test_feed_sends_only_changes_and_clock_corrections():
    out = Recorder()
    feed = overlay.Feed(out)
    words = {'caption': 'HELLO', 'style': {}}
    assert feed.update(words, 10.0, True, now=100.0)
    assert out.sent[-1]['clock'] == {'position': 10.0, 'at': 100.0, 'playing': True, 'rate': 1.0}
    assert not feed.update(words, 10.5, True, now=100.5)          # the page's clock is right
    assert not feed.update(dict(words), 11.02, True, now=101.0)   # equal content, small drift
    assert feed.update(words, 13.0, True, now=101.1)               # a seek
    assert feed.update({'caption': 'HELLO THERE', 'style': {}}, 13.1, True, now=101.2)
    assert feed.update({'caption': 'HELLO THERE', 'style': {}}, 13.1, False, now=101.3)   # pause
    assert not feed.update({'caption': 'HELLO THERE', 'style': {}}, 13.1, False, now=120.0)
    assert feed.update({'caption': 'HELLO THERE', 'style': {}}, 13.1, True, now=121.0)
    assert feed.update({'caption': 'HELLO THERE', 'style': {}}, 13.1 + 6 * .999, True, now=127.0)  # resync
    assert all('clock' in m for m in out.sent) and len(out.sent) == 6
