# Online play for two people, over a free public MQTT relay. Standard library only.
# The web page (web/page.html) speaks the same protocol, so the two can play each other.
#
# The host listens on uttt-shadowz/CODE/host, the guest on .../guest. Messages are JSON.
# The host owns the game: it sends the whole move list ("state") whenever the guest is
# behind. Guest messages carry the guest's token; host messages carry it as "to".
# Moves are numbers 0-80: board * 9 + cell.
#
# The relay is public: anyone who knows or watches the topics can read them.

import json
import secrets
import socket
import ssl
import threading
import time
from collections import deque

from game import Game

HOST: str = "broker.emqx.io"
PORT: int = 8883
TLS: bool = True

ROOM: str = "uttt-shadowz/"
LETTERS: str = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
BEAT: float = 3.0       # seconds between "still here" messages
SILENCE: float = 12.0   # this long without one: the other player is gone
PING: float = 20.0      # keeps the connection to the relay open
LARGEST: int = 65536    # bytes in one message


def random_code(length: int) -> str:
    return "".join(secrets.choice(LETTERS) for _ in range(length))


def clean_code(text: str) -> str:
    return "".join(c for c in text.upper() if c.isascii() and c.isalnum())


def replay(moves: list) -> Game | None:
    # The game after these moves, or None if any is not allowed.
    game: Game = Game()
    for move in moves:
        if type(move) is not int or not 0 <= move <= 80 or not game.play(*divmod(move, 9)):
            return None
    return game


# ---- MQTT 3.1.1, only as much as is needed ----

def text_field(text: str) -> bytes:
    data: bytes = text.encode()
    return len(data).to_bytes(2, "big") + data


def packet(kind: int, body: bytes = b"") -> bytes:
    size: int = len(body)
    length: bytearray = bytearray()
    while True:
        size, digit = divmod(size, 128)
        length.append(digit | (128 if size else 0))
        if not size:
            return bytes((kind,)) + bytes(length) + body


def take_packet(buffer: bytearray) -> tuple[int, bytes] | None:
    # Remove one whole packet from the front: (first byte, body).
    size, shift, at = 0, 0, 1
    while True:
        if at >= len(buffer):
            return None
        size |= (buffer[at] & 127) << shift
        shift += 7
        at += 1
        if not buffer[at - 1] & 128:
            break
        if shift > 21:
            raise OSError("bad message from the relay")
    if size > LARGEST:
        raise OSError("message too large")
    if len(buffer) < at + size:
        return None
    first: int = buffer[0]
    body: bytes = bytes(buffer[at:at + size])
    del buffer[:at + size]
    return first, body


class Online:
    # One seat in one game. A thread does the talking; read moves through snapshot().

    def __init__(self, role: str, code: str) -> None:
        self.role: str = role                   # "host" or "guest"
        self.code: str = code
        self.token: str = random_code(16) if role == "guest" else ""
        self.guest: str = ""                    # host: who has the other seat
        self.moves: list[int] = []
        self.number: int = 1                    # game number; goes up with rematches
        self.host_x: bool = True
        self.connected: bool = False            # the other player is there
        self.ready: bool = False                # the relay is there
        self.trouble: str = ""
        self.mine: bool = False                 # rematch asked for
        self.theirs: bool = False
        self.ended: bool = False                # nothing more will happen
        self.version: int = 0                   # goes up when anything shown changes
        self.heard: float = 0.0
        self.outbox: deque[bytes] = deque()
        self.lock: threading.RLock = threading.RLock()
        self.stopping: threading.Event = threading.Event()
        self.thread: threading.Thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    @classmethod
    def host(cls) -> "Online":
        return cls("host", random_code(6))

    @classmethod
    def join(cls, code: str) -> "Online":
        return cls("guest", clean_code(code))

    # ---- For the window ----

    @property
    def side(self) -> int:      # 0 is X
        return 0 if (self.role == "host") == self.host_x else 1

    def snapshot(self) -> tuple[int, list[int]]:
        with self.lock:
            return self.version, self.moves[:]

    def status(self) -> str:
        with self.lock:
            if self.connected:
                game: Game | None = replay(self.moves)
                done: bool = game is not None and game.over
                more: str = (" Waiting for them to accept the rematch." if done and self.mine
                             else " They want a rematch." if done and self.theirs else " Connected.")
                return f"You are {'XO'[self.side]}.{more}"
            if self.trouble:
                return self.trouble
            if self.role == "host":
                return f"Code {self.code}. Waiting for the other player."
            return f"Joining {self.code}. The other player must have it open."

    def play(self, move: int) -> bool:
        with self.lock:
            game: Game | None = replay(self.moves)
            if not self.connected or game is None or game.player != self.side \
                    or not game.is_legal(*divmod(move, 9)):
                return False
            self.moves.append(move)
            self.send({"t": "move", "game": self.number, "n": len(self.moves) - 1, "move": move})
            self.version += 1
            return True

    def rematch(self) -> None:
        with self.lock:
            game: Game | None = replay(self.moves)
            if not self.connected or game is None or not game.over:
                return
            self.mine = True
            self.send({"t": "rematch", "game": self.number})
            self.start_again()
            self.version += 1

    def close(self) -> None:
        # Say goodbye and stop.
        with self.lock:
            if self.ready and not self.ended and (self.role == "guest" or self.guest):
                self.send({"t": "bye"})
        self.stopping.set()
        self.thread.join(2.0)

    # ---- Game protocol ----

    def send(self, message: dict, to: str = "") -> None:
        if not self.ready:
            return
        if self.role == "host":
            message, other = {**message, "to": to or self.guest}, "guest"
        else:
            message, other = {**message, "token": self.token}, "host"
        self.outbox.append(packet(0x30, text_field(f"{ROOM}{self.code}/{other}")
                                  + json.dumps(message, separators=(",", ":")).encode()))

    def send_state(self) -> None:
        self.send({"t": "state", "moves": self.moves, "hostX": self.host_x, "game": self.number})

    def start_again(self) -> None:
        # Once both ask, the host starts a new game with the sides swapped.
        game: Game | None = replay(self.moves)
        if self.role == "host" and self.mine and self.theirs and game is not None and game.over:
            self.mine = self.theirs = False
            self.moves = []
            self.number += 1
            self.host_x = not self.host_x
            self.send_state()

    def heard_them(self) -> bool:
        # True if they were not there before.
        self.heard = time.monotonic()
        new: bool = not self.connected
        self.connected, self.trouble = True, ""
        if new:
            self.version += 1
        return new

    def gone(self, why: str) -> None:
        self.connected, self.trouble = False, why
        self.version += 1

    def receive(self, data: dict) -> None:
        with self.lock:
            if not self.ended:
                (self.host_receive if self.role == "host" else self.guest_receive)(data)

    def host_receive(self, data: dict) -> None:
        token, kind = data.get("token"), data.get("t")
        if not isinstance(token, str) or not token:
            return
        if kind == "hello":
            # The first to join owns the other seat.
            if self.guest and self.guest != token:
                self.send({"t": "full"}, token)
                return
            self.guest = token
            self.heard_them()
            self.send_state()
            return
        if token != self.guest:
            return
        if kind == "bye":
            self.guest, self.theirs = "", False
            self.gone("The other player left. Waiting for someone to join.")
            return
        new: bool = self.heard_them()
        if kind == "ping":
            if new or data.get("game") != self.number or data.get("n") != len(self.moves):
                self.send_state()
        elif kind == "move":
            if not self.take_move(data):
                self.send_state()
        elif kind == "sync":
            self.send_state()
        elif kind == "rematch" and data.get("game") == self.number:
            self.theirs = True
            self.version += 1
            self.start_again()

    def guest_receive(self, data: dict) -> None:
        if data.get("to") != self.token:
            return
        kind = data.get("t")
        if kind in ("full", "bye"):
            self.ended = True
            self.gone("That game already has two players." if kind == "full" else "The host left the game.")
            return
        self.heard_them()
        if kind == "state":
            moves, number = data.get("moves"), data.get("game")
            if not isinstance(moves, list) or len(moves) > 81 or type(number) is not int:
                return
            theirs: Game | None = replay(moves)
            if theirs is None:
                return
            if number != self.number:
                self.mine = self.theirs = False
            self.number, self.host_x = number, bool(data.get("hostX"))
            # A move of ours may have been lost on the way: send it again.
            if len(self.moves) == len(moves) + 1 and self.moves[:len(moves)] == moves \
                    and theirs.player == self.side:
                self.send({"t": "move", "game": number, "n": len(moves), "move": self.moves[-1]})
            else:
                self.moves = moves[:]
            self.version += 1
        elif kind == "move":
            if not self.take_move(data):
                self.send({"t": "sync"})
        elif kind == "rematch" and data.get("game") == self.number:
            self.theirs = True
            self.version += 1

    def take_move(self, data: dict) -> bool:
        # The other player's move, if it fits.
        game: Game | None = replay(self.moves)
        move = data.get("move")
        if game is None or data.get("game") != self.number or data.get("n") != len(self.moves) \
                or game.player == self.side or type(move) is not int or not 0 <= move <= 80 \
                or not game.is_legal(*divmod(move, 9)):
            return False
        self.moves.append(move)
        self.version += 1
        return True

    def beat(self) -> None:
        with self.lock:
            if self.ended or not self.ready:
                return
            if self.connected and time.monotonic() - self.heard > SILENCE:
                self.gone("Lost the other player. Waiting for them to return.")
            if self.role == "host":
                if self.guest:
                    self.send({"t": "ping"})
            elif self.connected:
                self.send({"t": "ping", "game": self.number, "n": len(self.moves)})
            else:
                self.send({"t": "hello"})

    # ---- The thread ----

    def run(self) -> None:
        while not self.stopping.is_set():
            try:
                self.talk()
            except OSError as error:        # includes TLS errors
                with self.lock:
                    self.ready, self.connected = False, False
                    self.outbox.clear()
                    self.trouble = f"Cannot reach the online service ({error}). Trying again."
                    self.version += 1
                self.stopping.wait(3.0)

    def talk(self) -> None:
        # One connection to the relay, until it drops or close() is called.
        with socket.create_connection((HOST, PORT), timeout=10) as plain, \
                (ssl.create_default_context().wrap_socket(plain, server_hostname=HOST)
                 if TLS else plain) as link:
            # protocol level 4, clean session, keepalive 60 s
            link.sendall(packet(0x10, text_field("MQTT") + b"\x04\x02\x00\x3c"
                                + text_field("uttt-" + random_code(12))))
            buffer: bytearray = bytearray()
            pinged = arrived = time.monotonic()
            beat_at: float = 0.0
            while True:
                leaving: bool = self.stopping.is_set()      # read before sending the goodbye
                link.settimeout(10)
                while self.outbox:
                    link.sendall(self.outbox.popleft())
                if leaving:
                    link.sendall(packet(0xE0))
                    return
                now: float = time.monotonic()
                if now - pinged >= PING:
                    link.sendall(packet(0xC0))
                    pinged = now
                if self.ready and now >= beat_at:
                    self.beat()
                    beat_at = now + BEAT
                    continue        # send it before waiting
                if now - arrived > 2.5 * PING:
                    raise OSError("the relay stopped answering")
                link.settimeout(0.1)
                try:
                    data: bytes = link.recv(4096)
                except TimeoutError:
                    continue
                if not data:
                    raise OSError("the relay closed the connection")
                arrived = time.monotonic()
                buffer += data
                while (found := take_packet(buffer)) is not None:
                    self.handle(link, *found)

    def handle(self, link: socket.socket, first: int, body: bytes) -> None:
        kind: int = first >> 4
        if kind == 2:       # connected: ask for our topic
            if body[1:2] != b"\x00":
                raise OSError("the relay refused the connection")
            link.sendall(packet(0x82, b"\x00\x01" + text_field(f"{ROOM}{self.code}/{self.role}") + b"\x00"))
        elif kind == 9:     # subscribed
            if body[2:3] == b"\x80":
                raise OSError("the relay refused the topic")
            with self.lock:
                self.ready, self.trouble = True, ""
                self.version += 1
        elif kind == 3:     # a message
            at: int = 2 + int.from_bytes(body[:2], "big") + (2 if first & 6 else 0)
            try:
                data = json.loads(body[at:])
            except (ValueError, RecursionError):
                return
            if isinstance(data, dict):
                self.receive(data)
