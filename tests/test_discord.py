"""Discord status: the IPC protocol against a fake Discord, throttling, clearing."""
import json
import socket
import struct
import threading
import time

from echotype import discord


class FakeDiscord:
    def __init__(self, path, refuse=False):
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(str(path))
        self.server.listen(4)
        self.refuse = refuse
        self.handshakes, self.activities = [], []
        threading.Thread(target=self.serve, daemon=True).start()

    def read(self, conn):
        head = conn.recv(8, socket.MSG_WAITALL)
        if len(head) < 8:
            return None, None
        op, size = struct.unpack('<II', head)
        return op, json.loads(conn.recv(size, socket.MSG_WAITALL))

    def serve(self):
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            op, hello = self.read(conn)
            self.handshakes.append(hello)
            if self.refuse:
                conn.sendall(discord.frame(2, {'code': 4000, 'message': 'Invalid Client ID'}))
                conn.close()
                continue
            conn.sendall(discord.frame(1, {'evt': 'READY', 'cmd': 'DISPATCH', 'data': {}}))
            while True:
                op, message = self.read(conn)
                if op is None:
                    break
                self.activities.append(message['args'].get('activity'))
                conn.sendall(discord.frame(1, {'cmd': 'SET_ACTIVITY', 'nonce': message['nonce'], 'data': {}}))

    def close(self):
        self.server.close()


def wait_for(check, seconds=3.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(.02)
    return False


def test_activity_fields():
    a = discord.activity('Song', 'Someone', None, 30.0, 180.0, now=1000.0)
    assert a == {'type': 2, 'details': 'Song', 'state': 'by Someone',
                 'timestamps': {'start': 970_000, 'end': 1_150_000}}
    b = discord.activity('X', '', 'a line being sung', None, None)
    assert b['details'] == 'X⠀' and b['state'] == 'a line being sung' and 'timestamps' not in b
    assert len(discord.activity('t' * 300, '')['details']) == 128
    paths = discord.socket_paths({'XDG_RUNTIME_DIR': '/run/user/5'})
    assert paths[0] == '/run/user/5/discord-ipc-0'
    assert '/run/user/5/app/com.discordapp.Discord/discord-ipc-0' in paths


def test_presence_sends_throttles_and_clears(tmp_path, monkeypatch):
    monkeypatch.setattr(discord, 'MIN_GAP', .3)
    fake = FakeDiscord(tmp_path / 'discord-ipc-0')
    presence = discord.Presence('123', paths=[str(tmp_path / 'nothing'), str(tmp_path / 'discord-ipc-0')])
    one = discord.activity('One', 'A')
    presence.set(one)
    assert wait_for(lambda: fake.activities == [one])
    assert fake.handshakes == [{'v': 1, 'client_id': '123'}]
    presence.set(one)                                  # unchanged: nothing sent
    for name in ('Two', 'Three', 'Four'):              # quick changes: only the last one goes out
        presence.set(discord.activity(name, 'A'))
    assert wait_for(lambda: len(fake.activities) == 2)
    time.sleep(.5)
    assert [a['details'] for a in fake.activities] == ['One', 'Four']
    presence.stop()
    assert wait_for(lambda: fake.activities[-1] is None)  # status cleared when EchoType closes
    fake.close()


def test_wrong_application_id_is_not_retried_in_a_loop(tmp_path, monkeypatch):
    monkeypatch.setattr(discord, 'RETRY', 60)
    fake = FakeDiscord(tmp_path / 'discord-ipc-0', refuse=True)
    presence = discord.Presence('1', paths=[str(tmp_path / 'discord-ipc-0')])
    presence.set(discord.activity('One', 'A'))
    assert wait_for(lambda: len(fake.handshakes) == 1)
    time.sleep(.4)
    assert len(fake.handshakes) == 1 and not presence.connected
    started = time.monotonic()
    presence.stop()
    assert time.monotonic() - started < 1.5
    fake.close()
