#include "blaze_board.hpp"

using namespace earthshift_blaze;

extern "C" int earth_list_moves(const uint8_t *board, unsigned turn, unsigned rights, int ep, int half,
                                  bool tactical, uint32_t *moves) {
    const auto pos = Position::from(board, turn, rights, ep, half);
    const int kingFrom = pos.kingSquare(turn);
    Position child;
    int count = 0;
    for (const auto &move : generate(pos, tactical)) {
        if (legalChild(pos, move, child, kingFrom)) moves[count++] = move.key();
    }
    return count;
}

extern "C" unsigned earth_check(const uint8_t *board, unsigned turn, unsigned rights, int ep, int half) {
    return inCheck(Position::from(board, turn, rights, ep, half), turn);
}

extern "C" int earth_eval(const uint8_t *board, unsigned turn, unsigned rights, int ep, int half) {
    return evaluate(Position::from(board, turn, rights, ep, half));
}

extern "C" uint64_t earth_hash(const uint8_t *board, unsigned turn, unsigned rights, int ep, int half) {
    return Position::from(board, turn, rights, ep, half).hash;
}

extern "C" uint64_t earth_perft(const uint8_t *board, unsigned turn, unsigned rights, int ep, int half, int depth) {
    return perft(Position::from(board, turn, rights, ep, half), depth);
}

#include "blaze_search.hpp"

extern "C" void earth_search(const uint8_t *board, unsigned turn, unsigned rights, int ep, int half,
                              const uint64_t *played, int playedCount, int depth, double seconds,
                              uint64_t maxNodes, int drawPenalty, SearchResult *result) {
    const auto pos = Position::from(board, turn, rights, ep, half);
    Search search(turn, {played, static_cast<size_t>(playedCount)}, seconds, maxNodes, drawPenalty);
    search.run(pos, depth, *result);
}

extern "C" void earth_search_variation(const uint8_t *board, unsigned turn, unsigned rights, int ep, int half,
                                        const uint64_t *played, int playedCount, int depth, double seconds,
                                        const uint32_t *excluded, int excludedCount, SearchResult *result) {
    const auto pos = Position::from(board, turn, rights, ep, half);
    Search search(turn, {played, static_cast<size_t>(playedCount)}, seconds, 0, pos.phase>6 ? 26 : 8);
    search.run(pos, depth, *result, {excluded, static_cast<size_t>(excludedCount)});
}
