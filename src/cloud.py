# Keeps the GUI's solved results in a GitHub repository. Every upload adds a new
# file to its "evaluations" folder, and nothing there is ever changed or deleted.
#
# Set github_evaluations in config.py to "yourname/repository", and put a token
# that can read and write that repository's contents in the GITHUB_TOKEN
# environment variable. Never write the token into a file in the repository.
import base64
import gzip
import json
import os
import time
import urllib.error
import urllib.request

FOLDER: str = "evaluations"
UNKNOWN: int = 3        # a move's result when it could not be solved
Entries = dict[int, bytearray]      # position -> pairs of bytes (move, result)


def pack(entries: Entries) -> bytes:
    # For each position: 23 bytes of key, how many moves, then the pairs.
    # A plain format, so reading a downloaded file can never run code.
    data = bytearray()
    for key, pairs in entries.items():
        data += key.to_bytes(23, "big") + bytes((len(pairs) // 2,)) + pairs
    return gzip.compress(bytes(data))


def merge(into: Entries, packed: bytes) -> None:
    # Add a packed file's results. A solved result is never replaced by unknown.
    data: bytes = gzip.decompress(packed)
    at: int = 0
    while at < len(data):
        key: int = int.from_bytes(data[at:at + 23], "big")
        end: int = at + 24 + 2 * data[at + 23]
        if end > len(data):
            raise ValueError("the file is cut short")
        pairs: bytearray = into.setdefault(key, bytearray())
        for move, value in zip(data[at + 24:end:2], data[at + 25:end:2]):
            i: int = pairs[0::2].find(move)
            if i < 0:
                pairs += bytes((move, value))
            elif value != UNKNOWN:
                pairs[2 * i + 1] = value
        at = end


def new_results(entries: Entries, already: Entries) -> Entries:
    # The solved results in `entries` that `already` doesn't have.
    found: Entries = {}
    for key, pairs in entries.items():
        old: bytearray = already.get(key, bytearray())
        have: set = set(zip(old[0::2], old[1::2]))
        extra = bytearray()
        for move, value in zip(pairs[0::2], pairs[1::2]):
            if value != UNKNOWN and (move, value) not in have:
                extra += bytes((move, value))
        if extra:
            found[key] = extra
    return found


def request(repository: str, path: str, body: dict | None = None, raw: bool = False) -> bytes:
    token: str = os.environ.get("GITHUB_TOKEN", "")
    if not token:
        raise OSError("the GITHUB_TOKEN environment variable is not set")
    message = urllib.request.Request(
        f"https://api.github.com/repos/{repository}{path}",
        data=None if body is None else json.dumps(body).encode(),
        method="GET" if body is None else "PUT",
        headers={"Authorization": f"Bearer {token}",
                 "Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json"})
    with urllib.request.urlopen(message, timeout=30) as reply:
        return reply.read()


def download(repository: str) -> Entries:
    # Everything saved in the repository. It is kept in memory, not on disk.
    try:
        listing: list = json.loads(request(repository, f"/contents/{FOLDER}"))
    except urllib.error.HTTPError as error:
        if error.code != 404:
            raise
        request(repository, "")     # fails too if the repository itself can't be seen
        return {}                   # nothing has been uploaded yet
    entries: Entries = {}
    for item in listing:
        if item["name"].endswith(".bin.gz"):
            merge(entries, request(repository, f"/contents/{FOLDER}/{item['name']}", raw=True))
    return entries


def upload(repository: str, entries: Entries) -> None:
    # Add the entries as a new file. GitHub refuses to overwrite an existing one
    # this way, so what is already there stays as it is.
    name: str = f"{time.strftime('%Y%m%d-%H%M%S')}-{os.urandom(3).hex()}.bin.gz"
    request(repository, f"/contents/{FOLDER}/{name}",
            {"message": "Add evaluations", "content": base64.b64encode(pack(entries)).decode()})
