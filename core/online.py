# Encrypted messages over a free public MQTT relay. Standard library only.
# Used for online play, and by run/phone.py to answer the web page from anywhere.
# The web page (web/page.html) speaks the same protocol, so the two can play each other.
#
# Messages are encrypted and signed from end to end. The 12-character game code is the
# password: both sides stretch it into the keys and the topic names, and it is never sent.
# The relay, and anyone watching it, sees only scrambled bytes and cannot add any of its own.
#   sealed = nonce (16) + ciphertext + tag (32)
#   ciphertext = text XOR HMAC-SHA256(secret, nonce + block number), one block after another
#   tag = HMAC-SHA256(signing key, topic + 0 + nonce + ciphertext)
# Each run of the program has a random session id "s" and numbers its messages "c". A
# message also names the session it is for, "r", so old ones cannot be played back.
#
# The host listens on .../host, the guest on .../guest. The host owns the game: it sends
# the whole move list ("state") whenever the guest is behind. Guest messages carry the
# guest's token; host messages carry it as "to". Moves are numbers 0-80: board * 9 + cell.

import hashlib
import hmac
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

ROOM: str = "uttt-shadowz2/"
LETTERS: str = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
CODE_LENGTH: int = 12    # about 59 bits: too many to guess
STRETCH: int = 100_000  # rounds of PBKDF2, to slow guessing further
BEAT: float = 3.0       # seconds between "still here" messages
SILENCE: float = 12.0   # this long without one: the other player is gone
PING: float = 20.0      # keeps the connection to the relay open
LARGEST: int = 65536    # bytes in one message


def random_code(length: int) -> str:
    return "".join(secrets.choice(LETTERS) for _ in range(length))


def clean_code(text: str) -> str:
    return "".join(c for c in text.upper() if c.isascii() and c.isalnum())


def show_code(code: str) -> str:    # in fours, easier to read out
    return "-".join(code[i:i + 4] for i in range(0, len(code), 4))


# ---- Encryption ----

def mac(key: bytes, data: bytes) -> bytes:
    return hmac.new(key, data, hashlib.sha256).digest()


class Keys:
    # What a game code turns into.

    def __init__(self, code: str) -> None:
        master: bytes = hashlib.pbkdf2_hmac("sha256", code.encode(), b"uttt-online-v2", STRETCH)
        self.room: str = ROOM + mac(master, b"topic")[:16].hex()
        self.secret: bytes = mac(master, b"encrypt")
        self.signing: bytes = mac(master, b"sign")

    def mix(self, nonce: bytes, data: bytes) -> bytes:  # encrypts, and decrypts
        stream: bytes = b"".join(mac(self.secret, nonce + i.to_bytes(4, "big"))
                                 for i in range((len(data) + 31) // 32))
        return bytes(a ^ b for a, b in zip(data, stream))

    def seal(self, topic: str, data: bytes) -> bytes:
        nonce: bytes = secrets.token_bytes(16)
        hidden: bytes = nonce + self.mix(nonce, data)
        return hidden + mac(self.signing, topic.encode() + b"\0" + hidden)

    def unseal(self, topic: str, sealed: bytes) -> bytes | None:
        # None unless made with this code, for this topic, and unchanged.
        hidden, tag = sealed[:-32], sealed[-32:]
        if len(hidden) < 16 or not hmac.compare_digest(tag, mac(self.signing, topic.encode() + b"\0" + hidden)):
            return None
        return self.mix(hidden[:16], hidden[16:])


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


class Link:
    # One end of an encrypted conversation through the relay. A thread does the talking.
    # Subclasses say what to do with a message (accept) and what to repeat (beat).

    def __init__(self, code: str, listen: str, other: str) -> None:
        self.code: str = code
        self.listen: str = listen               # our end of the topic
        self.other: str = other
        self.keys: Keys                         # made by the thread: it takes a moment
        self.session: str = secrets.token_hex(8)
        self.peer: str = ""                     # the other side's session
        self.count: int = 0                     # messages sent
        self.seen: dict[str, int] = {}          # newest message from each session
        self.asked: dict[str, float] = {}       # when each was last told our session
        self.connected: bool = False            # the other side is there
        self.ready: bool = False                # the relay is there
        self.trouble: str = ""
        self.ended: bool = False                # nothing more will happen
        self.version: int = 0                   # goes up when anything shown changes
        self.outbox: deque[bytes] = deque()
        self.lock: threading.RLock = threading.RLock()
        self.stopping: threading.Event = threading.Event()
        self.thread: threading.Thread = threading.Thread(target=self.run, daemon=True)

    def start(self) -> None:
        self.thread.start()

    def close(self) -> None:
        self.stopping.set()
        self.thread.join(2.0)

    def send(self, message: dict, session: str = "") -> None:
        if not self.ready:
            return
        self.count += 1
        message = {**message, "s": self.session, "c": self.count, "r": session or self.peer}
        topic: str = f"{self.keys.room}/{self.other}"
        sealed: bytes = self.keys.seal(topic, json.dumps(message, separators=(",", ":")).encode())
        self.outbox.append(packet(0x30, text_field(topic) + sealed))

    def receive(self, data: dict) -> None:
        with self.lock:
            session, count = data.get("s"), data.get("c")
            if self.ended or not isinstance(session, str) or type(count) is not int \
                    or not self.meant_for_us(data):
                return
            if data.get("r") != self.session:
                # Not said to this run: a newcomer, one of us restarted, or a recording.
                # Act on nothing; say who we are, so a real sender can say it again.
                now: float = time.monotonic()
                if data.get("t") != "who" and now - self.asked.get(session, 0.0) >= 0.5:
                    self.asked[session] = now
                    self.say_who(data, session)
                return
            if count <= self.seen.get(session, 0):      # played back
                return
            self.seen[session] = count
            self.accept(data)

    def meant_for_us(self, data: dict) -> bool:
        return True

    def say_who(self, data: dict, session: str) -> None:
        self.send({"t": "who"}, session=session)

    def accept(self, data: dict) -> None:
        raise NotImplementedError

    def beat(self) -> None:
        pass

    # ---- The thread ----

    def run(self) -> None:
        self.keys = Keys(self.code)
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
            link.sendall(packet(0x82, b"\x00\x01" + text_field(f"{self.keys.room}/{self.listen}") + b"\x00"))
        elif kind == 9:     # subscribed
            if body[2:3] == b"\x80":
                raise OSError("the relay refused the topic")
            with self.lock:
                self.ready, self.trouble = True, ""
                self.version += 1
        elif kind == 3:     # a message
            end: int = 2 + int.from_bytes(body[:2], "big")
            text: bytes | None = self.keys.unseal(body[2:end].decode(errors="replace"),
                                                  body[end + (2 if first & 6 else 0):])
            if text is None:        # not from someone with the code
                return
            try:
                data = json.loads(text)
            except (ValueError, RecursionError):
                return
            if isinstance(data, dict):
                self.receive(data)


# ---- The game ----

class Online(Link):
    # One seat in one game. Read moves through snapshot().

    def __init__(self, role: str, code: str) -> None:
        super().__init__(code, role, "guest" if role == "host" else "host")
        self.role: str = role                   # "host" or "guest"
        self.token: str = random_code(16) if role == "guest" else ""
        self.guest: str = ""                    # host: who has the other seat
        self.moves: list[int] = []
        self.number: int = 1                    # game number; goes up with rematches
        self.host_x: bool = True
        self.mine: bool = False                 # rematch asked for
        self.theirs: bool = False
        self.draw_mine: bool = False            # draw offered in this position
        self.draw_theirs: bool = False
        self.drawn: bool = False                # both agreed to a draw
        self.heard: float = 0.0
        self.start()

    @classmethod
    def host(cls) -> "Online":
        return cls("host", random_code(CODE_LENGTH))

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
                done: bool = self.drawn or (game is not None and game.over)
                more: str = (" Waiting for them to accept the rematch." if done and self.mine
                             else " They want a rematch." if done and self.theirs
                             else " Draw agreed." if self.drawn
                             else " Draw offered: waiting for them." if self.draw_mine
                             else " They offer a draw." if self.draw_theirs else " Connected.")
                return f"You are {'XO'[self.side]}.{more}"
            if self.trouble:
                return self.trouble
            if self.role == "host":
                return f"Code {show_code(self.code)}. Waiting for the other player."
            return f"Joining {show_code(self.code)}. The other player must have it open."

    def play(self, move: int) -> bool:
        with self.lock:
            game: Game | None = replay(self.moves)
            if not self.connected or self.drawn or game is None or game.player != self.side \
                    or not game.is_legal(*divmod(move, 9)):
                return False
            self.moves.append(move)
            self.draw_mine = self.draw_theirs = False      # a move turns an offer down
            self.send({"t": "move", "game": self.number, "n": len(self.moves) - 1, "move": move})
            self.version += 1
            return True

    def rematch(self) -> None:
        with self.lock:
            game: Game | None = replay(self.moves)
            if not self.connected or game is None or not (game.over or self.drawn):
                return
            self.mine = True
            self.send({"t": "rematch", "game": self.number})
            self.start_again()
            self.version += 1

    def offer_draw(self) -> None:
        # Offer a draw, or accept the one offered.
        with self.lock:
            game: Game | None = replay(self.moves)
            if not self.connected or self.drawn or game is None or game.over:
                return
            self.draw_mine = True
            if self.role == "host" and self.draw_theirs:
                self.agree()
            else:
                self.send({"t": "draw", "game": self.number, "n": len(self.moves)})
            self.version += 1

    def decline_draw(self) -> None:
        with self.lock:
            if not self.connected or not self.draw_theirs:
                return
            self.draw_theirs = False
            self.send({"t": "nodraw", "game": self.number, "n": len(self.moves)})
            self.version += 1

    def close(self) -> None:
        # Say goodbye and stop.
        with self.lock:
            if self.ready and not self.ended and (self.role == "guest" or self.guest):
                self.send({"t": "bye"})
        super().close()

    # ---- Game protocol ----

    def send(self, message: dict, session: str = "", to: str = "") -> None:
        if self.role == "host":
            message = {**message, "to": to or self.guest}
        else:
            message = {**message, "token": self.token}
        super().send(message, session)

    def send_state(self) -> None:
        self.send({"t": "state", "moves": self.moves, "hostX": self.host_x, "game": self.number,
                   "draw": self.drawn})

    def agree(self) -> None:
        # The host has both offers: the game is drawn.
        self.drawn, self.draw_mine, self.draw_theirs = True, False, False
        self.version += 1
        self.send_state()

    def here(self, data: dict) -> bool:
        # Is this message about the position on our board?
        return data.get("game") == self.number and data.get("n") == len(self.moves)

    def offered(self, offer: bool) -> None:
        if offer != self.draw_theirs and not self.drawn:
            self.draw_theirs = offer
            self.version += 1

    def start_again(self) -> None:
        # Once both ask, the host starts a new game with the sides swapped.
        game: Game | None = replay(self.moves)
        if self.role == "host" and self.mine and self.theirs and game is not None \
                and (game.over or self.drawn):
            self.mine = self.theirs = False
            self.drawn = self.draw_mine = self.draw_theirs = False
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

    def meant_for_us(self, data: dict) -> bool:
        if not isinstance(data.get("token", ""), str):
            return False
        return self.role == "host" or data.get("to") == self.token

    def say_who(self, data: dict, session: str) -> None:
        self.send({"t": "who"}, session, data.get("token", ""))

    def accept(self, data: dict) -> None:
        (self.host_receive if self.role == "host" else self.guest_receive)(data)

    def host_receive(self, data: dict) -> None:
        token, kind = data.get("token"), data.get("t")
        if not token:
            return
        if kind == "hello":
            # The first to join owns the other seat.
            if self.guest and self.guest != token:
                self.send({"t": "full"}, data["s"], token)
                return
            self.guest, self.peer = token, data["s"]
            self.heard_them()
            self.send_state()
            return
        if token != self.guest:
            return
        self.peer = data["s"]
        if kind == "bye":
            self.guest, self.peer, self.theirs, self.draw_theirs = "", "", False, False
            self.gone("The other player left. Waiting for someone to join.")
            return
        new: bool = self.heard_them()
        if kind in ("ping", "who"):
            # their pings repeat an offer, in case the message saying so was lost
            if kind == "ping" and self.here(data):
                self.offered(bool(data.get("draw")))
                if self.draw_mine and self.draw_theirs:
                    self.agree()
            if new or data.get("game") != self.number or data.get("n") != len(self.moves) \
                    or bool(data.get("drawn", self.drawn)) != self.drawn:
                self.send_state()
        elif kind == "draw" and self.here(data) and not self.drawn:
            game: Game | None = replay(self.moves)
            if game is not None and not game.over:
                self.offered(True)
                if self.draw_mine:
                    self.agree()
        elif kind == "nodraw" and self.here(data):
            self.draw_mine = False
            self.version += 1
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
        self.peer = data["s"]
        kind = data.get("t")
        if kind in ("full", "bye"):
            self.ended = True
            self.gone("That game already has two players." if kind == "full" else "The host left the game.")
            return
        if kind == "who":       # now we can be heard
            if not self.connected:
                self.send({"t": "hello"})
            return
        self.heard_them()
        if kind == "state":
            moves, number = data.get("moves"), data.get("game")
            if not isinstance(moves, list) or len(moves) > 81 or type(number) is not int:
                return
            theirs: Game | None = replay(moves)
            if theirs is None:
                return
            same: bool = number == self.number
            if not same:
                self.mine = self.theirs = False
            if number != self.number or moves != self.moves or data.get("draw"):
                self.draw_mine = self.draw_theirs = False
            self.number, self.host_x = number, bool(data.get("hostX"))
            self.drawn = bool(data.get("draw"))
            # A move of ours may have been lost on the way: send it again.
            if same and not self.drawn and len(self.moves) == len(moves) + 1 and self.moves[:len(moves)] == moves \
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
        elif kind == "ping" and self.here(data):
            self.offered(bool(data.get("draw")))
        elif kind == "draw" and self.here(data):
            self.offered(True)
        elif kind == "nodraw" and self.here(data):
            self.draw_mine = False
            self.version += 1

    def take_move(self, data: dict) -> bool:
        # The other player's move, if it fits.
        game: Game | None = replay(self.moves)
        move = data.get("move")
        if game is None or self.drawn or data.get("game") != self.number or data.get("n") != len(self.moves) \
                or game.player == self.side or type(move) is not int or not 0 <= move <= 80 \
                or not game.is_legal(*divmod(move, 9)):
            return False
        self.moves.append(move)
        self.draw_mine = self.draw_theirs = False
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
                    self.send({"t": "ping", "game": self.number, "n": len(self.moves),
                               "draw": self.draw_mine})
            elif self.connected:
                self.send({"t": "ping", "game": self.number, "n": len(self.moves),
                           "draw": self.draw_mine, "drawn": self.drawn})
            else:
                self.send({"t": "hello"})
