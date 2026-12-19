"""Fit Stockfish scores, then fine-tune on positions from exact Earthshift self-play."""

import argparse
import asyncio
import json
import multiprocessing
import random
import tempfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import chess
import chess.engine

from earth_engine import BASE_WEIGHTS, KINDS, MODEL_PATH, POSITIONAL_WEIGHTS, SQUARE_FEATURES, features, search
from earthshift import Position, children

ENDGAMES = ('Q', 'R', 'Rr', 'BB', 'BN', 'PPp', 'Rp', 'RPp', 'BPpp', 'NPPp', 'QQr', 'Qrr', 'NNp')


def fit(rows, prior, randomizer, rate, epochs):
    weights = list(prior)
    for _ in range(epochs):
        randomizer.shuffle(rows)
        for vector, target in rows:
            error = max(-500, min(500, target - sum(a * b for a, b in zip(vector, weights))))
            step = rate / (1 + sum(value * value for value in vector))
            for i, value in enumerate(vector):
                weights[i] += step * (error * value - 0.1 * (weights[i] - prior[i]))
    return tuple(round(value, 3) for value in weights)


def mae(rows, weights):
    return round(sum(abs(target - sum(a * b for a, b in zip(vector, weights)))
                     for vector, target in rows) / len(rows), 2)


def ridge(rows, prior, strength):
    """Fit a robust correction to the prior with separately scaled features."""
    dimensions = len(prior)
    scale = [max(0.1, (sum(vector[i] ** 2 for vector, _ in rows) / len(rows)) ** 0.5)
             for i in range(dimensions)]
    samples = [(tuple(value / divisor for value, divisor in zip(vector, scale)),
                target - sum(a * b for a, b in zip(vector, prior))) for vector, target in rows]
    correction = [0.0] * dimensions
    for _ in range(3):
        matrix = [[0.0] * (dimensions + 1) for _ in range(dimensions)]
        for i in range(dimensions):
            matrix[i][i] = strength * len(samples)
        for vector, target in samples:
            residual = target - sum(a * b for a, b in zip(vector, correction))
            reliability = 160 / max(160, abs(residual))
            for i, current in enumerate(vector):
                if current:
                    weight = reliability * current
                    for j in range(i, dimensions):
                        matrix[i][j] += weight * vector[j]
                    matrix[i][-1] += weight * target
        for i in range(dimensions):
            for j in range(i):
                matrix[i][j] = matrix[j][i]
        for i, row in enumerate(matrix):
            pivot = row[i]
            for j in range(i, dimensions + 1):
                row[j] /= pivot
            for lower in matrix[i + 1:]:
                multiplier = lower[i]
                for j in range(i + 1, dimensions + 1):
                    lower[j] -= multiplier * row[j]
        for i in reversed(range(dimensions)):
            correction[i] = matrix[i][-1] - sum(matrix[i][j] * correction[j] for j in range(i + 1, dimensions))
    return tuple(round(base + delta / divisor, 3) for base, delta, divisor in zip(prior, correction, scale))


def square_rows(rows, weights):
    compiled = []
    for vector, target, pieces in rows:
        counts = Counter()
        for square, piece in enumerate(pieces):
            if piece:
                index, sign = SQUARE_FEATURES[piece, square]
                counts[index] += sign
        compiled.append((tuple((index, count) for index, count in counts.items() if count),
                         target - sum(a * b for a, b in zip(vector, weights))))
    return compiled


def fit_squares(train, validation, weights, randomizer, prior=()):
    rows = square_rows(train, weights)
    calibrate = square_rows(validation, weights)
    zeroes = (0.0,) * (64 * len(KINDS))
    table = list(prior or zeroes)
    candidates = [zeroes, tuple(table)]
    for epoch in range(24):
        randomizer.shuffle(rows)
        for positions, target in rows:
            residual = target - sum(table[index] * count for index, count in positions)
            rate = 0.02 / (1 + len(positions))
            for index, count in positions:
                table[index] += rate * (max(-180, min(180, residual)) * count - 2 * table[index])
        if epoch in (3, 7, 15, 23):
            candidates.append(tuple(round(value, 3) for value in table))

    def error(candidate):
        return sum(abs(target - sum(candidate[index] * count for index, count in positions))
                   for positions, target in calibrate)

    return min(candidates, key=error)


def model_error(rows, weights):
    base = weights[:len(BASE_WEIGHTS)]
    squares = weights[len(BASE_WEIGHTS):]
    if not squares:
        return mae([row[:2] for row in rows], base)
    test = square_rows(rows, base)
    return round(sum(abs(target - sum(squares[index] * count for index, count in positions))
                     for positions, target in test) / len(test), 2)


async def teacher_rows(engine_path, randomizer, count):
    rows = []
    transport, engine = await asyncio.wait_for(chess.engine.popen_uci(engine_path), timeout=15)
    try:
        name = engine.id['name']
        await engine.configure({'Threads': 1, 'Hash': 16})
        while len(rows) < count:
            board = chess.Board()
            for ply in range(90):
                if board.is_game_over() or len(rows) >= count:
                    break
                score = await asyncio.wait_for(engine.analyse(board, chess.engine.Limit(nodes=1800), multipv=3),
                                               timeout=15)
                cp = score[0]['score'].white().score()
                if ply >= 8 and ply % 3 == 2 and cp is not None and abs(cp) <= 1800:
                    rows.append((features(Position.from_fen(board.fen()).pieces, board.turn), cp))
                move = (randomizer.choice(list(board.legal_moves)) if ply < 8 or randomizer.random() < 0.25
                        else randomizer.choice(score)['pv'][0])
                board.push(move)
        await asyncio.wait_for(engine.quit(), timeout=10)
    finally:
        transport.close()
    return rows, name


def endgame(randomizer):
    extras = randomizer.choice(ENDGAMES)
    if randomizer.random() < 0.5:
        extras = extras.swapcase()
    turn = randomizer.choice((False, True))
    while True:
        pieces = [''] * 64
        for square, piece in zip(randomizer.sample(range(64), len(extras) + 2), 'Kk' + extras):
            pieces[square] = piece
        if any(piece in ('P', 'p') for piece in pieces[:8] + pieces[-8:]):
            continue
        pos = Position(tuple(pieces), turn, '')
        if not pos.is_attacked(pieces.index('k' if turn else 'K'), turn) and children(pos):
            return pos


def earth_game(task):
    seed, weights, nodes, max_plies, from_endgame = task
    randomizer = random.Random(seed)
    rows = []
    pos = endgame(randomizer) if from_endgame else Position.from_fen()
    depths = Counter()
    repetitions = Counter({pos.repetition_key(): 1})
    for ply in range(max_plies):
        options = children(pos)
        if not options or pos.halfmoves >= 100 or pos.pieces.count('') == 62 or repetitions[pos.repetition_key()] >= 3:
            break
        if not from_endgame and ply < 4 + seed % 5:
            _, pos = randomizer.choice(options)
            repetitions[pos.repetition_key()] += 1
            continue
        sample = (ply + seed) % (3 if from_endgame else 5) == 0
        depth, ranked = search(pos, seconds=30, node_limit=nodes if sample else 650,
                               max_depth=9 if sample else 4, lines=2 if sample else 3,
                               weights=weights, repetitions=repetitions)
        score = ranked[0][0]
        if sample and depth >= 2 and abs(score) <= 1800:
            rows.append((features(pos.pieces, pos.turn), score * (1 if pos.turn else -1), pos.pieces))
            depths[depth] += 1
            if from_endgame and depth >= 3:
                by_move = dict(options)
                for value, pv in ranked:
                    if abs(value) <= 1800 and score - value <= 400:
                        child = by_move[pv[0]]
                        rows.append((features(child.pieces, child.turn), value * (1 if pos.turn else -1), child.pieces))
        playable = [pv[0] for value, pv in ranked if score - value <= 100]
        picked = randomizer.choice(playable) if randomizer.random() < 0.30 else ranked[0][1][0]
        pos = next(child for move, child in options if move == picked)
        repetitions[pos.repetition_key()] += 1
    return rows, depths


def opening_game(task):
    history, weights, nodes = task
    pos = Position.from_fen()
    for key in history:
        pos = next(child for move, child in children(pos) if move.key == key)
    depth, ranked = search(pos, weights=weights, max_depth=12, node_limit=nodes, seconds=40, lines=3)
    return history, depth, [[score, [move.key for move in pv[:10]]] for score, pv in ranked]


def build_openings(weights, nodes, workers):
    first_moves = [(move.key,) for move, _ in children(Position.from_fen())]
    book = {}
    with ProcessPoolExecutor(max_workers=workers, mp_context=multiprocessing.get_context('spawn')) as pool:
        for history, depth, lines in pool.map(opening_game, ((keys, weights, nodes) for keys in [(), *first_moves])):
            if depth >= 3:
                book[' '.join(history)] = [depth, lines]
        replies = []
        for first in first_moves:
            internal = book.get(first[0])
            if internal:
                replies.extend((*first, chain[0]) for _, chain in internal[1][:2])
        for history, depth, lines in pool.map(opening_game, ((keys, weights, nodes) for keys in replies)):
            if depth >= 3:
                book[' '.join(history)] = [depth, lines]
    print(f'{len(book)} Earthshift openings analyzed', flush=True)
    return book


def write_model(path, model):
    output = tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False)
    temporary = Path(output.name)
    try:
        with output:
            json.dump(model, output, indent=2)
            output.write('\n')
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stockfish', default='/usr/games/stockfish')
    parser.add_argument('--samples', type=int, default=700)
    parser.add_argument('--earth-games', type=int, default=80)
    parser.add_argument('--earth-nodes', type=int, default=3000)
    parser.add_argument('--max-plies', type=int, default=120)
    parser.add_argument('--seed', type=int, default=20261218)
    parser.add_argument('--endgame-every', type=int, default=0, help='Start every Nth game from a varied legal endgame.')
    parser.add_argument('--learn-squares', action='store_true', help='Fit a regularized piece-square correction.')
    parser.add_argument('--compact', action='store_true', help='Fit the evaluator without runtime interaction terms.')
    parser.add_argument('--book-only', action='store_true', help='Add precomputed openings to the prior model.')
    parser.add_argument('--opening-nodes', type=int, default=70000)
    parser.add_argument('--prior', type=Path, help='Start with a previously trained Earthshift model.')
    parser.add_argument('--workers', type=int, default=4)
    parser.add_argument('--output', type=Path, default=MODEL_PATH)
    args = parser.parse_args()
    randomizer = random.Random(args.seed)
    if args.book_only:
        if not args.prior:
            parser.error('--book-only requires --prior')
        model = json.loads(args.prior.read_text())
        model['opening_nodes'] = args.opening_nodes
        model['opening_book'] = build_openings(tuple(model['weights']), args.opening_nodes, args.workers)
        write_model(args.output, model)
        return
    if args.earth_games < 5 or args.earth_nodes < 100 or args.workers < 1:
        parser.error('Training requires at least five games, 100 search nodes and one worker.')
    prior_games = 0
    if args.prior:
        source = json.loads(args.prior.read_text())
        prior = tuple(source['weights'])
        engine_name, teacher_samples = source['teacher'], source['teacher_samples']
        prior_games = source.get('earth_prior_games', 0) + source.get('earth_self_play_games', 0)
    else:
        teacher, engine_name = asyncio.run(teacher_rows(args.stockfish, randomizer, args.samples))
        randomizer.shuffle(teacher)
        teacher_samples = len(teacher)
        prior = fit(teacher[:teacher_samples * 4 // 5], BASE_WEIGHTS, randomizer, 0.009, 38)
        print(f'{teacher_samples} Stockfish samples generated', flush=True)
    prior = tuple(prior)
    count = len(POSITIONAL_WEIGHTS) if args.compact else len(BASE_WEIGHTS)
    initial = (prior + BASE_WEIGHTS[len(prior):])[:count]
    tasks = [(args.seed + index, prior, args.earth_nodes, args.max_plies,
              bool(args.endgame_every and index % args.endgame_every == 0)) for index in range(args.earth_games)]
    earth, validation, holdout = [], [], []
    depth_counts = Counter()
    splits = (earth, earth, earth, validation, holdout)
    with ProcessPoolExecutor(max_workers=args.workers, mp_context=multiprocessing.get_context('spawn')) as pool:
        for index, (rows, depths) in enumerate(pool.map(earth_game, tasks)):
            splits[index % 5].extend(rows)
            depth_counts.update(depths)
            if (index + 1) % 10 == 0:
                print(f'{index + 1} Earthshift games completed', flush=True)
    if not all((earth, validation, holdout)):
        parser.error('Self-play returned too few scored positions for training and held-out evaluation.')
    train_rows = [(vector[:count], target) for vector, target, _ in earth]
    calibration_rows = [row[:2] for row in validation]
    fitted = fit(train_rows, initial, randomizer, 0.004, 24)
    # Calibration games select the amount of fine-tuning. The reported games
    # below are held out from both calibration and weight updates.
    candidates = [tuple(round(start + fraction * (learned - start), 3)
                        for start, learned in zip(initial, fitted))
                  for fraction in (0.25, 0.5, 0.75, 1)]
    candidates.extend(ridge(train_rows, initial, regularization) for regularization in (0.08, 0.25, 0.70))
    weights = min(candidates, key=lambda candidate: mae(calibration_rows, candidate))
    squares = (fit_squares(earth, validation, weights, randomizer, prior[len(BASE_WEIGHTS):])
               if args.learn_squares else ())
    if any(squares):
        weights = (*weights, *((0,) * (len(BASE_WEIGHTS) - count)), *squares)
    model = {
        'teacher': engine_name, 'teacher_samples': teacher_samples,
        'earth_prior_games': prior_games,
        'earth_self_play_games': args.earth_games, 'earth_training_samples': len(earth),
        'earth_calibration_samples': len(validation), 'earth_holdout_samples': len(holdout),
        'earth_teacher_nodes': args.earth_nodes,
        'earth_holdout_mae_cp': {'prior': model_error(holdout, prior), 'trained': model_error(holdout, weights)},
        'earth_teacher_depths': dict(sorted(depth_counts.items())),
        'earth_seed': args.seed, 'earth_max_plies': args.max_plies,
        'earth_endgame_starts': sum(task[-1] for task in tasks),
        'earth_compact': args.compact,
        'weights': weights,
    }
    write_model(args.output, model)
    print(json.dumps(model, indent=2))


if __name__ == '__main__':
    main()
