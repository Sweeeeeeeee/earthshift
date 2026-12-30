"""Guest chess rooms, clock enforcement and engine HTTP endpoints."""

import argparse
import gzip
import hmac
import json
import logging
import mimetypes
import os
import re
import secrets
import sqlite3
import string
import threading
import time
from collections import Counter, deque
from functools import lru_cache
from hashlib import sha256
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import chess

import earth_engine
import game
from earthshift import Position, children

SITE = Path(__file__).with_name('site')
DOMAIN = os.environ.get('EARTHSHIFT_DOMAIN', '')
EARTHSHIFT_URL = 'https://earthshift.' + DOMAIN
LEGACY_HOST = 'chess.' + DOMAIN if DOMAIN else ''
BASE_PATH = os.environ.get('EARTHSHIFT_BASE_PATH', '').rstrip('/')
if BASE_PATH and not re.fullmatch(r'(?:/[A-Za-z0-9_-]+)+', BASE_PATH):
    raise SystemExit('EARTHSHIFT_BASE_PATH must be a URL path such as /earthshift.')
PORTAL_ACCOUNT = os.environ.get('EARTHSHIFT_PORTAL_ACCOUNT') == '1'
LOGIN_URL = os.environ.get('EARTHSHIFT_LOGIN_URL', '')
if LOGIN_URL and not (
    re.fullmatch(r'/(?!/)[^\s\\]*', LOGIN_URL)
    or re.fullmatch(r'https://[^\s\\/]+(?:/[^\s\\]*)?', LOGIN_URL)
):
    raise SystemExit('EARTHSHIFT_LOGIN_URL must be a site path or an HTTPS URL.')
ROOM_PATH = re.compile(r'/api/rooms/([A-Za-z0-9_-]{16})(?:/(join|move|undo|resign|analysis|computer|privacy))?')
ROOM_NAME = re.compile(r'[a-z0-9]+')
ROOM_NAME_CHARS = string.ascii_lowercase + string.digits
MODES = {'online', 'computer', 'analysis', 'local'}
UNDO_MODES = {'analysis', 'local', 'computer'}
CLOCKS = {'3+2': (180, 2), '5+0': (300, 0), '10+5': (600, 5), '15+10': (900, 10), 'none': (0, 0)}
ROOM_TTL = 7 * 86400
ROOM_IDLE_MS = 5 * 60 * 1000
ROOM_CLEANUP_MS = 10 * 1000
ROOM_CLEANUP_BATCH = 100
ROOM_LIMIT = 4000
DIRECTORY_LIMIT = 50
MAX_PLIES = 1000
GAME_LINE_HEADERS = {f'earthshift:{version}': version for version in (1, 2, 3)}


@lru_cache(maxsize=8)
def asset_content(path, compressed):
    data = path.read_bytes()
    if path.name == 'index.html':
        script = b'<script defer src="/_auth/account.js"></script>' if PORTAL_ACCOUNT else b''
        login = (f'<a class="secondary top-action standalone-login" href="{escape(LOGIN_URL, quote=True)}">Log in</a>'
                 if LOGIN_URL and not PORTAL_ACCOUNT else '')
        data = (data.replace(b'{{BASE_PATH}}', BASE_PATH.encode())
                    .replace(b'{{PORTAL_SCRIPT}}', script)
                    .replace(b'{{LOGIN_LINK}}', login.encode()))
    if compressed:
        data = gzip.compress(data, compresslevel=5, mtime=0)
    return data, '"' + sha256(data).hexdigest() + '"'


def accepts_gzip(header):
    for entry in header.lower().split(','):
        coding, _, parameters = entry.strip().partition(';')
        if coding.strip() == 'gzip':
            quality = parameters.strip().removeprefix('q=')
            try:
                return not quality or 0 < float(quality) <= 1
            except ValueError:
                return False
    return False


class RequestError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def now_ms():
    return time.time_ns() // 1_000_000


def fail(status, message):
    raise RequestError(status, message)


def player_name(value):
    if not isinstance(value, str) or len(value) > 40 or (value and not value.isprintable()):
        fail(400, 'Use up to 40 printable characters for a player name.')
    return value.strip()


def token_hash(token):
    return sha256(token.encode()).hexdigest()


def player(record, token):
    if token:
        fingerprint = token_hash(token)
        for side, expected in record['seats'].items():
            if expected and hmac.compare_digest(fingerprint, expected):
                return side
    return None


def ready(record):
    return record['mode'] != 'online' or all(record['seats'].values())


def waiting_for(record):
    return next((side for side, seat in record['seats'].items() if not seat), None) if not ready(record) else None


def host(record):
    if record['mode'] == 'online':
        return record.get('hostSide', 'white')
    if record['mode'] == 'computer':
        return 'black' if record['computerSide'] == 'white' else 'white'
    return 'both'


def check_room_access(record, token):
    if record.get('private') and ready(record) and not player(record, token):
        fail(404, 'This room was not found or is private.')


def position(record, ply=None):
    board, counts, _ = position_details(record, ply)
    return board, counts


def position_details(record, ply=None):
    rows = record['moves'] if ply is None else record['moves'][:ply]
    board, counts, captures = game.replay_details(record['variant'], tuple(move['key'] for move in rows),
                                                  record.get('rulesVersion', 1))
    return (board.copy() if isinstance(board, chess.Board) else board), counts, captures


def current_clocks(record, timestamp):
    clock = dict(record['clock'])
    if record['started'] is not None:
        turn = 'white' if len(record['moves']) % 2 == 0 else 'black'
        clock[turn] = max(0, clock[turn] - max(0, timestamp - record['started']))
    return clock


def keep_time(record, timestamp):
    if record['started'] is None:
        return False
    clock = current_clocks(record, timestamp)
    turn = 'white' if len(record['moves']) % 2 == 0 else 'black'
    if clock[turn]:
        return False
    winner = 'black' if turn == 'white' else 'white'
    board, _ = position(record)
    if type(board) is chess.Board and board.has_insufficient_material(winner == 'white'):
        winner = None
    record.update(clock=clock, started=None, result={'winner': winner, 'reason': 'Time expired'})
    return True


def allowed_illegal_moves(record):
    if 'allowedIllegalMoves' in record:
        return record['allowedIllegalMoves']
    # Previous rooms lost on reaching a positive limit. Zero was unlimited.
    previous = record.get('illegalMoveLimit', -1)
    return previous - 1 if previous > 0 else -1


def import_game_line(value):
    if not isinstance(value, str) or len(value) > 12_000:
        fail(400, 'Enter one Earthshift game line of up to 1,000 moves.')
    line = value.strip()
    if '\n' in line or '\r' in line:
        fail(400, 'Enter one Earthshift game line.')
    header, *keys = line.split() or ['']
    rules = GAME_LINE_HEADERS.get(header)
    if rules is None:
        fail(400, 'An Earthshift game line starts with earthshift:3, earthshift:2 or earthshift:1.')
    if len(keys) > MAX_PLIES:
        fail(400, 'A game line can contain up to 1,000 moves.')
    board = Position.from_fen(rules=rules)
    repetitions = Counter({board.repetition_key(): 1})
    moves = []
    result = None
    for ply, key in enumerate(keys, 1):
        if result:
            fail(400, f'The game already ended before half-move {ply}.')
        option = next(((move, child) for move, child in children(board) if move.key == key), None)
        if option is None:
            fail(400, f'The game line has an illegal move at half-move {ply}.')
        move, board = option
        moves.append(dict(game.describe(move), label=move.label))
        repetitions[board.repetition_key()] += 1
        result = game.outcome(board, repetitions)
    if not result and len(moves) == MAX_PLIES:
        result = {'winner': None, 'reason': 'Room reached its move limit'}
    return rules, moves, result


def translated_view(record, token, timestamp, ply=None):
    latest = len(record['moves'])
    board, _, captures = position_details(record, ply)
    turn = game.side(board.turn)
    viewer = player(record, token)
    pieces, pockets, check = game.board_view(board)
    live = ply is None or ply == latest
    ongoing = live and not record['result'] and ready(record)
    can_move = bool(ongoing and (viewer == 'both' or viewer == turn))
    current_turn = 'white' if latest % 2 == 0 else 'black'
    return {
        'id': record['id'], 'name': record['name'], 'mode': record['mode'], 'variant': record['variant'],
        'playerNames': record.get('playerNames', {}),
        'clock': current_clocks(record, timestamp), 'clockType': record['clockType'],
        'clockSettings': record.get('clockSettings'),
        'running': record['started'] is not None, 'serverTime': timestamp,
        'viewer': viewer, 'ready': ready(record), 'result': record['result'],
        'revision': record['revision'], 'ply': latest if ply is None else ply,
        'positionRevision': record.get('positionRevision', record['revision']),
        'turn': turn, 'pieces': pieces, 'pockets': pockets, 'check': check, 'captures': captures,
        'moves': record['moves'],
        'legal': [game.describe(move) for move in game.move_list(board)] if can_move else [],
        'canUndo': bool(viewer and latest and record['mode'] in UNDO_MODES and not (
            record['mode'] == 'analysis' and (not live or (record['result'] or {}).get('reason') == 'Illegal move limit')
        )),
        'canMove': can_move, 'canAnalyze': bool(viewer and (record['mode'] != 'online' or record['result'])),
        'canJoin': record['mode'] == 'online' and not ready(record) and not viewer,
        'waitingFor': waiting_for(record), 'canSetPrivacy': viewer == host(record),
        'boardSide': viewer if viewer in ('white', 'black') else record.get('boardSide', 'white'),
        'computerTurn': bool(not record['result'] and record['mode'] == 'computer'
                             and viewer and viewer != current_turn),
        'computerSide': record.get('computerSide'), 'rulesVersion': record.get('rulesVersion', 1),
        'computerLevel': (record.get('computerLevel', game.DEFAULT_COMPUTER_LEVEL)
                          if record['mode'] == 'computer' else None),
        'listed': record.get('listed', False),
        'private': record.get('private', False),
        'showLegalMoves': record.get('showLegalMoves', True), 'illegalMoveLimit': allowed_illegal_moves(record),
        'illegalMoves': record.get('illegalMoves', {'white': 0, 'black': 0}),
    }


class Store:
    def __init__(self, path):
        self.lock = threading.RLock()
        self.creations = deque()
        self.pruned = 0
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA temp_store=MEMORY')
        self.db.execute('CREATE TABLE IF NOT EXISTS rooms (id TEXT PRIMARY KEY, updated INTEGER, body TEXT)')
        self.db.execute('CREATE INDEX IF NOT EXISTS rooms_updated ON rooms(updated)')
        columns = {row[1] for row in self.db.execute('PRAGMA table_info(rooms)')}
        with self.db:
            if 'listed_until' not in columns:
                self.db.execute('ALTER TABLE rooms ADD COLUMN listed_until INTEGER NOT NULL DEFAULT 0')
            if 'last_seen' not in columns:
                self.db.execute('ALTER TABLE rooms ADD COLUMN last_seen INTEGER NOT NULL DEFAULT 0')
            self.db.execute('CREATE TABLE IF NOT EXISTS room_expiry (singleton INTEGER PRIMARY KEY, grace_until INTEGER NOT NULL)')
            self.db.execute('INSERT OR IGNORE INTO room_expiry VALUES (1, ?)', (now_ms() + ROOM_IDLE_MS,))
            self.legacy_grace_until = self.db.execute('SELECT grace_until FROM room_expiry WHERE singleton=1').fetchone()[0]
            self.db.execute('CREATE INDEX IF NOT EXISTS rooms_last_seen ON rooms(last_seen)')
            self.db.execute('CREATE INDEX IF NOT EXISTS rooms_listed_until ON rooms(listed_until) WHERE listed_until > 0')
            self.db.execute("CREATE INDEX IF NOT EXISTS room_short_names ON rooms(json_extract(body, '$.name')) "
                            "WHERE length(json_extract(body, '$.name')) = 4")
            self.migrate_names()

    def automatic_name(self):
        while True:
            name = ''.join(secrets.choice(ROOM_NAME_CHARS) for _ in range(4))
            exists = self.db.execute(
                "SELECT 1 FROM rooms WHERE length(json_extract(body, '$.name')) = 4 "
                "AND json_extract(body, '$.name') = ? LIMIT 1", (name,)).fetchone()
            if not exists:
                return name

    def migrate_names(self):
        rows = self.db.execute("SELECT id, body FROM rooms WHERE coalesce(json_extract(body, '$.name'), '') = '' "
                               "OR json_extract(body, '$.name') GLOB '*[^a-z0-9]*' ORDER BY id")
        for room_id, body in rows:
            record = json.loads(body)
            if record.get('name'):
                record.setdefault('legacyName', record['name'])
            record['name'] = self.automatic_name()
            record['revision'] += 1
            self.db.execute('UPDATE rooms SET body=? WHERE id=?', (json.dumps(record, separators=(',', ':')), room_id))

    def save(self, record, timestamp):
        record['revision'] += 1
        record['positionRevision'] = record['revision']
        listed_until = 0
        if record.get('listed') and not record['result']:
            listed_until = timestamp + ROOM_TTL * 1000
            if record['started'] is not None:
                turn = 'white' if len(record['moves']) % 2 == 0 else 'black'
                listed_until = min(listed_until, record['started'] + record['clock'][turn])
        with self.db:
            self.db.execute('INSERT INTO rooms (id, updated, body, listed_until, last_seen) VALUES (?,?,?,?,?) '
                            'ON CONFLICT(id) DO UPDATE SET updated=excluded.updated, body=excluded.body, '
                            'listed_until=excluded.listed_until',
                            (record['id'], timestamp, json.dumps(record, separators=(',', ':')), listed_until, timestamp))

    def touch(self, room, timestamp):
        with self.db:
            self.db.execute('UPDATE rooms SET last_seen=? WHERE id=? AND last_seen<?', (timestamp, room, timestamp))

    def prune_idle(self, timestamp):
        with self.lock, self.db:
            self.db.execute('DELETE FROM rooms WHERE id IN (SELECT id FROM rooms WHERE last_seen<? '
                            'AND (last_seen>0 OR ?) LIMIT ?)',
                            (timestamp - ROOM_IDLE_MS, timestamp > self.legacy_grace_until, ROOM_CLEANUP_BATCH))
            self.pruned = timestamp

    def directory(self, timestamp):
        rows = self.db.execute(
            'SELECT id, body FROM rooms WHERE listed_until > 0 AND listed_until > ? '
            'AND (last_seen >= ? OR (last_seen=0 AND ?)) ORDER BY updated DESC LIMIT ?',
            (timestamp, timestamp - ROOM_IDLE_MS, timestamp <= self.legacy_grace_until, DIRECTORY_LIMIT))
        rooms = []
        for room_id, body in rows:
            record = json.loads(body)
            rooms.append({'id': room_id, 'name': record['name'], 'mode': record['mode'],
                          'waitingFor': waiting_for(record), 'joinable': not ready(record),
                          'clockType': record['clockType'],
                          'clockSettings': record.get('clockSettings')})
        rooms.sort(key=lambda room: not room['joinable'])
        return rooms

    def load(self, room, timestamp):
        row = self.db.execute('SELECT body FROM rooms WHERE id=? AND (last_seen>=? OR (last_seen=0 AND ?))',
                              (room, timestamp - ROOM_IDLE_MS, timestamp <= self.legacy_grace_until)).fetchone()
        if not row:
            fail(404, 'This room was not found or has expired.')
        record = json.loads(row[0])
        record.pop('premove', None)  # Discard queued moves saved by older releases.
        if keep_time(record, timestamp):
            self.save(record, timestamp)
        return record

    def create(self, data, timestamp, imported=None):
        mode, variant, clock = (data.get(key) for key in ('mode', 'variant', 'clock'))
        if (not all(isinstance(value, str) for value in (mode, variant, clock))
                or mode not in MODES or variant not in game.VARIANTS
                or (clock not in CLOCKS and clock != 'custom')):
            fail(400, 'Choose a valid mode, variant and clock.')
        if mode == 'analysis':
            clock = 'none'
        if imported is not None and (mode != 'analysis' or variant != 'earthshift'):
            fail(400, 'Open an Earthshift analysis board to import a game.')
        rules, moves, result = imported if imported is not None else (3, [], None)
        level = data.get('computerLevel', game.DEFAULT_COMPUTER_LEVEL) if mode == 'computer' else None
        if mode == 'computer' and (type(level) is not int or not 1 <= level <= len(game.COMPUTER_LEVELS)):
            fail(400, f'Choose a computer level from 1 to {len(game.COMPUTER_LEVELS)}.')
        if level is not None and level > len(game.LEGACY_COMPUTER_LEVELS):
            if variant != 'earthshift':
                fail(400, 'Levels above 10 require Earthshift.')
            if game.native_engine.BLAZE is None or game.native_engine.ENGINE is None:
                fail(503, 'This level requires both native Earthshift engines.')
        if clock == 'custom':
            initial, increment = data.get('initialSeconds'), data.get('incrementSeconds')
            if (type(initial) is not int or not 1 <= initial <= 10_800
                    or type(increment) is not int or not 0 <= increment <= 600):
                fail(400, 'Starting time must be between 1 second and 180 minutes. Increment must be 0 to 600 seconds.')
        else:
            initial, increment = CLOCKS[clock]
        name = data.get('name')
        if 'name' in data and (not isinstance(name, str) or not ROOM_NAME.fullmatch(name)):
            fail(400, 'Use lowercase letters and digits for the room name.')
        listed = data.get('listed', mode != 'analysis')
        private = data.get('private', not listed)
        if type(private) is not bool or type(listed) is not bool:
            fail(400, 'Choose whether the room is private.')
        show_legal = data.get('showLegalMoves', True)
        illegal_limit = data.get('illegalMoveLimit', -1)
        if type(show_legal) is not bool or type(illegal_limit) is not int or not -1 <= illegal_limit <= 99:
            fail(400, 'Use -1 for unlimited illegal moves, or enter an allowance from 0 to 99.')
        color = secrets.choice(('white', 'black')) if mode != 'analysis' else 'white'
        first_name = player_name(data.get('playerName', ''))
        names = ({'white': first_name, 'black': player_name(data.get('blackName', ''))}
                 if mode == 'local' else {color: first_name} if mode != 'analysis' else {})
        if timestamp - self.pruned >= ROOM_CLEANUP_MS:
            self.prune_idle(timestamp)
        while self.creations and timestamp - self.creations[0] >= 60_000:
            self.creations.popleft()
        if len(self.creations) >= 90 or self.db.execute('SELECT count(*) FROM rooms').fetchone()[0] >= ROOM_LIMIT:
            fail(429, 'Room creation is busy. Try again later.')
        self.creations.append(timestamp)
        token = secrets.token_urlsafe(24)
        other = 'black' if color == 'white' else 'white'
        seats = {'white': None, 'black': None}
        if mode in ('local', 'analysis'):
            seats = {'both': token_hash(token)}
        else:
            seats[color] = token_hash(token)
        record = {
            'id': secrets.token_urlsafe(12), 'name': name or self.automatic_name(),
            'variant': variant, 'mode': mode, 'seats': seats, 'hostSide': color, 'boardSide': color,
            'playerNames': names,
            'rulesVersion': rules, 'listed': not private, 'private': private,
            'showLegalMoves': show_legal, 'allowedIllegalMoves': illegal_limit,
            'clockType': clock, 'clock': {'white': 1000 * initial, 'black': 1000 * initial},
            'clockSettings': {'initialSeconds': initial, 'incrementSeconds': increment},
            'increment': 1000 * increment, 'started': timestamp if initial and mode != 'online' else None,
            'moves': moves, 'result': result, 'revision': 0, 'computerSide': other if mode == 'computer' else None,
            'computerLevel': level,
        }
        self.save(record, timestamp)
        return record, token


def illegal_move(record, turn, timestamp):
    attempts = record.setdefault('illegalMoves', {'white': 0, 'black': 0})
    attempts[turn] += 1
    limit = allowed_illegal_moves(record)
    if limit == -1:
        return 'Illegal move.'
    if attempts[turn] <= limit:
        return f'Illegal move. {attempts[turn]} of {limit} attempts used.'
    record.update(clock=current_clocks(record, timestamp), started=None,
                  result={'winner': 'black' if turn == 'white' else 'white', 'reason': 'Illegal move limit'})
    return 'Illegal move. The limit has been exceeded.'


def play(record, board, move, timestamp):
    record['clock'] = current_clocks(record, timestamp)
    record['clock'][game.side(board.turn)] += record['increment']
    record['moves'].append(dict(game.describe(move), label=game.move_label(board, move)))
    next_board, repetitions = position(record)
    record['result'] = game.outcome(next_board, repetitions)
    if not record['result'] and len(record['moves']) >= MAX_PLIES:
        record['result'] = {'winner': None, 'reason': 'Room reached its move limit'}
    record['started'] = timestamp if record['clockType'] != 'none' and not record['result'] else None
    if record['mode'] in ('local', 'computer'):
        attempts = record.get('illegalMoves', {})
        record.setdefault('takebackState', {})[str(len(record['moves']))] = [
            record['clock']['white'], record['clock']['black'], attempts.get('white', 0), attempts.get('black', 0),
        ]


def undo_to(record, ply, timestamp):
    mode = record['mode']
    latest = len(record['moves'])
    if mode not in UNDO_MODES or not latest or (
        mode == 'analysis' and (record['result'] or {}).get('reason') == 'Illegal move limit'
    ):
        fail(409, 'Takebacks are available in same-device, computer and analysis rooms.')
    if type(ply) is not int or not 0 <= ply < latest:
        fail(400, 'Choose an earlier position.')
    if mode == 'analysis' and ply != latest - 1:
        fail(400, 'Undo the last move in this analysis room.')
    del record['moves'][ply:]
    board, repetitions = position(record)
    record['result'] = game.outcome(board, repetitions)
    if mode == 'analysis':
        return
    history = record.get('takebackState', {})
    saved = history.get(str(ply))
    if ply == 0:
        settings = record.get('clockSettings') or {}
        initial = settings.get('initialSeconds', CLOCKS.get(record['clockType'], (0, 0))[0]) * 1000
        saved = [initial, initial, 0, 0]
    if saved is not None:
        record['clock'] = dict(zip(('white', 'black'), saved[:2]))
        record['illegalMoves'] = dict(zip(('white', 'black'), saved[2:]))
    elif record['clockType'] != 'none':
        # Older rooms have no per-position clock snapshots. Remove the undone increments.
        extra_white = (latest + 1) // 2 - (ply + 1) // 2
        extra_black = latest // 2 - ply // 2
        for side, extra in (('white', extra_white), ('black', extra_black)):
            record['clock'][side] = max(1000, record['clock'][side] - extra * record['increment'])
    record['takebackState'] = {key: value for key, value in history.items() if int(key) <= ply}
    record['started'] = timestamp if record['clockType'] != 'none' and not record['result'] else None


class Handler(BaseHTTPRequestHandler):
    server_version = 'Earthshift'
    sys_version = ''
    protocol_version = 'HTTP/1.1'

    def setup(self):
        super().setup()
        self.connection.settimeout(8)

    def send_data(self, status, data, ctype, cache='no-store', headers=()):
        self.send_response(status)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', cache)
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'same-origin')
        self.send_header('Content-Security-Policy',
                         "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; "
                         "object-src 'none'; base-uri 'none'; form-action 'self'")
        for key, value in headers:
            self.send_header(key, value)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(data)

    def static_asset(self, asset):
        varies = asset.suffix != '.png'
        compressed = varies and accepts_gzip(self.headers.get('Accept-Encoding', ''))
        data, etag = asset_content(asset, compressed)
        cache = 'no-cache' if varies else 'public, max-age=3600'
        headers = [('ETag', etag)]
        if varies:
            headers.append(('Vary', 'Accept-Encoding'))
        if etag in (value.strip().removeprefix('W/') for value in self.headers.get('If-None-Match', '').split(',')):
            self.send_response(304)
            self.send_header('Cache-Control', cache)
            for key, value in headers:
                self.send_header(key, value)
            self.end_headers()
            return
        if compressed:
            headers.append(('Content-Encoding', 'gzip'))
        self.send_data(200, data, mimetypes.guess_type(asset)[0] or 'application/octet-stream', cache, headers)

    def send_json(self, status, data):
        payload = json.dumps(data, separators=(',', ':')).encode()
        headers = []
        if len(payload) >= 2048:
            headers.append(('Vary', 'Accept-Encoding'))
            if accepts_gzip(self.headers.get('Accept-Encoding', '')):
                payload = gzip.compress(payload, compresslevel=1, mtime=0)
                headers.append(('Content-Encoding', 'gzip'))
        self.send_data(status, payload, 'application/json', headers=headers)

    def token(self):
        value = self.headers.get('Authorization', '').removeprefix('Bearer ')
        return value if re.fullmatch(r'[A-Za-z0-9_-]{32}', value) else ''

    def body(self, max_size=2048):
        if self.headers.get('Sec-Fetch-Site') == 'cross-site':
            fail(403, 'Send this request from the Earthshift site.')
        if self.headers.get_content_type() != 'application/json':
            fail(415, 'Use a JSON request.')
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= max_size:
                fail(413, 'Invalid request size.')
            data = json.loads(self.rfile.read(length))
        except (ValueError, UnicodeDecodeError):
            fail(400, 'Invalid JSON request.')
        if not isinstance(data, dict):
            fail(400, 'Send a JSON object.')
        return data

    def service(self):
        url = urlsplit(self.path)
        path = url.path
        method = 'GET' if self.command == 'HEAD' else self.command
        if method == 'GET' and path == '/health':
            return self.send_json(200, {'ok': True})
        if BASE_PATH:
            if method == 'GET' and path == BASE_PATH:
                self.send_response(308)
                self.send_header('Location', BASE_PATH + '/')
                self.send_header('Content-Length', '0')
                self.end_headers()
                return
            if not path.startswith(BASE_PATH + '/'):
                fail(404, 'Page not found.')
            path = path[len(BASE_PATH):]
        timestamp = now_ms()
        store = self.server.store
        token = self.token()
        if method == 'GET':
            old_host = LEGACY_HOST and not BASE_PATH and self.headers.get('Host', '').lower() == LEGACY_HOST
            if old_host and path == '/':
                self.send_response(308)
                self.send_header('Location', EARTHSHIFT_URL + '/')
                self.send_header('Content-Length', '0')
                self.end_headers()
                return
            if old_host and re.fullmatch(r'/room/[A-Za-z0-9_-]{16}', path):
                return self.send_data(200, (SITE / 'moved.html').read_bytes(), 'text/html')
            if old_host and path == '/moved.js':
                return self.send_data(200, (SITE / 'moved.js').read_bytes(), 'text/javascript')
            if path == '/health':
                return self.send_json(200, {'ok': True})
            if path == '/api/rooms':
                with store.lock:
                    rooms = store.directory(now_ms())
                return self.send_json(200, {'rooms': rooms})
            if path in ('/', '/earthshift.js', '/earthshift.css', '/pieces.png') or re.fullmatch(r'/room/[A-Za-z0-9_-]{16}', path):
                asset = SITE / ('index.html' if path == '/' or path.startswith('/room/') else path[1:])
                return self.static_asset(asset)
        if method == 'POST' and path == '/api/rooms':
            data = self.body(max_size=65_536)
            if data.get('variant', 'earthshift') != 'earthshift':
                fail(400, 'New rooms use Earthshift.')
            data['variant'] = 'earthshift'
            imported = None
            if 'gameLine' in data:
                if data.get('mode') != 'analysis':
                    fail(400, 'Open an Earthshift analysis board to import a game.')
                imported = import_game_line(data['gameLine'])
            with store.lock:
                record, fresh = store.create(data, now_ms(), imported)
                view = translated_view(record, fresh, now_ms())
            return self.send_json(201, {'room': view, 'token': fresh})

        match = ROOM_PATH.fullmatch(path)
        if not match:
            fail(404, 'Page not found.')
        room, action = match.groups()
        if method == 'GET' and action is None:
            query = parse_qs(url.query)
            ply = parse_ply(query.get('ply', [None])[0])
            since = parse_ply(query.get('since', [None])[0], limit=2_147_483_647)
            with store.lock:
                record = store.load(room, timestamp)
                check_room_access(record, token)
                check_ply(ply, record)
                if self.command == 'GET' and (since is None or query.get('presence') == ['1']):
                    store.touch(room, timestamp)
                view = translated_view(record, token, timestamp, ply) if since != record['revision'] else None
            if view is None:
                self.send_response(204)
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                return
            return self.send_json(200, {'room': view})
        if method == 'POST' and action:
            data = self.body()
            if action in ('analysis', 'computer'):
                return self.engine(room, action, data, token)
            return self.mutation(room, action, data, token)
        fail(405, 'Method not allowed.')

    def mutation(self, room, action, data, token):
        store = self.server.store
        error = None
        with store.lock:
            timestamp = now_ms()
            record = store.load(room, timestamp)
            check_room_access(record, token)
            viewer = player(record, token)
            fresh = None
            if action == 'join':
                if record['mode'] != 'online':
                    fail(409, 'This room does not accept online players.')
                if viewer:
                    return self.send_json(200, {'room': translated_view(record, token, timestamp)})
                if ready(record) or record['result']:
                    fail(409, 'Both seats are taken.')
                name = player_name(data.get('playerName', ''))
                side = waiting_for(record)
                fresh = secrets.token_urlsafe(24)
                record['seats'][side] = token_hash(fresh)
                record.setdefault('playerNames', {})[side] = name
                record['started'] = timestamp if record['clockType'] != 'none' else None
            else:
                if not viewer:
                    fail(403, 'Join the room before playing.')
                if action != 'privacy' and (type(data.get('revision')) is not int or data['revision'] != record['revision']):
                    fail(409, 'The position changed. Try again.')
                if action == 'privacy':
                    private = data.get('private')
                    if viewer != host(record):
                        fail(403, 'Only the room creator can change its privacy.')
                    if type(private) is not bool:
                        fail(400, 'Choose whether the room is private.')
                    record.update(private=private, listed=not private)
                elif action == 'undo':
                    undo_to(record, data.get('ply', len(record['moves']) - 1), timestamp)
                else:
                    if record['result'] or not ready(record):
                        fail(409, 'The game is not active.')
                    if action == 'resign':
                        if viewer == 'both':
                            fail(409, 'Resignation is for online or computer games.')
                        record.update(clock=current_clocks(record, timestamp), started=None,
                                      result={'winner': 'black' if viewer == 'white' else 'white',
                                              'reason': 'Resignation'})
                    else:
                        board, _ = position(record)
                        if viewer not in ('both', game.side(board.turn)):
                            fail(403, 'It is the other side’s turn.')
                        key = data.get('move')
                        if not isinstance(key, str) or not re.fullmatch(r'[a-h1-8pnbrqkPNBRQK@?~]{4,10}', key):
                            fail(400, 'Send a valid move.')
                        move = next((move for move in game.move_list(board) if game.describe(move)['key'] == key), None)
                        if move is None:
                            error = illegal_move(record, game.side(board.turn), timestamp)
                        else:
                            play(record, board, move, timestamp)
            store.save(record, timestamp)
            store.touch(room, timestamp)
            response = {'room': translated_view(record, fresh or token, timestamp)}
            if fresh:
                response['token'] = fresh
            if error:
                response['error'] = error
        return self.send_json(422 if error else 200, response)

    def engine(self, room, action, data, token):
        store = self.server.store
        computer = action == 'computer'
        with store.lock:
            record = store.load(room, now_ms())
            check_room_access(record, token)
            viewer = player(record, token)
            if not viewer:
                fail(403, 'Only the players can request engine analysis.')
            if record['mode'] == 'online' and not record['result']:
                fail(403, 'Engine analysis is available after online games.')
            ply = None if computer else parse_ply(data.get('ply'))
            check_ply(ply, record)
            board, repetitions = position(record, ply)
            if computer:
                if (record['mode'] != 'computer' or record['result'] or viewer == game.side(board.turn)
                        or type(data.get('revision')) is not int or data['revision'] != record['revision']):
                    fail(409, 'It is not the computer’s turn.')
            elif game.outcome(board, repetitions):
                return self.send_json(200, {'analysis': {'engine': 'Game over', 'depth': 0, 'lines': []}})
            level = record.get('computerLevel', game.DEFAULT_COMPUTER_LEVEL) if computer else None
            search_key = (record['variant'], tuple(move['key'] for move in record['moves'][:ply]),
                          level, record.get('rulesVersion', 1))
            seed = f"{room}:{record.get('positionRevision', record['revision'])}"
        best = game.beginner_move(board, level, seed) if computer else None
        try:
            result = cached_analysis(search_key, board, repetitions) if best is None else None
        except game.EngineBusy as exc:
            fail(503, str(exc))
        if not computer:
            return self.send_json(200, {'analysis': result})
        with store.lock:
            timestamp = now_ms()
            updated = store.load(room, timestamp)
            if updated.get('positionRevision', updated['revision']) != record.get('positionRevision', record['revision']):
                fail(409, 'The position changed. Try again.')
            if best is None:
                best = game.computer_move(result['lines'], board.turn, level, seed,
                                          native=result['engine'] == 'Earthshift native')
            move = next((move for move in game.move_list(board) if game.describe(move)['key'] == best), None)
            if move is None:
                fail(503, 'The engine did not return a legal move.')
            play(updated, board, move, timestamp)
            store.save(updated, timestamp)
            view = translated_view(updated, token, timestamp)
        return self.send_json(200, {'room': view})

    def handle_request(self):
        try:
            self.service()
        except RequestError as exc:
            # Close if rejecting a request before consuming its body.
            self.close_connection = True
            self.send_json(exc.status, {'error': str(exc)})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True
        except Exception:
            self.close_connection = True
            logging.exception('Unexpected chess request failure')
            self.send_json(500, {'error': 'The Earthshift server encountered an error.'})

    do_GET = do_HEAD = do_POST = handle_request

    def log_request(self, code='-', size='-'):
        if str(code).startswith('5'):
            super().log_request(code, size)


def parse_ply(value, *, limit=MAX_PLIES):
    if value is None:
        return None
    if isinstance(value, str) and len(value) <= len(str(limit)) and value.isascii() and value.isdecimal():
        value = int(value)
    if type(value) is not int or not 0 <= value <= limit:
        fail(400, 'Invalid move number.')
    return value


def check_ply(ply, record):
    if ply is None:
        return
    if ply > len(record['moves']):
        fail(404, 'This move has not been played.')


ANALYSIS_CACHE = {}
ANALYSIS_LOCK = threading.Lock()
ANALYSIS_PENDING = set()


def cached_analysis(key, board, repetitions):
    with ANALYSIS_LOCK:
        if key in ANALYSIS_CACHE:
            return ANALYSIS_CACHE[key]
        if key in ANALYSIS_PENDING:
            raise game.EngineBusy('This position is already being analyzed. Try again in a moment.')
        ANALYSIS_PENDING.add(key)
    try:
        result = game.analysis(board, computer_level=key[2], repetitions=repetitions, history=key[1])
        if result['depth'] >= 2:
            with ANALYSIS_LOCK:
                if len(ANALYSIS_CACHE) >= 256:
                    del ANALYSIS_CACHE[next(iter(ANALYSIS_CACHE))]
                ANALYSIS_CACHE[key] = result
        return result
    finally:
        with ANALYSIS_LOCK:
            ANALYSIS_PENDING.remove(key)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64

    def __init__(self, address, store):
        super().__init__(address, Handler)
        self.store = store
        self.slots = threading.BoundedSemaphore(64)

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()

    def service_actions(self):
        timestamp = now_ms()
        if timestamp - self.store.pruned >= ROOM_CLEANUP_MS:
            self.store.prune_idle(timestamp)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', default='0.0.0.0')
    parser.add_argument('--port', type=int, default=8080)
    parser.add_argument('--db', default='/data/rooms.sqlite3')
    args = parser.parse_args()
    earth_engine.weights_from_disk()
    if os.environ.get('EARTHSHIFT_REQUIRE_NATIVE') == '1' and (
            game.native_engine.ENGINE is None or game.native_engine.BLAZE is None):
        raise SystemExit('The native Earthshift library is missing.')
    for executable in (game.STOCKFISH, game.FAIRY):
        if not os.access(executable, os.X_OK):
            raise SystemExit(f'Engine is not executable: {executable}')
    with Server((args.host, args.port), Store(args.db)) as server:
        server.serve_forever()


if __name__ == '__main__':
    main()
