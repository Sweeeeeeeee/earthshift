"""Earthshift alpha-beta search and variant-trained position evaluation."""

import json
import time
from dataclasses import dataclass
from functools import lru_cache
from itertools import chain
from pathlib import Path

from chess import scan_forward

from earthshift import BITS, PATHS, children, legal_child, legal_children, physical

MATE = 30_000
KINDS = 'pnbrqk'
SQUARE_FEATURES = {
    (piece, square): (KINDS.index(piece.lower()) * 64 + (square if piece.isupper() else 63 - square),
                      1 if piece.isupper() else -1)
    for square in range(64) for piece in KINDS + KINDS.upper()
}
BASE_MATERIAL = (100, 320, 330, 500, 930)
# Material, minor centralization, pawn progress, shelter, portal access,
# then rook activity, queen activity, advanced pawns, endgame king activity and tempo.
POSITIONAL_WEIGHTS = (*BASE_MATERIAL, 12, 12, 16, 8, 0, 12, 8, 32, 30, 15)
# Passed, supported and doubled pawns, open and semi-open rook files,
# king shelter, nearby enemy pieces, bishop pair, endgame pawns and king confinement.
CONTEXT_PRIOR = (28, 12, -14, 14, 8, 14, 7, 18, 12, 12)
BASE_WEIGHTS = (*POSITIONAL_WEIGHTS, *CONTEXT_PRIOR)
MODEL_PATH = Path(__file__).with_name('earth_model.json')
PHASE = dict(zip(KINDS + KINDS.upper(), (0, 1, 1, 2, 4, 0) * 2))
PIECE_VALUE = dict(zip(KINDS + KINDS.upper(), (*BASE_MATERIAL, 1000) * 2))


def feature_table():
    table = {}
    for symbol in KINDS + KINDS.upper():
        kind = symbol.lower()
        white = symbol.isupper()
        sign = 1 if white else -1
        for square in range(64):
            rank, file = divmod(square, 8)
            advance = rank if white else 7 - rank
            center = 1 - (abs(3.5 - file) + abs(3.5 - rank)) / 7
            x, _ = physical(square)
            contact = 1 - (abs(1.5 - x) + abs(3.5 - rank)) / 9
            shelter = (1 - advance / 3) * abs(3.5 - file) / 3.5 if advance < 3 else 0
            routes = PATHS[symbol if kind == 'p' else kind, square]
            portals = sum(entry is not None for _, _, entry in routes)
            values = [float(kind == other) for other in KINDS[:-1]]
            values.extend((center if kind == 'n' else 0, center if kind == 'b' else 0,
                           max(0, advance - 1) / 4 if kind == 'p' else 0,
                           shelter if kind == 'k' else 0,
                           min(portals, 4) / 2 if kind in 'pnbrq' else 0,
                           contact if kind == 'r' else 0, contact if kind == 'q' else 0,
                           max(0, advance - 3) ** 2 / 9 if kind == 'p' else 0,
                           contact if kind == 'k' else 0))
            table[symbol, square] = tuple(sign * value for value in values)
    return table


FEATURES = feature_table()


def interaction_tables():
    pushes, pawn_attacks, support = {}, {}, {}
    for symbol in 'pP':
        for square in range(64):
            key = symbol, square
            moves = PATHS[key]
            pawn_attacks[key] = sum({BITS[target] for dx, target, _ in moves if dx})
            pushes[key] = next((target for dx, target, _ in moves if not dx), None)
        for square in range(64):
            support[symbol, square] = sum(BITS[src] for src in range(64)
                                          if pawn_attacks[symbol, src] & BITS[square])
    forward, opposition = {}, {}
    for symbol in 'pP':
        for square in range(64):
            path, attacks, target = 0, pawn_attacks[symbol, square], pushes[symbol, square]
            while target is not None:
                path |= BITS[target]
                attacks |= pawn_attacks[symbol, target]
                target = pushes[symbol, target]
            forward[symbol, square] = path
            opposition[symbol, square] = path | attacks | BITS[square]
    blockers = {}
    for symbol in 'pP':
        for square in range(64):
            blockers[symbol, square] = sum(BITS[other] for other in range(64)
                                            if opposition[symbol.swapcase(), other]
                                            & (forward[symbol, square] | BITS[square]))
    king_near, rook_files, neighbors = [], [], []
    for square in range(64):
        near = {target for target, _, _ in PATHS['k', square]}
        neighbors.append(near - {square})
        king_near.append(sum({BITS[target] for src in near for target, _, _ in PATHS['k', src]} |
                             {BITS[target] for target in near}))
        rook_files.append(sum({BITS[target] for target, _, _ in PATHS['r', square]
                               if target // 8 != square // 8}))
    distances = []
    for square in range(64):
        distance = {square: 0}
        frontier = [square]
        for src in frontier:
            for target in neighbors[src] - distance.keys():
                distance[target] = distance[src] + 1
                frontier.append(target)
        distances.append(tuple(distance[target] for target in range(64)))
    return forward, support, blockers, king_near, rook_files, distances, tuple(map(len, neighbors))


FORWARD, SUPPORT, BLOCKING_PAWNS, KING_AREA, ROOK_FILES, KING_DISTANCE, KING_DEGREE = interaction_tables()


def context_features(pieces, phase):
    colors, pawns, rooks, bishops, kings = [0, 0], [0, 0], [0, 0], [0, 0], [0, 0]
    for square, piece in enumerate(pieces):
        if not piece:
            continue
        white = piece.isupper()
        colors[white] |= BITS[square]
        if piece in 'pP':
            pawns[white] |= BITS[square]
        elif piece in 'rR':
            rooks[white] |= BITS[square]
        elif piece in 'bB':
            bishops[white] += 1
        elif piece in 'kK':
            kings[white] = square
    passed = supported = doubled = opened = semi_open = 0
    for white, symbol, sign in ((True, 'P', 1), (False, 'p', -1)):
        for square in scan_forward(pawns[white]):
            key = symbol, square
            advance = square // 8 if white else 7 - square // 8
            if not pawns[not white] & BLOCKING_PAWNS[key]:
                passed += sign * (1 + advance / 5)
            supported += sign * bool(pawns[white] & SUPPORT[key])
            doubled += sign * bool(pawns[white] & FORWARD[key])
        for square in scan_forward(rooks[white]):
            mask = ROOK_FILES[square]
            if not pawns[white] & mask:
                if pawns[not white] & mask:
                    semi_open += sign
                else:
                    opened += sign
    white_area, black_area = KING_AREA[kings[True]], KING_AREA[kings[False]]
    shield = (white_area & pawns[True]).bit_count() - (black_area & pawns[False]).bit_count()
    threats = (black_area & colors[True]).bit_count() - (white_area & colors[False]).bit_count()
    pair = int(bishops[True] >= 2) - int(bishops[False] >= 2)
    pawns_endgame = pawns[True].bit_count() - pawns[False].bit_count()
    bare_black, bare_white = colors[False].bit_count() == 1, colors[True].bit_count() == 1
    confinement = 0
    if bare_black != bare_white:
        stronger, weaker = kings[bare_black], kings[bare_white]
        approach = 7 - KING_DISTANCE[stronger][weaker]
        confinement = (approach + 8 - KING_DEGREE[weaker]) * (1 if bare_black else -1)
    return (passed, supported, doubled, opened, semi_open, shield * phase,
            threats * phase, pair, pawns_endgame * (1 - phase), confinement)


def features(pieces, turn):
    occupied = [(piece, sq) for sq, piece in enumerate(pieces) if piece]
    vector = list(map(sum, zip(*(FEATURES[key] for key in occupied))))
    opening = min(24, sum(PHASE[piece] for piece, _ in occupied)) / 24
    vector[8] *= opening
    vector[-1] *= 1 - opening
    vector.append(1 if turn else -1)
    return (*vector, *context_features(pieces, opening))


@lru_cache(maxsize=1)
def load_model():
    return json.loads(MODEL_PATH.read_text())


def weights_from_disk():
    return tuple(load_model()['weights'])


def opening_lines(position, history, count):
    if position.rules != 3 or history is None or len(history) > 2:
        return None
    entry = load_model().get('opening_book', {}).get(' '.join(history))
    if not entry:
        return None
    depth, rows = entry
    ranked = []
    for score, keys in rows[:count]:
        pos, pv = position, []
        for key in keys:
            found = next(((move, child) for move, child in children(pos) if move.key == key), None)
            if found is None:
                return None
            move, pos = found
            pv.append(move)
        ranked.append((score, pv))
    return depth, ranked


@lru_cache(maxsize=4)
def make_evaluator(weights):
    weights = tuple(weights) + POSITIONAL_WEIGHTS[len(weights):]
    context = weights[len(POSITIONAL_WEIGHTS):len(BASE_WEIGHTS)]
    use_context = any(context)
    squares = weights[len(BASE_WEIGHTS):]
    values = {}
    for key, vector in FEATURES.items():
        piece, _ = key
        opening = vector[8] * weights[8]
        endgame = vector[-1] * weights[13]
        base = sum(a * b for a, b in zip(vector, weights)) - opening
        if squares:
            index, sign = SQUARE_FEATURES[key]
            base += sign * squares[index]
        values[key] = (base, opening - endgame, PHASE[piece])

    @lru_cache(maxsize=4096)
    def evaluate(pieces):
        total, tapered, phase = 0.0, 0.0, 0
        for square, piece in enumerate(pieces):
            if piece:
                base, delta, material = values[piece, square]
                total += base
                tapered += delta
                phase += material
        opening = min(24, phase) / 24
        score = total + tapered * opening
        if use_context:
            score += sum(a * b for a, b in zip(context_features(pieces, opening), context))
        return round(score)

    return evaluate


class Deadline(Exception):
    pass


@dataclass(slots=True)
class Entry:
    depth: int
    score: int
    bound: int
    line: tuple


def search(position, *, seconds=0.8, max_depth=7, lines=3, weights=None,
           node_limit=None, wall_seconds=None, repetitions=None):
    model = weights_from_disk() if weights is None else tuple(weights)
    evaluate = make_evaluator(model)
    tempo = round(model[14]) if len(model) > 14 else 0
    cpu_deadline = time.thread_time() + seconds
    wall_deadline = time.monotonic() + (wall_seconds if wall_seconds is not None else seconds * 3)
    table, history, killers = {}, {}, {}
    played = dict(repetitions or {})
    played.setdefault(position.repetition_key(), 1)
    nodes = 0

    def tick():
        nonlocal nodes
        nodes += 1
        if (node_limit is not None and nodes >= node_limit or nodes % 32 == 0
                and (time.thread_time() >= cpu_deadline or time.monotonic() >= wall_deadline)):
            raise Deadline

    def static(pos):
        return evaluate(pos.pieces) * (1 if pos.turn else -1) + tempo

    def ordered_children(pos, *, tactical=False, hint=None, killer=None):
        king = pos.pieces.index('K' if pos.turn else 'k')
        # A table move was already checked in this exact position. Try it
        # before paying to generate the other candidates.
        if hint is not None:
            yield hint, pos.after(hint)

        def priority(move):
            if move.capture is not None or move.promotion:
                victim = PIECE_VALUE[pos.pieces[move.capture]] if move.capture is not None else 0
                promotion = PIECE_VALUE[move.promotion] if move.promotion else 0
                return 10_000 + 8 * (victim + promotion) - PIECE_VALUE[pos.pieces[move.source]]
            if move == killer:
                return 10_000
            return history.get((pos.turn, move), 0) - (move.source == move.target)

        for move in sorted(pos.pseudo_moves(tactical), key=priority, reverse=True):
            if move != hint:
                child = legal_child(pos, move, king)
                if child is not None:
                    yield move, child

    def quiescence(pos, alpha, beta, ply, remaining):
        tick()
        check = pos.in_check()
        draw = pos.halfmoves >= 100 or (pos.colors[0] | pos.colors[1]).bit_count() == 2
        if not draw and pos.halfmoves and played.get(pos.repetition_key(), 0) >= 2:
            return 0, ()
        if not check:
            if draw:
                return 0, ()
            score = static(pos)
            if score >= beta or remaining <= 0:
                return (score if next(legal_children(pos), None) is not None else 0), ()
        options = ordered_children(pos, tactical=not check)
        first = next(options, None)
        if first is None:
            if check:
                return -MATE + ply, ()
            if next(legal_children(pos), None) is None:
                return 0, ()
        if draw:
            return 0, ()
        if check:
            score = static(pos)
        if remaining <= 0 or first is None:
            return score, ()
        best, line = (-MATE if check else score), ()
        if best >= beta:
            return best, line
        alpha = max(alpha, best)
        for move, child in chain((first,), options):
            score, tail = quiescence(child, -beta, -alpha, ply + 1, remaining - 1)
            score = -score
            if score > best:
                best, line = score, (move, *tail)
            if best >= beta:
                break
            alpha = max(alpha, best)
        return best, line

    def negamax(pos, depth, alpha, beta, ply):
        if depth <= 0:
            return quiescence(pos, alpha, beta, ply, 5)
        tick()
        repetition = pos.repetition_key()
        prior_visits = played.get(repetition, 0)
        if prior_visits >= 2:
            return 0, ()
        key = (pos, ply)
        entry = table.get(key) if not prior_visits else None
        if entry and entry.depth >= depth:
            if (entry.bound == 0 or entry.bound > 0 and entry.score >= beta
                    or entry.bound < 0 and entry.score <= alpha):
                return entry.score, entry.line
        options = ordered_children(pos, hint=entry.line[0] if entry else None, killer=killers.get(ply))
        first = next(options, None)
        if first is None:
            return (-MATE + ply if pos.in_check() else 0), ()
        if pos.halfmoves >= 100 or (pos.colors[0] | pos.colors[1]).bit_count() == 2:
            return 0, ()
        best, line = -MATE, ()
        original_alpha = alpha
        played[repetition] = prior_visits + 1
        check = None
        preferred = entry.line[0] if entry else None
        killer = killers.get(ply)
        try:
            for index, (move, child) in enumerate(chain((first,), options)):
                # Defer deeper work on late quiet moves. Portal moves and
                # checks are often forcing even when they take no material.
                if (depth >= 3 and index >= 6 and abs(alpha) < MATE // 2 and move != preferred
                        and move != killer and move.entry is None and move.capture is None and not move.promotion):
                    if check is None:
                        check = pos.in_check()
                    if not check and not child.in_check():
                        reduction = 2 if depth >= 6 and index >= 12 else 1
                        score, tail = negamax(child, depth - 1 - reduction, -alpha - 1, -alpha, ply + 1)
                        if -score <= alpha:
                            if -score > best:
                                best, line = -score, (move, *tail)
                            continue
                if index and depth >= 3 and alpha + 1 < beta and alpha > -MATE:
                    score, tail = negamax(child, depth - 1, -alpha - 1, -alpha, ply + 1)
                    if alpha < -score < beta:
                        score, tail = negamax(child, depth - 1, -beta, -alpha, ply + 1)
                else:
                    score, tail = negamax(child, depth - 1, -beta, -alpha, ply + 1)
                score = -score
                if score > best:
                    best, line = score, (move, *tail)
                alpha = max(alpha, best)
                if alpha >= beta:
                    if move.capture is None and not move.promotion:
                        history_key = (pos.turn, move)
                        history[history_key] = min(9999, history.get(history_key, 0) + depth * depth)
                        killers[ply] = move
                    break
        finally:
            if prior_visits:
                played[repetition] = prior_visits
            else:
                del played[repetition]
        if not prior_visits and len(table) < 20_000 and (entry is None or depth >= entry.depth):
            bound = 1 if best >= beta else -1 if best <= original_alpha else 0
            table[key] = Entry(depth, best, bound, line)
        return best, line

    root = children(position)
    if not root:
        return 0, []
    drawn = {move for move, child in root if repetitions and repetitions.get(child.repetition_key(), 0) >= 2}
    result = sorted(((0 if move in drawn else -static(child), (move,)) for move, child in root),
                    key=lambda item: item[0], reverse=True)
    completed = 0
    by_move = dict(root)
    for depth in range(1, max_depth + 1):
        try:
            scored = []
            for prior, (move, *_) in result:
                threshold = scored[lines - 1][0] if len(scored) >= lines else -MATE
                if move in drawn:
                    score, tail = 0, ()
                elif depth >= 4 and not scored and abs(prior) < MATE // 2:
                    margin = 85 + abs(tempo)
                    score, tail = negamax(by_move[move], depth - 1, -prior - margin, -prior + margin, 1)
                    if abs(-score - prior) >= margin:
                        score, tail = negamax(by_move[move], depth - 1, -MATE, MATE, 1)
                else:
                    score, tail = negamax(by_move[move], depth - 1, -MATE, -threshold, 1)
                scored.append((-score, (move, *tail)))
                scored.sort(key=lambda item: item[0], reverse=True)
            result = scored
            completed = depth
        except Deadline:
            break
    return completed, result[:lines]
