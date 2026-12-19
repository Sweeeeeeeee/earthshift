#pragma once

#include "board.hpp"
#include <chrono>
#include <span>
#include <vector>

namespace earthshift {

inline constexpr int mate = 30000;
inline constexpr int maxPly = 127;
inline constexpr int mateThreshold = mate - maxPly;

struct SearchResult {
    uint64_t nodes;
    int score, depth, length;
    uint32_t moves[128];
};

struct TableEntry {
    uint64_t key = 0;
    uint32_t move = 0;
    int16_t score = 0;
    int8_t depth = -128;
    int8_t bound = 0;
};

enum Bound { upper, exact, lower };
struct Timeout {};

class Search {
    using Clock = std::chrono::steady_clock;
    std::vector<TableEntry> table;
    const std::span<const uint64_t> gameHistory;
    std::array<uint64_t, maxPly + 1> path{};
    uint32_t killers[maxPly + 1][2]{};
    int history[2][13][64]{};
    const unsigned rootSide;
    const int contempt;
    const uint64_t nodeLimit;
    const Clock::time_point deadline;
    uint64_t nodes = 0;

    void tick() {
        ++nodes;
        if ((nodeLimit && nodes >= nodeLimit) || (!(nodes & 255) && Clock::now() >= deadline)) throw Timeout{};
    }

    int drawn(unsigned turn) const { return turn == rootSide ? -contempt : contempt; }

    int countVisits(uint64_t key, int ply, int halfmoves) const {
        if (!halfmoves) return 0;
        int result = 0;
        for (int previous = ply - 1; previous >= std::max(1, ply - halfmoves); --previous)
            result += path[previous] == key;
        if (halfmoves >= ply) {
            for (auto played : gameHistory) result += played == key;
        }
        return result;
    }

    static uint64_t tableKey(const Position &pos) { return pos.hash ^ randomKey(1000 + pos.halfmoves / 4); }
    TableEntry &slot(uint64_t key) { return table[key & (table.size() - 1)]; }

    static int fromStored(int score, int ply) {
        if (score >= mateThreshold) return score - ply;
        if (score <= -mateThreshold) return score + ply;
        return score;
    }

    void save(uint64_t key, int depth, int bound, int score, int ply, uint32_t move) {
        auto &entry = slot(key);
        if (entry.key == key && depth < entry.depth && bound != exact) return;
        if (score >= mateThreshold) score += ply;
        else if (score <= -mateThreshold) score -= ply;
        entry = {key, move, static_cast<int16_t>(score), static_cast<int8_t>(depth), static_cast<int8_t>(bound)};
    }

    int priority(const Position &pos, const Move &move, uint32_t hint, int ply) const {
        const uint32_t encoded = move.key();
        if (encoded == hint) return 2'000'000;
        if (!move.quiet()) {
            const int victim = move.capture == none ? 0 : pieceValue[pieceKind[pos.board[move.capture]]];
            const int attacker = pieceValue[pieceKind[pos.board[move.from]]];
            return 500'000 + 16 * (victim + pieceValue[move.promotion]) - attacker;
        }
        if (encoded == killers[ply][0]) return 400'000;
        if (encoded == killers[ply][1]) return 390'000;
        const int before = squareTerms[pos.board[move.from] * 64 + move.from].base;
        const int after = squareTerms[pos.board[move.from] * 64 + move.to].base;
        const int improvement = (after - before) / 256 * (pos.turn == white ? 1 : -1);
        return history[pos.turn][pos.board[move.from]][move.to] + improvement - (move.from == move.to) * 70;
    }

    struct Ordered {
        Moves moves;
        std::array<int, 512> values;
        Ordered(const Search &search, const Position &pos, bool tactical, uint32_t hint, int ply)
            : moves(generate(pos, tactical)) {
            for (int index = 0; index < moves.count; ++index)
                values[index] = search.priority(pos, moves.values[index], hint, ply);
        }
        Move next(int index) {
            int best = index;
            for (int scan = index + 1; scan < moves.count; ++scan) {
                if (values[scan] > values[best]) best = scan;
            }
            std::swap(values[best], values[index]);
            std::swap(moves.values[best], moves.values[index]);
            return moves.values[index];
        }
    };

    int quiesce(const Position &pos, int alpha, int beta, int ply, int remaining) {
        tick();
        if (ply >= maxPly) return evaluate(pos);
        const int kingFrom = pos.kingSquare(pos.turn);
        const bool check = attacked(pos, kingFrom, pos.turn ^ 1);
        if (pos.halfmoves >= 100 || popCount(pos.occupied()) == 2)
            return check && !anyLegal(pos) ? -mate + ply : drawn(pos.turn);
        path[ply] = repetitionHash(pos);
        const int visits = countVisits(path[ply], ply, pos.halfmoves);
        if (visits >= 2) return drawn(pos.turn);
        const uint64_t key = tableKey(pos);
        const auto tt = slot(key);
        if (!visits && tt.key == key && tt.depth >= 0) {
            const int score = fromStored(tt.score, ply);
            if (tt.bound == exact || (tt.bound == upper && score <= alpha)
                || (tt.bound == lower && score >= beta)) return score;
        }
        const int original = alpha;
        int best = check ? -mate + ply : evaluate(pos);
        if (!check) {
            if (remaining <= 0 || best >= beta) return anyLegal(pos) ? best : drawn(pos.turn);
            alpha = std::max(alpha, best);
        }
        Ordered options(*this, pos, !check, tt.key == key ? tt.move : 0, ply);
        Position child;
        int legal = 0;
        uint32_t bestMove = 0;
        for (int index = 0; index < options.moves.count; ++index) {
            const auto move = options.next(index);
            if (!legalChild(pos, move, child, kingFrom)) continue;
            ++legal;
            if (remaining < -4) return evaluate(pos);
            if (!check && !move.promotion && move.capture != none && move.entry == none
                && best + pieceValue[pieceKind[pos.board[move.capture]]] + 300 < alpha
                && pos.phase > 6 && !inCheck(child, child.turn)) continue;
            const int score = -quiesce(child, -beta, -alpha, ply + 1, remaining - 1);
            if (score > best) {
                best = score;
                bestMove = move.key();
            }
            alpha = std::max(alpha, score);
            if (alpha >= beta) break;
        }
        if (!legal) {
            if (check) return -mate + ply;
            if (!anyLegal(pos)) return drawn(pos.turn);
        }
        if (!visits && remaining >= 8) save(key, 0, best >= beta ? lower : best <= original ? upper : exact,
                                            best, ply, bestMove);
        return best;
    }

    int negamax(const Position &pos, int depth, int alpha, int beta, int ply, bool allowNull = true) {
        if (depth <= 0) return quiesce(pos, alpha, beta, ply, 8);
        tick();
        if (ply >= maxPly) return evaluate(pos);
        const int kingFrom = pos.kingSquare(pos.turn);
        const bool check = attacked(pos, kingFrom, pos.turn ^ 1);
        if (pos.halfmoves >= 100 || popCount(pos.occupied()) == 2)
            return check && !anyLegal(pos) ? -mate + ply : drawn(pos.turn);
        path[ply] = repetitionHash(pos);
        const int visits = countVisits(path[ply], ply, pos.halfmoves);
        if (visits >= 2) return drawn(pos.turn);
        alpha = std::max(alpha, -mate + ply);
        beta = std::min(beta, mate - ply - 1);
        if (alpha >= beta) return alpha;
        const bool pv = beta - alpha > 1;
        if (check && depth <= 3 && ply <= 10) ++depth;
        const uint64_t key = tableKey(pos);
        const auto tt = slot(key);
        if (!pv && !visits && tt.key == key && tt.depth >= depth) {
            const int score = fromStored(tt.score, ply);
            if (tt.bound == exact || (tt.bound == upper && score <= alpha)
                || (tt.bound == lower && score >= beta)) return score;
        }
        const int original = alpha;
        const bool normalWindow = alpha > -mateThreshold && beta < mateThreshold;
        if (!check && !pv && normalWindow && pos.phase >= 5 && pos.halfmoves < 92) {
            const int staticScore = evaluate(pos);
            if (depth <= 5 && staticScore - 105 * depth >= beta && anyLegal(pos)) return staticScore;
            const auto nonPawns = pos.sides[pos.turn] & ~pos.pieces[pieceCode(pawn, pos.turn)];
            if (allowNull && depth >= 3 && popCount(nonPawns) >= 3 && staticScore >= beta + 32) {
                const int reduction = 2 + depth / 5 + std::min((staticScore - beta) / 240, 2);
                const int score = -negamax(pos.passTurn(), depth - 1 - reduction, -beta, -beta + 1,
                                           ply + 1, false);
                if (score >= beta && score < mateThreshold && anyLegal(pos)) return score;
            }
        }
        const uint32_t hint = tt.key == key ? tt.move : 0;
        Ordered options(*this, pos, false, hint, ply);
        Position child;
        int legal = 0, best = -mate + ply;
        uint32_t bestMove = 0;
        for (int index = 0; index < options.moves.count; ++index) {
            const auto move = options.next(index);
            if (!legalChild(pos, move, child, kingFrom)) continue;
            ++legal;
            const auto encoded = move.key();
            const bool quiet = move.quiet();
            int score;
            if (legal == 1) {
                score = -negamax(child, depth - 1, -beta, -alpha, ply + 1);
            } else {
                int reduced = 0;
                if (!check && normalWindow && depth >= 3 && legal >= (pv ? 5 : 3) && quiet
                    && encoded != hint && encoded != killers[ply][0] && encoded != killers[ply][1]
                    && !inCheck(child, child.turn)) {
                    reduced = 1 + (legal >= 10) + (depth >= 7) + (!pv && legal >= 6);
                    const bool pawnMove = pieceKind[pos.board[move.from]] == pawn;
                    if (move.entry != none || pawnMove) --reduced;
                    if (pv && (pawnMove || move.to / 8 == 3 || move.to / 8 == 4)) --reduced;
                    if (history[pos.turn][pos.board[move.from]][move.to] > 600) --reduced;
                    reduced = std::clamp(reduced, 0, depth - 2);
                }
                score = -negamax(child, depth - 1 - reduced, -alpha - 1, -alpha, ply + 1);
                if (reduced && score > alpha)
                    score = -negamax(child, depth - 1, -alpha - 1, -alpha, ply + 1);
                if (score > alpha && score < beta)
                    score = -negamax(child, depth - 1, -beta, -alpha, ply + 1);
            }
            if (score > best) {
                best = score;
                bestMove = encoded;
            }
            alpha = std::max(alpha, score);
            if (alpha >= beta) {
                if (quiet) {
                    if (killers[ply][0] != encoded) {
                        killers[ply][1] = killers[ply][0];
                        killers[ply][0] = encoded;
                    }
                    int &value = history[pos.turn][pos.board[move.from]][move.to];
                    value += std::min(400, depth * depth * 12) * (12000 - value) / 12000;
                }
                break;
            }
        }
        if (!legal) return check ? -mate + ply : drawn(pos.turn);
        if (!visits) save(key, depth, best >= beta ? lower : best <= original ? upper : exact, best, ply, bestMove);
        return best;
    }

    void line(const Position &root, Move best, int depth, SearchResult &result) {
        auto pos = root.after(best);
        result.moves[0] = best.key();
        result.length = 1;
        const int length = std::min(depth + 6, 40);
        while (result.length < length) {
            const auto key = tableKey(pos);
            const auto entry = slot(key);
            if (entry.key != key || !entry.move || pos.halfmoves >= 100) break;
            const auto choices = generate(pos);
            const int kingFrom = pos.kingSquare(pos.turn);
            Position child;
            bool matched = false;
            for (const auto &move : choices) {
                if (move.key() != entry.move || !legalChild(pos, move, child, kingFrom)) continue;
                result.moves[result.length++] = move.key();
                pos = child;
                matched = true;
                break;
            }
            if (!matched) break;
        }
    }

public:
    Search(unsigned side, std::span<const uint64_t> played, double seconds, uint64_t limit, int drawPenalty)
        : table(seconds <= 0.08 ? 1 << 16 : seconds <= 0.45 ? 1 << 17 : 1 << 18),
          gameHistory(played), rootSide(side), contempt(drawPenalty), nodeLimit(limit),
          deadline(Clock::now() + std::chrono::duration_cast<Clock::duration>(std::chrono::duration<double>(seconds))) {}

    void run(const Position &pos, int maxDepth, SearchResult &result, std::span<const uint32_t> excluded = {}) {
        struct Root { Move move; Position child; int score; };
        std::vector<Root> roots;
        const int kingFrom = pos.kingSquare(pos.turn);
        Position child;
        for (const auto &move : generate(pos)) {
            if (std::find(excluded.begin(), excluded.end(), move.key()) != excluded.end()) continue;
            if (legalChild(pos, move, child, kingFrom)) roots.push_back({move, child, -evaluate(child)});
        }
        result = {};
        if (roots.empty()) {
            result.score = inCheck(pos, pos.turn) ? -mate : drawn(pos.turn);
            return;
        }
        std::stable_sort(roots.begin(), roots.end(), [](const Root &a, const Root &b) { return a.score > b.score; });
        result.score = roots[0].score;
        line(pos, roots[0].move, 0, result);
        if (roots.size() == 1 && !nodeLimit) {
            return;
        }
        for (int depth = 1; depth <= maxDepth; ++depth) {
            int alpha = -mate;
            int evaluated = 0;
            try {
                for (auto &candidate : roots) {
                    int local = alpha;
                    if (evaluated) {
                        candidate.score = -negamax(candidate.child, depth - 1, -local - 1, -local, 1);
                        if (candidate.score > local)
                            candidate.score = -negamax(candidate.child, depth - 1, -mate, -local, 1);
                    } else {
                        candidate.score = -negamax(candidate.child, depth - 1, -mate, mate, 1);
                    }
                    if (candidate.score > alpha) {
                        alpha = candidate.score;
                        result.score = alpha;
                        line(pos, candidate.move, depth, result);
                    }
                    ++evaluated;
                }
            } catch (const Timeout &) {
                break;
            }
            result.depth = depth;
            std::stable_sort(roots.begin(), roots.end(), [](const Root &a, const Root &b) { return a.score > b.score; });
            if (std::abs(result.score) >= mateThreshold || Clock::now() >= deadline) break;
        }
        result.nodes = nodes;
    }
};

} // namespace earthshift
