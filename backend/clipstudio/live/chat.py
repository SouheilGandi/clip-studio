"""Live chat messages as a signal: when chat suddenly goes fast, something happened.

Only the time of each message is kept (never names or text). Best effort: if chat can't be
reached the live is still clipped, just without this signal.
- Twitch: the public IRC chat, read anonymously (no account).
- Kick: the public Pusher websocket the Kick website itself uses, channel chatrooms.<id>.v2. Kick
  rotates the app key, so it is asked for again on each (re)connect (stream.kick_pusher).
"""
from __future__ import annotations

import json
import random
import socket
import ssl
import threading
import time
from typing import Optional

KICK_PUSHER = "wss://ws-{cluster}.pusher.com/app/{key}?protocol=7&client=js&version=8.4.0&flash=false"
TWITCH_IRC = ("irc.chat.twitch.tv", 6697)


class Chat:
    def __init__(self, platform: str, channel: str, chatroom: Optional[int] = None):
        self.platform, self.channel, self.chatroom = platform, channel, chatroom
        self.times: list[float] = []      # wall-clock time of each message
        self.connected = False
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="live-chat")

    def start(self) -> "Chat":
        if self.platform == "twitch" or (self.platform == "kick" and self.chatroom):
            self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()

    def take(self) -> list[float]:
        """Message times gathered since the last call."""
        with self._lock:
            out, self.times = self.times, []
        return out

    def _got(self) -> None:
        with self._lock:
            self.times.append(time.time())

    def _loop(self) -> None:
        backoff = 2.0
        while not self._stop.is_set():
            try:
                (self._twitch if self.platform == "twitch" else self._kick)()
                backoff = 2.0
            except Exception:
                pass
            self.connected = False
            if self._stop.wait(backoff + random.random()):
                break
            backoff = min(backoff * 2, 120)

    def _twitch(self) -> None:
        raw = socket.create_connection(TWITCH_IRC, timeout=30)
        sock = ssl.create_default_context().wrap_socket(raw, server_hostname=TWITCH_IRC[0])
        sock.settimeout(1.0)
        try:
            nick = f"justinfan{random.randint(10000, 99999)}"
            sock.sendall(f"NICK {nick}\r\nJOIN #{self.channel}\r\n".encode())
            buf, last = b"", time.time()
            while not self._stop.is_set():
                try:
                    data = sock.recv(65536)
                except socket.timeout:
                    if time.time() - last > 360:  # Twitch pings every ~5 min: silence means dead
                        return
                    continue
                if not data:
                    return
                last = time.time()
                buf += data
                *lines, buf = buf.split(b"\r\n")
                for ln in lines:
                    if ln.startswith(b"PING"):
                        sock.sendall(b"PONG" + ln[4:] + b"\r\n")
                    elif b" PRIVMSG #" in ln:
                        self.connected = True
                        self._got()
                    elif b" 366 " in ln:  # end of the JOIN reply: we are in
                        self.connected = True
        finally:
            sock.close()

    def _kick(self) -> None:
        from websockets.sync.client import connect

        from .stream import kick_pusher
        key, cluster = kick_pusher()
        with connect(KICK_PUSHER.format(key=key, cluster=cluster), open_timeout=30, close_timeout=5) as ws:
            ws.send(json.dumps({"event": "pusher:subscribe",
                                "data": {"auth": "", "channel": f"chatrooms.{self.chatroom}.v2"}}))
            last = time.time()
            while not self._stop.is_set():
                try:
                    raw = ws.recv(timeout=1.0)
                except TimeoutError:
                    if time.time() - last > 180:
                        ws.send(json.dumps({"event": "pusher:ping", "data": {}}))
                        last = time.time()
                    continue
                last = time.time()
                try:
                    ev = json.loads(raw).get("event", "")
                except (ValueError, AttributeError):
                    continue
                if ev == "pusher:error":
                    return  # e.g. 4001 key retired: reconnect with a freshly asked key
                if ev == "pusher:ping":
                    ws.send(json.dumps({"event": "pusher:pong", "data": {}}))
                elif ev == "pusher_internal:subscription_succeeded":
                    self.connected = True
                elif ev.endswith("ChatMessageEvent"):
                    self.connected = True
                    self._got()
