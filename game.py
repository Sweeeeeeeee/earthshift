"""One rules interface shared by room validation and engine analysis."""

import logging
import os
import threading
from collections import Counter, OrderedDict
from functools import lru_cache
from hashlib import blake2b

import chess
import chess.engine
import chess.variant

import earth_engine
import native_engine
from earthshift import Position, children, legal_children

VARIANTS = {
    'standard': chess.Board,
    'crazyhouse': chess.variant.CrazyhouseBoard,
    'antichess': chess.variant.AntichessBoard,
    'earthshift': Position.from_fen,
}
STOCKFISH = os.environ.get('CHESS_STOCKFISH', '/usr/games/stockfish')
FAIRY = os.environ.get('CHESS_FAIRY_STOCKFISH', '/usr/games/fairy-stockfish')
# The web host shares one CPU with the rest of the site.
ENGINE_SLOTS = threading.BoundedSemaphore(1)
UCI_TIMEOUT = 18
ENGINE_LOCKS = {path: threading.Lock() for path in (STOCKFISH, FAIRY)}
ENGINES = {}
DEFAULT_COMPUTER_LEVEL = 6
# Percentile bands in ascending move quality for the three beginner levels.
BEGINNER_BANDS = ((0, 20), (25, 55), (60, 85))
# Search seconds, depth limit, candidate count and allowable centipawn loss.
COMPUTER_LEVELS = (
    (0.020, 2, 3, 230), (0.029, 3, 3, 180), (0.041, 4, 3, 135),
    (0.055, 5, 3, 100), (0.075, 6, 3, 75), (0.100, 7, 3, 50),
    (0.135, 8, 2, 30), (0.182, 9, 1, 0), (0.246, 10, 1, 0), (0.332, 11, 1, 0),
    # Blaze gets half the per-move search budget of the opponent five levels below.
    (0.050, 16, 1, 0), (0.0675, 17, 1, 0), (0.091, 18, 1, 0),
    (0.123, 19, 1, 0), (0.166, 20, 1, 0),
)
LEGACY_COMPUTER_LEVELS = (
    (0.055, 2, 5, 230), (0.085, 2, 5, 180), (0.12, 3, 4, 135),
    (0.18, 3, 4, 100), (0.25, 4, 3, 75), (0.36, 5, 3, 50),
    (0.52, 6, 3, 30), (0.72, 7, 2, 15), (1.05, 8, 1, 0), (1.60, 10, 1, 0),
)
POSITION_TAILS = OrderedDict()
POSITION_LOCK = threading.Lock()


def replay(variant, keys, rules=3):
    board, positions, _ = replay_details(variant, keys, rules)
    return board, positions


@lru_cache(maxsize=256)
def replay_details(variant, keys, rules=3):
    if variant != 'earthshift':
        board = VARIANTS[variant]()
        captures = Counter()
        for key in keys:
            move = board.parse_uci(key)
            if board.is_en_passant(move):
                captures['p' if board.turn else 'P'] += 1
            elif board.is_capture(move):
                captures[board.piece_at(move.to_square).symbol()] += 1
            board.push(move)
        return board, Counter(), captures

    cached = None
    with POSITION_LOCK:
        for prefix in range(len(keys) - 1, max(-1, len(keys) - 10), -1):
            lookup = rules, keys[:prefix]
            cached = POSITION_TAILS.get(lookup)
            if cached is not None:
                POSITION_TAILS.move_to_end(lookup)
                break
    if cached is None:
        board = Position.from_fen(rules=rules)
        positions = Counter({board.repetition_key(): 1})
        captures = Counter()
        prefix = 0
    else:
        board, seen, taken = cached
        positions = seen.copy()
        captures = taken.copy()
    for key in keys[prefix:]:
        move, child = next((move, child) for move, child in children(board) if move.key == key)
        if move.capture is not None:
            captures[board.pieces[move.capture]] += 1
        board = child
        positions[board.repetition_key()] += 1
    lookup = rules, keys
    with POSITION_LOCK:
        POSITION_TAILS[lookup] = board, positions, captures
        POSITION_TAILS.move_to_end(lookup)
        if len(POSITION_TAILS) > 160:
            POSITION_TAILS.popitem(last=False)
    return board, positions, captures


def outcome(board, positions):
    if isinstance(board, Position):
        if not children(board):
            return {'winner': side(not board.turn), 'reason': 'Checkmate'} if board.in_check() else {
                'winner': None, 'reason': 'Stalemate'}
        if sum(bool(piece) for piece in board.pieces) == 2:
            return {'winner': None, 'reason': 'Insufficient material'}
        if positions[board.repetition_key()] >= 3:
            return {'winner': None, 'reason': 'Threefold repetition'}
        if board.halfmoves >= 100:
            return {'winner': None, 'reason': 'Fifty-move rule'}
    else:
        result = board.outcome()
        if result:
            return {'winner': side(result.winner) if result.winner is not None else None,
                    'reason': ' '.join(result.termination.name.split('_')).capitalize()}
        if board.is_fifty_moves():
            return {'winner': None, 'reason': 'Fifty-move rule'}
        if board.is_repetition(3):
            return {'winner': None, 'reason': 'Threefold repetition'}
    return None


def side(color):
    return 'white' if color else 'black'


def describe(move):
    if isinstance(move, chess.Move):
        return {'key': move.uci(), 'from': None if move.drop else chess.square_name(move.from_square),
                'to': chess.square_name(move.to_square),
                'promotion': chess.piece_symbol(move.promotion) if move.promotion else None,
                'drop': chess.piece_symbol(move.drop) if move.drop else None}
    return {'key': move.key, 'from': chess.square_name(move.source), 'to': chess.square_name(move.target),
            'promotion': move.promotion or None, 'drop': None,
            'portal': chess.square_name(move.entry) if move.entry is not None else None}


def move_list(board):
    return (move for move, _ in children(board)) if isinstance(board, Position) else board.legal_moves


def move_label(board, move):
    return move.label if isinstance(board, Position) else board.san(move)


def board_view(board):
    if isinstance(board, Position):
        pieces = {chess.square_name(sq): p for sq, p in enumerate(board.pieces) if p}
        return pieces, None, board.in_check()
    pieces = {chess.square_name(sq): piece.symbol() for sq, piece in board.piece_map().items()}
    pockets = None
    if isinstance(board, chess.variant.CrazyhouseBoard):
        pockets = {side(color): {chess.piece_symbol(piece): board.pockets[color].count(piece)
                                 for piece in range(chess.PAWN, chess.KING)}
                   for color in (True, False)}
    return pieces, pockets, board.is_check() and not isinstance(board, chess.variant.AntichessBoard)


def analysis(board, *, computer_level=None, repetitions=None, history=None):
    native = isinstance(board, Position) and board.rules == 3 and native_engine.ENGINE is not None
    levels = COMPUTER_LEVELS if native else LEGACY_COMPUTER_LEVELS
    blaze = computer_level is not None and computer_level > len(LEGACY_COMPUTER_LEVELS)
    if blaze and (not native or native_engine.BLAZE is None):
        raise EngineBusy('This level requires the Blaze engine and current Earthshift rules.')
    analysis_profile = (0.62, 12, 3, 0) if native else (2.20, 10, 3, 0)
    profile = levels[computer_level - 1] if computer_level is not None else analysis_profile
    seconds, depth_limit, count, _ = profile
    if isinstance(board, Position) and not native and (computer_level is None or computer_level >= 9):
        opening = earth_engine.opening_lines(board, history, count)
        if opening:
            return earth_analysis(board, *opening)
    if not ENGINE_SLOTS.acquire(blocking=False):
        raise EngineBusy('The engine is busy. Try again in a moment.')
    try:
        if native:
            depth, lines = native_engine.search(board, seconds=seconds, max_depth=depth_limit,
                                                lines=count, repetitions=repetitions,
                                                engine=native_engine.BLAZE if blaze else native_engine.ENGINE)
            return earth_analysis(board, depth, lines, engine='Earthshift native')
        if isinstance(board, Position):
            depth, lines = earth_engine.search(board, seconds=seconds, max_depth=depth_limit,
                                               lines=count, wall_seconds=max(0.35, seconds * 3),
                                               repetitions=repetitions)
            return earth_analysis(board, depth, lines)
        return uci_analysis(board, computer_level)
    except (OSError, TimeoutError, chess.engine.EngineError) as exc:
        logging.warning('Chess engine failed: %s', exc)
        raise EngineBusy('The engine is temporarily unavailable.') from exc
    finally:
        ENGINE_SLOTS.release()



def earth_analysis(board, depth, lines, *, engine='Earthshift engine'):
    return {'engine': engine, 'depth': depth,
            'lines': [{'score': earth_score(score, board.turn),
                       'moves': [dict(describe(move), label=move.label) for move in pv[:10]]}
                      for score, pv in lines]}


def beginner_move(board, level, seed):
    if not isinstance(board, Position) or not 1 <= level <= len(BEGINNER_BANDS):
        return None
    evaluate = earth_engine.make_evaluator(earth_engine.weights_from_disk())
    color = 1 if board.turn else -1
    ranked = []
    for move, child in children(board):
        exposed = max((
            (earth_engine.PIECE_VALUE[child.pieces[reply.capture]] if reply.capture is not None else 0)
            + (earth_engine.PIECE_VALUE[reply.promotion] - 100 if reply.promotion else 0)
            for reply, _ in legal_children(child, tactical=True)
        ), default=0)
        score = color * evaluate(child.pieces) - exposed
        if child.in_check() and not children(child):
            score = earth_engine.MATE
        ranked.append((score, move.key))
    if not ranked:
        return None
    ranked.sort()
    low, high = BEGINNER_BANDS[level - 1]
    last = len(ranked) - 1
    start, end = low * last // 100, high * last // 100
    roll = int.from_bytes(blake2b(seed.encode(), digest_size=4).digest(), 'big')
    return ranked[start + roll % (end - start + 1)][1]


def computer_move(lines, white, level, seed, *, native=False):
    if not lines:
        return None

    def score(line):
        value = line['score']
        if 'mate' in value:
            mate = value['mate']
            cp = (earth_engine.MATE - abs(mate)) * (1 if mate > 0 else -1)
        else:
            cp = value['cp']
        return cp if white else -cp

    levels = COMPUTER_LEVELS if native else LEGACY_COMPUTER_LEVELS
    loss = levels[level - 1][3]
    best = score(lines[0])
    choices = [line for line in lines[1:] if best - score(line) <= loss]
    roll = int.from_bytes(blake2b(seed.encode(), digest_size=4).digest(), 'big')
    # Lower levels vary among credible alternatives, without throwing away proven wins.
    selected = (choices[(roll // 100) % len(choices)]
                if choices and abs(best) < earth_engine.MATE // 2 and roll % 100 < loss // 3
                else lines[0])
    return selected['moves'][0]['key'] if selected['moves'] else None


def uci_analysis(board, computer_level):
    path = STOCKFISH if type(board) is chess.Board else FAIRY
    lock = ENGINE_LOCKS[path]
    if not lock.acquire(blocking=False):
        raise EngineBusy('This engine is busy. Try again in a moment.')
    try:
        engine = ENGINES.get(path)
        if engine is None:
            engine = chess.engine.SimpleEngine.popen_uci(path, timeout=UCI_TIMEOUT)
            ENGINES[path] = engine
            engine.configure({'Threads': 1, 'Hash': 8})
        seconds, _, count, _ = (LEGACY_COMPUTER_LEVELS[computer_level - 1] if computer_level is not None
                                 else (0.52, 0, 3, 0))
        infos = engine.analyse(board, chess.engine.Limit(time=seconds), multipv=count, game=object())
        return {'engine': engine.id['name'], 'depth': min((info.get('depth', 0) for info in infos), default=0),
                'lines': [stockfish_line(board, info) for info in infos if info.get('pv')]}
    except (OSError, TimeoutError, chess.engine.EngineError):
        engine = ENGINES.pop(path, None)
        if engine:
            engine.close()
        raise
    finally:
        lock.release()


def earth_score(score, turn):
    if abs(score) >= earth_engine.MATE // 2:
        moves = (earth_engine.MATE - abs(score) + 1) // 2
        return {'mate': moves if (score > 0) == turn else -moves}
    return {'cp': score if turn else -score}


def stockfish_line(board, info):
    pov = info['score'].white()
    line = []
    pos = board.copy(stack=False)
    for move in info['pv'][:12]:
        if move not in pos.legal_moves:
            break
        line.append(dict(describe(move), label=move_label(pos, move)))
        pos.push(move)
    return {'score': {'mate': pov.mate()} if pov.is_mate() else {'cp': pov.score()}, 'moves': line}


class EngineBusy(Exception):
    pass
