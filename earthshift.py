"""Rules for the shifted physical board, with ordinary algebraic square names."""

from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache

import chess

STRAIGHT = ((1, 0), (-1, 0), (0, 1), (0, -1))
DIAGONAL = ((1, 1), (1, -1), (-1, 1), (-1, -1))
KNIGHT = ((1, 2), (2, 1), (-1, 2), (-2, 1), (1, -2), (2, -1), (-1, -2), (-2, -1))
PIECE_PATHS = {
    'n': (KNIGHT, 1), 'k': (STRAIGHT + DIAGONAL, 1), 'r': (STRAIGHT, 11),
    'b': (DIAGONAL, 7), 'q': (STRAIGHT + DIAGONAL, 11),
}
CASTLES = {
    chess.E1: (('K', chess.G1, chess.H1, chess.F1, (chess.F1, chess.G1)),
               ('Q', chess.C1, chess.A1, chess.D1, (chess.D1, chess.C1, chess.B1))),
    chess.E8: (('k', chess.G8, chess.H8, chess.F8, (chess.F8, chess.G8)),
               ('q', chess.C8, chess.A8, chess.D8, (chess.D8, chess.C8, chess.B8))),
}
ROOK_RIGHTS = {chess.H1: 'K', chess.A1: 'Q', chess.H8: 'k', chess.A8: 'q'}
BITS = chess.BB_SQUARES


def physical(square):
    rank, file = divmod(square, 8)
    return file - (4 if rank >= 4 else 0), rank


def physical_square(x, rank):
    file = x + (4 if rank >= 4 else 0)
    if 0 <= rank < 8 and 0 <= file < 8:
        return rank * 8 + file
    return None


def landing(source_rank, x, rank, rules):
    square = physical_square(x, rank)
    if square is not None:
        return square, None
    if not (-4 <= x < 8 and 0 <= rank < 8):
        return None, None
    if rules == 1:
        if not (source_rank >= 4 and rank == 3 and x < 0
                or source_rank < 4 and rank == 4 and x >= 4):
            return None, None
        exit_x = 3 - x if source_rank >= 4 else x - 8
    else:
        # The twelve column centers run from 0.5 to 11.5. Mirroring
        # through the midpoint maps i to 12 - i without changing the rank.
        exit_x = 3 - x
    entry_file = x + 4 if x < 0 else x
    return physical_square(exit_x, rank), rank * 8 + entry_file


@dataclass(frozen=True, slots=True)
class Move:
    source: int
    target: int
    entry: int | None = None
    promotion: str = ''
    capture: int | None = None
    rook: tuple[int, int] | None = None

    @property
    def key(self):
        target = self.target if self.entry is None else self.entry
        portal = '' if self.entry is None else '~' + chess.square_name(self.target)
        return chess.square_name(self.source) + chess.square_name(target) + self.promotion + portal

    @property
    def label(self):
        return self.key.replace('~', ' → ')


def geometry(rules):
    paths = {}
    attacks = defaultdict(list)
    for source in chess.SQUARES:
        x, rank = physical(source)
        for piece, (directions, distance) in PIECE_PATHS.items():
            routes = []
            for dx, dy in directions:
                blockers = 0
                for step in range(1, distance + 1):
                    tx, ty = x + dx * step, rank + dy * step
                    if not -4 <= tx < 8 or not 0 <= ty < 8:
                        break
                    target, entry = landing(rank, tx, ty, rules)
                    if target is not None:
                        route = (target, entry, blockers)
                        routes.append(route)
                        attacks[target].append((source, piece, None, route[2]))
                        # A gap can be crossed, but a piece on its mirrored square
                        # blocks every farther destination on this ray.
                        if target != source and (entry is None or rules >= 3):
                            blockers |= BITS[target]
            paths[piece, source] = routes
        for white, dy in ((True, 1), (False, -1)):
            routes = []
            for dx in (0, -1, 1):
                target, entry = landing(rank, x + dx, rank + dy, rules)
                if target is not None:
                    routes.append((dx, target, entry))
                    if dx:
                        attacks[target].append((source, 'p', white, 0))
            paths['P' if white else 'p', source] = routes
    return paths, attacks


GEOMETRY = {rules: geometry(rules) for rules in (1, 2, 3)}
PATHS, _ = GEOMETRY[3]

def attack_table():
    tables = {}
    for rules, (_, attacks) in GEOMETRY.items():
        for color in (True, False):
            for target in chess.SQUARES:
                mask, origins = 0, defaultdict(list)
                for source, kind, pawn_color, blockers in attacks[target]:
                    if pawn_color is None or pawn_color == color:
                        mask |= BITS[source]
                        origins[source, kind.upper() if color else kind].append(blockers)
                tables[rules, color, target] = mask, dict(origins)
    return tables


ATTACKS = attack_table()


def capture_table():
    tables = {}
    for rules, (paths, _) in GEOMETRY.items():
        for (kind, source), routes in paths.items():
            if kind in 'pP':
                continue
            targets = defaultdict(list)
            mask = 0
            for target, entry, blockers in routes:
                mask |= BITS[target]
                targets[target].append((entry, blockers))
            tables[rules, kind, source] = mask, dict(targets)
    return tables


CAPTURES = capture_table()


def attacked(pieces, target, by_white, rules, occupied, attackers):
    origins, paths = ATTACKS[rules, by_white, target]
    candidates = origins & attackers
    while candidates:
        bit = candidates & -candidates
        candidates ^= bit
        source = bit.bit_length() - 1
        for blockers in paths.get((source, pieces[source]), ()):
            if not blockers & occupied:
                return True
    return False


@dataclass(frozen=True, slots=True)
class Position:
    pieces: tuple[str, ...]
    turn: bool = chess.WHITE
    rights: str = 'KQkq'
    ep: int | None = None
    halfmoves: int = 0
    rules: int = 3
    colors: tuple[int, int] | None = field(default=None, compare=False, repr=False)
    _hash: int | None = field(default=None, init=False, compare=False, repr=False)

    def __post_init__(self):
        if self.colors is not None:
            return
        colors = [0, 0]
        for square, piece in enumerate(self.pieces):
            if piece:
                colors[piece.isupper()] |= BITS[square]
        object.__setattr__(self, 'colors', tuple(colors))

    def __hash__(self):
        value = self._hash
        if value is None:
            value = hash((self.pieces, self.turn, self.rights, self.ep, self.halfmoves, self.rules))
            object.__setattr__(self, '_hash', value)
        return value

    @classmethod
    def from_fen(cls, fen=chess.STARTING_FEN, *, rules=3):
        board = chess.Board(fen)
        return cls(tuple(board.piece_at(sq).symbol() if board.piece_at(sq) else '' for sq in chess.SQUARES),
                   board.turn, board.castling_xfen().replace('-', ''),
                   board.ep_square if board.has_pseudo_legal_en_passant() else None, board.halfmove_clock, rules)

    def in_check(self):
        return self.is_attacked(self.pieces.index('K' if self.turn else 'k'), not self.turn)

    def is_attacked(self, target, by_white):
        return attacked(self.pieces, target, by_white, self.rules, self.colors[0] | self.colors[1], self.colors[by_white])

    def pseudo_moves(self, tactical=False):
        own, enemy = self.colors[self.turn], self.colors[not self.turn]
        occupied = own | enemy
        enemy_king = 'k' if self.turn else 'K'
        for source in chess.scan_forward(own):
            piece = self.pieces[source]
            kind = piece.lower()
            if kind == 'p':
                yield from self.pawn_moves(source, piece, tactical)
                continue
            if tactical:
                mask, targets = CAPTURES[self.rules, kind, source]
                for target in chess.scan_forward(mask & enemy):
                    if self.pieces[target] != enemy_king:
                        for entry, blockers in targets[target]:
                            if not blockers & occupied:
                                yield Move(source, target, entry, capture=target)
                continue
            for target, entry, blockers in GEOMETRY[self.rules][0][kind, source]:
                bit = BITS[target]
                capture = bool(enemy & bit)
                if (capture and self.pieces[target] == enemy_king
                        or own & bit and not (self.rules >= 2 and entry is not None and target == source)
                        or blockers & occupied):
                    continue
                yield Move(source, target, entry, capture=target if capture else None)
            if kind == 'k' and source in CASTLES and not self.in_check():
                for right, target, rook, through, empties in CASTLES[source]:
                    if (right not in self.rights or self.pieces[rook] != ('R' if self.turn else 'r')
                            or any(self.pieces[sq] for sq in empties)):
                        continue
                    transit = list(self.pieces)
                    transit[source], transit[through] = '', piece
                    if not attacked(transit, through, not self.turn, self.rules,
                                    (occupied ^ BITS[source]) | BITS[through], enemy):
                        yield Move(source, target, rook=(rook, through))

    def pawn_moves(self, source, piece, tactical=False):
        rank = chess.square_rank(source)
        forward = 8 if self.turn else -8
        for dx, target, entry in GEOMETRY[self.rules][0][piece, source]:
            occupant = self.pieces[target]
            capture = None
            if dx == 0:
                if occupant or tactical and chess.square_rank(target) not in (0, 7):
                    continue
                if rank == (1 if self.turn else 6) and not self.pieces[source + forward * 2]:
                    yield Move(source, source + forward * 2)
            elif occupant and occupant.isupper() != self.turn and occupant.lower() != 'k':
                capture = target
            elif (target == self.ep and entry is None and not occupant
                  and chess.square_rank(target) == (5 if self.turn else 2)
                  and self.pieces[target - forward] == ('p' if self.turn else 'P')):
                capture = target - forward
            else:
                continue
            promotions = 'qrbn' if chess.square_rank(target) == (7 if self.turn else 0) else ('',)
            for promotion in promotions:
                yield Move(source, target, entry, promotion, capture)

    def after(self, move):
        pieces = list(self.pieces)
        moving = pieces[move.source]
        pieces[move.source] = ''
        if move.capture is not None:
            pieces[move.capture] = ''
        pieces[move.target] = ((move.promotion.upper() if self.turn else move.promotion)
                               if move.promotion else moving)
        rights = self.rights
        if rights and moving in 'kK':
            for right in ('KQ' if self.turn else 'kq'):
                rights = rights.replace(right, '')
        if rights:
            for square in (move.source, move.capture):
                if square in ROOK_RIGHTS:
                    rights = rights.replace(ROOK_RIGHTS[square], '')
        own = (self.colors[self.turn] ^ BITS[move.source]) | BITS[move.target]
        enemy = self.colors[not self.turn]
        if move.capture is not None:
            enemy ^= BITS[move.capture]
        if move.rook:
            rook, target = move.rook
            pieces[rook], pieces[target] = '', pieces[rook]
            own = (own ^ BITS[rook]) | BITS[target]
        pawn = moving in 'pP'
        ep = (move.source + move.target) // 2 if pawn and abs(move.target - move.source) == 16 else None
        return Position(tuple(pieces), not self.turn, rights, ep,
                        0 if pawn or move.capture is not None else self.halfmoves + 1, self.rules,
                        (enemy, own) if self.turn else (own, enemy))

    def repetition_key(self):
        ep = self.ep if self.ep is not None and any(
            move.capture is not None and move.target == self.ep for move, _ in children(self)
        ) else None
        return self.pieces, self.turn, self.rights, ep


def legal_child(position, move, king):
    child = position.after(move)
    target = move.target if move.source == king else king
    return None if child.is_attacked(target, child.turn) else child


def legal_children(position, tactical=False):
    king = position.pieces.index('K' if position.turn else 'k')
    for move in position.pseudo_moves(tactical):
        child = legal_child(position, move, king)
        if child is not None:
            yield move, child


@lru_cache(maxsize=1024)
def children(position):
    return tuple(legal_children(position))
