"""Translate the deployed Earthshift rule tables into C++ constants."""

from collections import defaultdict
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import earth_engine as evaluation
from earthshift import ATTACKS, PATHS, CASTLES, ROOK_RIGHTS

SYMBOLS = ' pnbrqkPNBRQK'
NONE = 64


def write_tables(filename):
    out = filename.open('w')

    def emit(type_name, name, rows, shape=None):
        def render(row):
            if isinstance(row, (tuple, list)):
                return '{' + ', '.join(map(render, row)) + '}'
            return str(row)
        suffix = shape or f'[{len(rows)}]'
        print(f'inline constexpr {type_name} {name}{suffix} = {{', file=out)
        for row in rows:
            print('    ' + render(row) + ',', file=out)
        print('};\n', file=out)

    def mask(value):
        return f'0x{value:016x}ULL'

    def pack(groups):
        offsets, all_rows = [], []
        for group in groups:
            offsets.append((len(all_rows), len(group)))
            all_rows.extend(group)
        return offsets, all_rows

    def entry(square):
        return NONE if square is None else square

    print('// Generated from Earthshift rules and evaluation.\n#pragma once\n', file=out)
    ordinary = [PATHS[kind, source] for kind in 'nbrqk' for source in range(64)]
    groups, all_paths = pack([[(mask(blockers), to, entry(portal)) for to, portal, blockers in routes]
                              for routes in ordinary])
    emit('Range', 'pieceRanges', groups)
    emit('Route', 'pieceRoutes', all_paths)

    capture_groups = []
    capture_masks = []
    for routes in ordinary:
        targets = defaultdict(list)
        for to, portal, blockers in routes:
            targets[to].append((mask(blockers), to, entry(portal)))
        capture_masks.append(mask(sum(1 << square for square in targets)))
        capture_groups.extend(targets.get(square, []) for square in range(64))
    groups, all_routes = pack(capture_groups)
    emit('uint64_t', 'captureMasks', capture_masks)
    emit('Range', 'captureRanges', groups)
    emit('Route', 'captureRoutes', all_routes)

    pawn_groups, all_pawn_routes = pack([[(dx, to, entry(portal)) for dx, to, portal in PATHS[kind, source]]
                                         for kind in 'pP' for source in range(64)])
    emit('Range', 'pawnRanges', pawn_groups)
    emit('PawnRoute', 'pawnRoutes', all_pawn_routes)
    attack_groups, attack_origins = [], []
    for color in (False, True):
        for target in range(64):
            origins, paths = ATTACKS[3, color, target]
            attack_origins.append(mask(origins))
            by_origin = [defaultdict(int) for _ in range(64)]
            for (source, symbol), options in paths.items():
                bit = 1 << ((SYMBOLS.index(symbol) - 1) % 6)
                for blockers in options:
                    by_origin[source][blockers] |= bit
            attack_groups.extend([(mask(blockers), kinds) for blockers, kinds in routes.items()]
                                 for routes in by_origin)
    groups, all_attacks = pack(attack_groups)
    emit('uint64_t', 'attackOrigins', attack_origins)
    emit('Range', 'attackRanges', groups)
    emit('Attack', 'attackRoutes', all_attacks)

    rights = 'KQkq'
    emit('Castle', 'castles', [(mask(sum(1 << square for square in empty)), 1 << rights.index(right),
                               source, target, rook, through) for source, routes in CASTLES.items()
                              for right, target, rook, through, empty in routes])
    emit('uint8_t', 'rookRights', [1 << rights.index(ROOK_RIGHTS[square]) if square in ROOK_RIGHTS else 0
                                   for square in range(64)])

    weights = evaluation.weights_from_disk()
    terms = []
    for piece in SYMBOLS:
        for square in range(64):
            if not piece.strip():
                terms.append((0, 0, 0))
                continue
            vector = evaluation.FEATURES[piece, square]
            shelter = vector[8] * weights[8]
            endgame = vector[13] * weights[13]
            index, sign = evaluation.SQUARE_FEATURES[piece, square]
            base = sum(a * b for a, b in zip(vector, weights)) - shelter
            base += sign * weights[len(evaluation.BASE_WEIGHTS) + index]
            terms.append((round(base * 256), round((shelter - endgame) * 256), evaluation.PHASE[piece]))
    emit('SquareTerms', 'squareTerms', terms)
    emit('int', 'contextWeights', [round(weight * 256) for weight in weights[15:25]])
    print(f'inline constexpr int tempo = {round(weights[14])};\n', file=out)
    for name, table in [('pawnForward', evaluation.FORWARD), ('pawnSupport', evaluation.SUPPORT),
                        ('pawnBlockers', evaluation.BLOCKING_PAWNS)]:
        emit('uint64_t', name, [mask(table[kind, square]) for kind in 'pP' for square in range(64)])
    emit('uint64_t', 'rookFiles', list(map(mask, evaluation.ROOK_FILES)))
    emit('uint64_t', 'kingArea', list(map(mask, evaluation.KING_AREA)))
    emit('uint8_t', 'kingDegree', list(evaluation.KING_DEGREE))
    emit('uint8_t', 'kingDistance', evaluation.KING_DISTANCE, '[64][64]')
    out.close()
    filename.write_text(filename.read_text().rstrip() + "\n")


if __name__ == '__main__':
    write_tables(Path(__file__).with_name('tables.hpp'))
