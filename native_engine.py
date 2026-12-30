"""Native search for current Earthshift rooms."""

import ctypes as C
import time
from pathlib import Path

import chess

from earthshift import children

PIECES = {piece: index for index, piece in enumerate(' pnbrqkPNBRQK')}
PIECES[''] = 0
BoardInput = C.c_uint8 * 64


class SearchResult(C.Structure):
    _fields_ = [('nodes', C.c_uint64), ('score', C.c_int), ('depth', C.c_int),
                ('length', C.c_int), ('moves', C.c_uint32 * 128)]


def load(path=None):
    filename = Path(__file__).with_name('libearth.so') if path is None else Path(path)
    if not filename.is_file():
        return None
    engine = C.CDLL(str(filename.resolve()))
    board = [C.POINTER(C.c_uint8), C.c_uint, C.c_uint, C.c_int, C.c_int]
    engine.earth_hash.argtypes = board
    engine.earth_hash.restype = C.c_uint64
    engine.earth_search_variation.argtypes = board + [C.POINTER(C.c_uint64), C.c_int, C.c_int,
        C.c_double, C.POINTER(C.c_uint32), C.c_int, C.POINTER(SearchResult)]
    engine.earth_search_variation.restype = None
    return engine


ENGINE = load()
BLAZE = load(Path(__file__).with_name('libblaze.so'))


def inputs(pieces, turn, rights, ep, halfmoves=0):
    return (BoardInput(*(PIECES[piece] for piece in pieces)), int(turn),
            sum(1 << 'KQkq'.index(right) for right in rights), 64 if ep is None else ep, halfmoves)


def move_key(encoded):
    source, target = encoded & 63, (encoded >> 6) & 63
    entry, promo = (encoded >> 12) & 127, encoded >> 19
    suffix = ' pnbrqk'[promo] if promo else ''
    origin = chess.square_name(source)
    if entry == 64:
        return origin + chess.square_name(target) + suffix
    return origin + chess.square_name(entry) + suffix + '~' + chess.square_name(target)


def search(position, *, seconds, max_depth, lines, repetitions=None, engine=None):
    engine = ENGINE if engine is None else engine
    prior = []
    for (pieces, turn, rights, ep), visits in (repetitions or {}).items():
        if visits:
            key = engine.earth_hash(*inputs(pieces, turn, rights, ep))
            prior.extend([key] * min(visits, 3))
    if not prior:
        prior.append(engine.earth_hash(*inputs(*position.repetition_key())))
    history = (C.c_uint64 * len(prior))(*prior)
    banned = (C.c_uint32 * lines)()
    root = inputs(position.pieces, position.turn, position.rights, position.ep, position.halfmoves)
    answer = []
    depth = 0
    deadline = time.monotonic() + seconds
    for index in range(lines):
        remaining = max(0.003, deadline - time.monotonic())
        if index == 0 and lines > 1:
            remaining *= 0.58
        else:
            remaining /= lines - index
        result = SearchResult()
        engine.earth_search_variation(*root, history, len(prior), max_depth, remaining,
                                      banned, index, C.byref(result))
        if not result.length:
            break
        banned[index] = result.moves[0]
        board, line = position, []
        for encoded in result.moves[:min(result.length, 10)]:
            key = move_key(encoded)
            option = next(((move, child) for move, child in children(board) if move.key == key), None)
            if option is None:
                raise RuntimeError('Native Earthshift returned an invalid continuation.')
            move, board = option
            line.append(move)
        if index == 0:
            depth = result.depth
        answer.append((result.score, tuple(line)))
    return depth, answer
