# Lets your phone use this computer's solver. Run it, then on the web page type the code it
# prints (from anywhere), or open the printed address (same Wi-Fi). The phone sends each
# position by itself and shows this computer's answer.
#
#     python phone.py
#     python phone.py --limit 40 --cores 8
#
# Up to --limit open squares the position is solved exactly; before that it is only estimated.
# Ctrl+C stops it.
import argparse
import hmac
import json
import math
import os
import secrets
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "core"))   # game and solver
import online
import solver as sg
from game import Game
from build_solver import DATA, TEXT, ROOT

PAGE: str = os.path.join(ROOT, "docs", "index.html")
KEY_FILE: str = os.path.join(DATA, "phone_key.txt")
CODE_FILE: str = os.path.join(DATA, "pc_code.txt")     # pairs the web page with this computer
SITE: str = "https://shadowzlmao2.github.io/UTTT/"
ANSWERS: str = os.path.join(TEXT, "phone.txt")
AHEAD_WIN: int = 1_000_000


class Cancelled(Exception):
    pass


cancel = threading.Event()      # the phone has moved on, or we are stopping
wake = threading.Event()        # there is something new to do
lock = threading.Lock()         # guards the two below
wanted: "tuple[int, ...] | None" = None
answer: dict = {}               # what is known about `wanted` so far
started: float = 0.0


def game_of(moves: "tuple[int, ...]") -> Game:
    # ValueError unless these are legal moves from the start.
    game = Game()
    for move in moves:
        if not (type(move) is int and 0 <= move < 81 and game.play(*divmod(move, 9))):
            raise ValueError("illegal move")
    return game


def ask(moves: "tuple[int, ...]") -> dict:
    # Called for every message from the phone: switch to its position and report.
    global wanted, answer, started
    game_of(moves)
    with lock:
        if moves != wanted:
            wanted, started = moves, time.perf_counter()
            answer = {"mode": "waiting", "done": False}
            cancel.set()
            wake.set()
        reply = dict(answer)
        if not reply["done"]:
            reply["seconds"] = round(time.perf_counter() - started, 1)
    return reply


class Remote(online.Link):
    # Answers the web page through the relay, wherever the phone is. Only someone with
    # the code can ask, and nobody else can read the questions or answers.

    def __init__(self, code: str) -> None:
        super().__init__(code, "pc", "phone")
        self.start()

    def accept(self, data: dict) -> None:
        if data.get("t") != "ask":
            return
        try:
            reply: dict = ask(tuple(data["moves"]))
        except (ValueError, KeyError, TypeError):
            return
        self.send({**reply, "t": "answer", "id": data.get("id")}, data["s"])


def report(moves: "tuple[int, ...]", **found) -> bool:
    global answer
    with lock:
        if moves != wanted:
            return False
        answer = found
    return True


def describe(moves: "tuple[int, ...]", game: Game, result: int, move: int, seconds: float) -> None:
    mover: str = "XO"[game.player]
    verdict: str = (f"{mover} wins" if result > 0 else "draw" if result == 0 else f"{'OX'[game.player]} wins")
    line: str = (f"{sg.playable_empties(game)} open, {mover} to play: {verdict}, "
                 f"play {move // 9 + 1}-{move % 9 + 1} ({seconds:.1f} s)")
    print(line, flush=True)
    text: str = "".join(f"{m // 9 + 1}{m % 9 + 1}" for m in moves)     # board then square, each move
    with open(ANSWERS, "a", encoding="utf-8") as file:
        file.write(f"{line}  moves {text}\n")


def solve(moves: "tuple[int, ...]", cores: int) -> None:
    game: Game = game_of(moves)
    start: float = time.perf_counter()
    report(moves, mode="solving", done=False)
    if len(sg.table) > 100_000:
        sg.table.clear()
    result, (board, cell) = sg.solve_parallel(game, cores)
    seconds: float = time.perf_counter() - start
    move: int = board * 9 + cell
    if report(moves, mode="exact", done=True, result=result, move=move, seconds=round(seconds, 1)):
        describe(moves, game, result, move, seconds)


def estimate(moves: "tuple[int, ...]") -> None:
    # Too early to solve: look further ahead than a phone would.
    game: Game = game_of(moves)
    legal: list[int] = [m for m in range(81) if game.is_legal(*divmod(m, 9))]
    look = sg.fast_lookwindow
    assert look is not None     # the caller checks
    for depth in range(10, 22, 2):
        start: float = time.perf_counter()
        best: "tuple[float, int]" = (-2.0, legal[0])
        for move in legal:
            sg.check_in()
            game.play(*divmod(move, 9))
            if game.over:
                value = 1.0 if game.winner is not None else 0.0
            else:
                score: int = -look(game, depth - 1, -AHEAD_WIN, AHEAD_WIN)
                value = (math.copysign(1.0, score) if abs(score) > AHEAD_WIN - 1000
                         else max(-0.99, min(0.99, math.tanh(score / 200))))
            game.undo()
            if value > best[0]:
                best = (value, move)
        last: bool = time.perf_counter() - start > 5 or depth == 20 or best[0] == 1.0
        report(moves, mode="estimate", done=last, value=round(best[0], 3), move=best[1], depth=depth)
        if last:
            return


def work(limit: int, cores: int, stop: threading.Event) -> None:
    # The one thread that solves, always for the newest position.
    while not stop.is_set():
        wake.wait()
        with lock:
            moves = wanted
            wake.clear()
            cancel.clear()
        if moves is None or stop.is_set():
            continue
        try:
            game: Game = game_of(moves)
            if game.over:
                report(moves, mode="over", done=True)
            elif sg.playable_empties(game) <= limit:
                solve(moves, cores)
            elif sg.fast_lookwindow:
                estimate(moves)
            else:
                report(moves, mode="over", done=True)
        except Cancelled:
            pass
        except Exception as problem:    # keep serving
            print("Could not solve that position:", repr(problem), flush=True)
            report(moves, mode="failed", done=True)


def make_handler(key: str) -> type:
    class Handler(BaseHTTPRequestHandler):
        def send(self, code: int, body: bytes, kind: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Access-Control-Allow-Origin", "*")   # the app; the key still guards
            self.end_headers()
            self.wfile.write(body)

        def do_OPTIONS(self) -> None:       # some browsers ask before sending from the app
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "POST")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.end_headers()

        def do_GET(self) -> None:
            if self.path.split("?")[0] != "/":      # the page is the only file served
                return self.send(404, b"not found", "text/plain")
            with open(PAGE, "rb") as file:
                self.send(200, file.read(), "text/html; charset=utf-8")

        def do_POST(self) -> None:
            try:
                length: int = int(self.headers.get("Content-Length", 0))
                if self.path != "/pc" or not 0 < length <= 4096:
                    return self.send(404, b"not found", "text/plain")
                data = json.loads(self.rfile.read(length))
                if not hmac.compare_digest(str(data["key"]).encode(), key.encode()):
                    return self.send(403, b"wrong key", "text/plain")
                reply: dict = ask(tuple(data["moves"]))
            except (ValueError, KeyError, TypeError):
                return self.send(400, b"bad request", "text/plain")
            self.send(200, json.dumps(reply).encode(), "application/json")

        def log_message(self, format: str, *args) -> None:
            pass

    return Handler


def load_key() -> str:
    # Kept, so the phone's bookmark stays good. Others on the network lack it.
    if os.path.exists(KEY_FILE):
        with open(KEY_FILE, encoding="utf-8") as file:
            if key := file.read().strip():
                return key
    key = secrets.token_urlsafe(8)
    with open(KEY_FILE, "w", encoding="utf-8") as file:
        file.write(key)
    return key


def load_code() -> str:
    # Kept, so the phone only has to be told once.
    if os.path.exists(CODE_FILE):
        with open(CODE_FILE, encoding="utf-8") as file:
            if len(code := online.clean_code(file.read())) == online.CODE_LENGTH:
                return code
    code = online.random_code(online.CODE_LENGTH)
    with open(CODE_FILE, "w", encoding="utf-8") as file:
        file.write(code)
    return code


def address() -> str:
    # This computer's address on the local network. Nothing is sent.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("10.255.255.255", 1))
            return probe.getsockname()[0]
        except OSError:
            return "127.0.0.1"


def main() -> None:
    parser = argparse.ArgumentParser(description="Let your phone use this computer's solver.")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--limit", type=int, default=46, help="solve exactly up to this many open squares")
    parser.add_argument("--cores", type=int, default=sg.DEFAULT_CORES)
    args = parser.parse_args()
    if not sg.shared:
        sys.exit("The C solver is not built. Run: python build_solver.py")
    if not os.path.exists(PAGE):
        sys.exit("docs/index.html is missing. Run: git pull")

    original = sg.check_in

    def check_in() -> None:         # the solver calls this now and then
        if cancel.is_set():
            raise Cancelled
        original()

    sg.check_in = check_in
    key: str = load_key()
    stop = threading.Event()
    server = ThreadingHTTPServer(("0.0.0.0", args.port), make_handler(key))
    solver_thread = threading.Thread(target=work, args=(args.limit, max(1, args.cores), stop))
    solver_thread.start()
    code: str = load_code()
    remote: Remote = Remote(code)
    print(f"From anywhere: open this on your phone once (or type the code into the page):\n\n"
          f"    {SITE}#pc={code}\n\n    PC code: {online.show_code(code)}\n\n"
          f"Or, on the same Wi-Fi without the website:\n\n"
          f"    http://{address()}:{server.server_port}/?k={key}\n\n"
          "Keep the code to yourself. Ctrl+C stops.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        remote.close()
        stop.set()
        cancel.set()
        wake.set()
        solver_thread.join()
        server.server_close()


if __name__ == "__main__":
    main()
