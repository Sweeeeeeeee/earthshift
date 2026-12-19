#pragma once

#include <algorithm>
#include <array>
#include <cstdint>

namespace earthshift {

constexpr int none = 64;
constexpr unsigned black = 0;
constexpr unsigned white = 1;
constexpr int pawn = 1, knight = 2, bishop = 3, rook = 4, queen = 5, king = 6;

struct Range { uint16_t start; uint8_t size; };
struct Route { uint64_t blockers; uint8_t to; uint8_t entry; };
struct PawnRoute { int8_t fileStep; uint8_t to; uint8_t entry; };
struct Attack { uint64_t blockers; uint8_t kinds; };
struct Castle { uint64_t empty; uint8_t right, from, to, rookFrom, through; };
struct SquareTerms { int base, taper, phase; };

#include "tables.hpp"

inline constexpr int pieceValue[] = {0, 100, 320, 330, 500, 930, 30000};
inline constexpr int pieceKind[] = {0, 1, 2, 3, 4, 5, 6, 1, 2, 3, 4, 5, 6};
inline constexpr uint64_t bit(int square) { return uint64_t{1} << square; }
inline constexpr int pieceCode(int kind, int side) { return kind + 6 * side; }
inline int popCount(uint64_t value) { return __builtin_popcountll(value); }
inline int first(uint64_t value) { return __builtin_ctzll(value); }
inline int takeFirst(uint64_t &value) {
    const int square = first(value);
    value &= value - 1;
    return square;
}

inline constexpr uint64_t randomKey(uint64_t value) {
    value = (value ^ (value >> 30)) * 0xbf58476d1ce4e5b9ULL;
    value = (value ^ (value >> 27)) * 0x94d049bb133111ebULL;
    return value ^ (value >> 31);
}
inline constexpr uint64_t zPiece(int piece, int square) { return randomKey(piece * 64 + square + 1); }
inline constexpr uint64_t zRights(unsigned rights) { return randomKey(900 + rights); }
inline constexpr uint64_t zTurn = randomKey(920);
inline constexpr uint64_t zEp(int square) { return square == none ? 0 : randomKey(921 + square); }

struct Move {
    uint8_t from, to, entry, promotion, capture, rookFrom;
    uint32_t key() const { return from | (to << 6) | (entry << 12) | (promotion << 19); }
    bool quiet() const { return capture == none && promotion == 0; }
};

struct Moves {
    std::array<Move, 512> values;
    int count = 0;
    void add(int from, int to, int entry = none, int promotion = 0,
             int capture = none, int rookFrom = none) {
        values[count++] = {static_cast<uint8_t>(from), static_cast<uint8_t>(to),
                           static_cast<uint8_t>(entry), static_cast<uint8_t>(promotion),
                           static_cast<uint8_t>(capture), static_cast<uint8_t>(rookFrom)};
    }
    const Move *begin() const { return values.data(); }
    const Move *end() const { return values.data() + count; }
};

struct Position {
    uint64_t pieces[13]{};
    uint64_t sides[2]{};
    uint64_t hash = 0;
    uint8_t board[64]{};
    int base = 0, taper = 0, phase = 0;
    unsigned turn = white, rights = 0;
    int ep = none, halfmoves = 0;

    uint64_t occupied() const { return sides[0] | sides[1]; }
    int kingSquare(unsigned side) const { return first(pieces[pieceCode(king, side)]); }

    template<int sign> void change(int square, int code) {
        board[square] = sign > 0 ? code : 0;
        sides[code > 6] ^= bit(square);
        pieces[code] ^= bit(square);
        hash ^= zPiece(code, square);
        const auto &terms = squareTerms[code * 64 + square];
        base += sign * terms.base;
        taper += sign * terms.taper;
        phase += sign * terms.phase;
    }

    void put(int square, int code) { change<1>(square, code); }
    void take(int square, int code) { change<-1>(square, code); }

    static Position from(const uint8_t *input, unsigned side, unsigned castling, int epSquare, int half) {
        Position pos;
        pos.turn = side;
        pos.rights = castling;
        pos.ep = epSquare;
        pos.halfmoves = half;
        pos.hash = (side == white ? zTurn : 0) ^ zRights(castling) ^ zEp(epSquare);
        for (int square = 0; square < 64; ++square) {
            if (input[square]) pos.put(square, input[square]);
        }
        return pos;
    }

    Position after(const Move &move) const {
        Position child = *this;
        const int moving = board[move.from];
        child.take(move.from, moving);
        if (move.capture != none) child.take(move.capture, board[move.capture]);
        child.put(move.to, move.promotion ? pieceCode(move.promotion, turn) : moving);
        if (move.rookFrom != none) {
            const int rookTo = (move.from + move.to) / 2;
            const int rookCode = pieceCode(rook, turn);
            child.take(move.rookFrom, rookCode);
            child.put(rookTo, rookCode);
        }
        unsigned removed = rookRights[move.from];
        if (move.capture != none) removed |= rookRights[move.capture];
        if (pieceKind[moving] == king) removed |= turn == white ? 3 : 12;
        child.rights &= ~removed;
        const bool pawnMove = pieceKind[moving] == pawn;
        child.ep = pawnMove && std::abs(int(move.to) - move.from) == 16 ? (move.from + move.to) / 2 : none;
        child.halfmoves = pawnMove || move.capture != none ? 0 : halfmoves + 1;
        child.turn ^= 1;
        child.hash ^= zTurn ^ zRights(rights) ^ zRights(child.rights) ^ zEp(ep) ^ zEp(child.ep);
        return child;
    }

    Position passTurn() const {
        Position passed = *this;
        passed.turn ^= 1;
        passed.ep = none;
        passed.hash ^= zTurn ^ zEp(ep);
        return passed;
    }
};

inline bool attacked(const Position &pos, int target, unsigned bySide) {
    const int key = bySide * 64 + target;
    const auto occupied = pos.occupied();
    auto attackers = attackOrigins[key] & pos.sides[bySide];
    while (attackers) {
        const int source = takeFirst(attackers);
        const int kind = 1 << (pieceKind[pos.board[source]] - 1);
        const auto [start, count] = attackRanges[key * 64 + source];
        for (int index = start; index < start + count; ++index) {
            const auto &attack = attackRoutes[index];
            if (attack.kinds & kind && !(attack.blockers & occupied)) return true;
        }
    }
    return false;
}

inline bool inCheck(const Position &pos, unsigned side) {
    return attacked(pos, pos.kingSquare(side), side ^ 1);
}

inline bool legalChild(const Position &pos, const Move &move, Position &child, int kingFrom) {
    child = pos.after(move);
    return !attacked(child, kingFrom == move.from ? move.to : kingFrom, child.turn);
}

inline void generatePawn(const Position &pos, int source, bool tactical, Moves &moves) {
    const unsigned side = pos.turn;
    const auto [start, count] = pawnRanges[side * 64 + source];
    const int direction = side == white ? 8 : -8;
    const int startRank = side == white ? 1 : 6;
    const int promotionRank = side == white ? 7 : 0;
    const int epRank = side == white ? 5 : 2;
    const int enemyPawn = pieceCode(pawn, side ^ 1);
    const int enemyKing = pieceCode(king, side ^ 1);
    for (int index = start; index < start + count; ++index) {
        const auto [diagonal, to, entry] = pawnRoutes[index];
        const auto occupant = pos.board[to];
        const bool promotes = to / 8 == promotionRank;
        int capture = none;
        if (!diagonal) {
            if (occupant || (tactical && !promotes)) continue;
            if (source / 8 == startRank && !pos.board[source + 2 * direction])
                moves.add(source, source + 2 * direction);
        } else if (occupant && occupant != enemyKing && static_cast<unsigned>(occupant > 6) != side) {
            capture = to;
        } else if (to == pos.ep && entry == none && !occupant && to / 8 == epRank
                   && pos.board[to - direction] == enemyPawn) {
            capture = to - direction;
        } else continue;
        if (promotes) {
            for (int kind = queen; kind >= knight; --kind) moves.add(source, to, entry, kind, capture);
        } else moves.add(source, to, entry, 0, capture);
    }
}

inline void generateCastles(const Position &pos, int source, Moves &moves) {
    if (!pos.rights || (source != 4 && source != 60)) return;
    const auto occupied = pos.occupied();
    for (const auto &castle : castles) {
        if (castle.from != source || !(castle.right & pos.rights) || (castle.empty & occupied)
            || pos.board[castle.rookFrom] != pieceCode(rook, pos.turn)) continue;
        if (inCheck(pos, pos.turn)) return;
        Position transit = pos;
        const int moving = transit.board[source];
        transit.take(source, moving);
        transit.put(castle.through, moving);
        if (!attacked(transit, castle.through, pos.turn ^ 1))
            moves.add(source, castle.to, none, 0, none, castle.rookFrom);
    }
}

inline Moves generate(const Position &pos, bool tactical = false) {
    Moves moves;
    auto own = pos.sides[pos.turn];
    const auto enemy = pos.sides[pos.turn ^ 1];
    const auto occupied = own | enemy;
    const int enemyKing = pos.kingSquare(pos.turn ^ 1);
    while (own) {
        const int source = takeFirst(own);
        const int kind = pieceKind[pos.board[source]];
        if (kind == pawn) {
            generatePawn(pos, source, tactical, moves);
            continue;
        }
        const int key = (kind - knight) * 64 + source;
        if (tactical) {
            auto candidates = captureMasks[key] & enemy & ~bit(enemyKing);
            while (candidates) {
                const int target = takeFirst(candidates);
                const auto [start, count] = captureRanges[key * 64 + target];
                for (int index = start; index < start + count; ++index) {
                    const auto &route = captureRoutes[index];
                    if (!(route.blockers & occupied)) moves.add(source, target, route.entry, 0, target);
                }
            }
        } else {
            const auto [start, count] = pieceRanges[key];
            for (int index = start; index < start + count; ++index) {
                const auto &[blockers, target, entry] = pieceRoutes[index];
                if (target == enemyKing || (blockers & occupied)) continue;
                const bool capture = enemy & bit(target);
                if (pos.board[target] && !capture && !(entry != none && source == target)) continue;
                moves.add(source, target, entry, 0, capture ? target : none);
            }
            if (kind == king) generateCastles(pos, source, moves);
        }
    }
    return moves;
}

inline bool anyLegal(const Position &pos) {
    const int kingFrom = pos.kingSquare(pos.turn);
    Position child;
    for (const auto &move : generate(pos)) {
        if (legalChild(pos, move, child, kingFrom)) return true;
    }
    return false;
}

inline uint64_t repetitionHash(const Position &pos) {
    if (pos.ep == none) return pos.hash;
    auto pawns = pos.pieces[pieceCode(pawn, pos.turn)];
    const int kingFrom = pos.kingSquare(pos.turn);
    Position child;
    while (pawns) {
        Moves moves;
        generatePawn(pos, takeFirst(pawns), true, moves);
        for (const auto &move : moves) {
            if (move.to == pos.ep && move.capture != none && legalChild(pos, move, child, kingFrom)) return pos.hash;
        }
    }
    return pos.hash ^ zEp(pos.ep);
}

inline int evaluate(const Position &pos) {
    const auto wp = pos.pieces[pieceCode(pawn, white)], bp = pos.pieces[pieceCode(pawn, black)];
    const int wk = pos.kingSquare(white), bk = pos.kingSquare(black);
    const int phase = std::min(pos.phase, 24);
    int mg = pos.base + pos.taper * phase / 24;
    int passed = 0, supported = 0, doubled = 0, opened = 0, halfopen = 0, pawnRun = 0;
    for (int side : {black, white}) {
        const int sign = side == white ? 1 : -1;
        const uint64_t own = side == white ? wp : bp;
        const uint64_t enemy = side == white ? bp : wp;
        auto pawns = own;
        while (pawns) {
            const int square = takeFirst(pawns), index = side * 64 + square;
            const int advance = side == white ? square / 8 : 7 - square / 8;
            if (!(pawnBlockers[index] & enemy)) {
                passed += sign * (5 + advance);
                if (phase <= 14 && advance >= 3) {
                    const auto [start, count] = pawnRanges[index];
                    for (int path = start; path < start + count; ++path) {
                        const auto route = pawnRoutes[path];
                        if (route.fileStep || pos.board[route.to]) continue;
                        const int steps = advance - 2;
                        const int defender = side == white ? bk : wk;
                        const int distance = std::min(5, int(kingDistance[defender][route.to]));
                        pawnRun += sign * (steps * steps + steps * distance) * (15 - phase) * 32;
                    }
                }
            }
            if (pawnSupport[index] & own) supported += sign;
            if (pawnForward[index] & own) doubled += sign;
        }
        auto rooks = pos.pieces[pieceCode(rook, side)];
        while (rooks) {
            const auto files = rookFiles[takeFirst(rooks)];
            if (!(files & own)) {
                if (files & enemy) halfopen += sign;
                else opened += sign;
            }
        }
    }
    mg += pawnRun + passed * contextWeights[0] / 5 + supported * contextWeights[1]
        + doubled * contextWeights[2] + opened * contextWeights[3] + halfopen * contextWeights[4];
    const int shelter = popCount(kingArea[wk] & wp) - popCount(kingArea[bk] & bp);
    const int pressure = popCount(kingArea[bk] & pos.sides[white]) - popCount(kingArea[wk] & pos.sides[black]);
    const int pair = (popCount(pos.pieces[pieceCode(bishop, white)]) >= 2)
                   - (popCount(pos.pieces[pieceCode(bishop, black)]) >= 2);
    mg += (shelter * contextWeights[5] + pressure * contextWeights[6]) * phase / 24
        + pair * contextWeights[7]
        + (popCount(wp) - popCount(bp)) * contextWeights[8] * (24 - phase) / 24;
    const bool bareWhite = popCount(pos.sides[white]) == 1, bareBlack = popCount(pos.sides[black]) == 1;
    if (bareWhite != bareBlack) {
        const int stronger = bareBlack ? wk : bk, weaker = bareBlack ? bk : wk;
        const int confinement = 15 - kingDistance[stronger][weaker] - kingDegree[weaker];
        mg += (bareBlack ? confinement : -confinement) * contextWeights[9];
    }
    const int relevant = pos.turn == white ? mg : -mg;
    return (relevant + (relevant < 0 ? -128 : 128)) / 256 + tempo;
}

inline uint64_t perft(const Position &pos, int depth) {
    if (!depth) return 1;
    uint64_t result = 0;
    const int kingFrom = pos.kingSquare(pos.turn);
    Position child;
    for (const auto &move : generate(pos)) {
        if (legalChild(pos, move, child, kingFrom)) result += perft(child, depth - 1);
    }
    return result;
}

} // namespace earthshift
