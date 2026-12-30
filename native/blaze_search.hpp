#pragma once

#include "blaze_board.hpp"
#include <chrono>
#include <span>
#include <vector>

namespace earthshift_blaze {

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
    inline static thread_local std::vector<TableEntry> table;
    inline static thread_local std::vector<uint64_t> lastGame;
    const std::span<const uint64_t> gameHistory;
    std::array<uint64_t, maxPly + 1> path{};
    uint32_t killers[maxPly + 1][2]{};
    struct EvalEntry {uint64_t key; int value;};
    inline static thread_local std::vector<EvalEntry> evalTable;
    inline static thread_local std::vector<int16_t> continuation;
    inline static thread_local std::vector<int16_t> correction;
    static int pawnIndex(const Position &pos) {
        uint64_t k=pos.pieces[pawn]*0x72cd44a6ccfd7fd3ULL ^ pos.pieces[6+pawn]*0xd281e010dd84935dULL;
        return int(k>>50)*2+pos.turn;
    }
    int eval(const Position &pos) const {
        auto &e=evalTable[pos.hash & 65535];
        if(e.key!=pos.hash) e={pos.hash,evaluate(pos)};
        return e.value+correction[pawnIndex(pos)]/64;
    }
    int16_t &cont(int ply,int piece,int to) const {
        return continuation[previous[ply-1]*832+piece*64+to];
    }
    static void update(int16_t &value,int add) {
        value+=add-std::abs(add)*value/8192;
    }
    int staticEval[128]{};
    int16_t captures[13][64][7]{};
    int history[2][13][64]{};
    uint32_t previous[128]{}, replies[13][64]{};
    uint32_t replyKey(int ply) const {return previous[ply-1];}
    uint32_t &reply(int ply) { auto m=replyKey(ply); return replies[m>>6][m&63]; }
    uint32_t reply(int ply) const { auto m=replyKey(ply); return replies[m>>6][m&63]; }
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

    static uint64_t tableKey(const Position &pos) { return pos.hash ^ randomKey(1000 + (pos.halfmoves<70 ? 0 : pos.halfmoves)); }
    TableEntry &slot(uint64_t key) { return table[key & (table.size() - 1)]; }

    static int fromStored(int score, int ply) {
        if (score >= mateThreshold) return score - ply;
        if (score <= -mateThreshold) return score + ply;
        return score;
    }

    void save(uint64_t key, int depth, int bound, int score, int ply, uint32_t move) {
        auto &entry = slot(key);
        if(entry.key==key && depth < entry.depth && (bound!=exact || !depth)) return;
        if(entry.key==key && !move) move=entry.move;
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
            return (profitable(pos,move,-80) ? 500'000 : -100'000)
                + 16 * (victim + pieceValue[move.promotion]) - attacker +
                    captures[pos.board[move.from]][move.to][move.capture==none?0:pieceKind[pos.board[move.capture]]];
        }
        if (encoded == killers[ply][0]) return 400'000;
        if (encoded == killers[ply][1]) return 390'000;
        if (encoded == reply(ply)) return 380'000;
        const int before = squareTerms[pos.board[move.from] * 64 + move.from].base;
        const int after = squareTerms[pos.board[move.from] * 64 + move.to].base;
        const int improvement = (after - before) / 256 * (pos.turn == white ? 1 : -1);
        return history[pos.turn][pos.board[move.from]][move.to] + cont(ply,pos.board[move.from],move.to) + improvement - (move.from == move.to) * 70;
    }

    struct Ordered {
        Moves moves;
        std::array<int, 512> values;
        Ordered(const Search &search, const Position &pos, bool tactical, uint32_t hint, int ply)
            : moves(generate(pos, tactical, true)) {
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
        if (ply >= maxPly) return eval(pos);
        __builtin_prefetch(&slot(tableKey(pos)));
        const int kingFrom = pos.kingSquare(pos.turn);
        const bool check = attacked(pos, kingFrom, pos.turn ^ 1);
        if (pos.halfmoves >= 100 || popCount(pos.occupied()) == 2)
            return check && !anyLegal(pos) ? -mate + ply : drawn(pos.turn);
        path[ply] = repetitionHash(pos);
        const int visits = countVisits(path[ply], ply, pos.halfmoves);
        if (visits>=2 || (visits && ply>4 && alpha>=0)) return drawn(pos.turn);
        const uint64_t key = tableKey(pos);
        const auto tt = slot(key);
        if (!visits && tt.key == key && tt.depth >= 0) {
            const int score = fromStored(tt.score, ply);
            if (tt.bound == exact || (tt.bound == upper && score <= alpha)
                || (tt.bound == lower && score >= beta)) return score;
        }
        const int original = alpha;
        int best = check ? -mate + ply : eval(pos);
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
            if (remaining < -4) return eval(pos);
            if (!check && !move.promotion && move.capture != none && pos.phase > 3
                && (best + pieceValue[pieceKind[pos.board[move.capture]]] + 180 < alpha
                    || !profitable(pos,move,-60))
                && !inCheck(child,child.turn)) continue;
            previous[ply]=child.board[move.to]*64+move.to;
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
        if (!visits && remaining >= 4) save(key, 0, best >= beta ? lower : best <= original ? upper : exact,
                                            best, ply, bestMove);
        return best;
    }

    int negamax(const Position &pos, int depth, int alpha, int beta, int ply, bool allowNull = true, uint32_t excluded = 0) {
        if (depth <= 0) return quiesce(pos, alpha, beta, ply, 8);
        tick();
        if (ply >= maxPly) return eval(pos);
        __builtin_prefetch(&slot(tableKey(pos)));
        const int kingFrom = pos.kingSquare(pos.turn);
        const bool check = attacked(pos, kingFrom, pos.turn ^ 1);
        if (pos.halfmoves >= 100 || popCount(pos.occupied()) == 2)
            return check && !anyLegal(pos) ? -mate + ply : drawn(pos.turn);
        path[ply] = repetitionHash(pos);
        const int visits = countVisits(path[ply], ply, pos.halfmoves);
        if (visits>=2 || (visits && ply>4 && alpha>=0)) return drawn(pos.turn);
        alpha = std::max(alpha, -mate + ply);
        beta = std::min(beta, mate - ply - 1);
        if (alpha >= beta) return alpha;
        const bool pv = beta - alpha > 1;
        if (check && depth <= 2 && ply <= 9) ++depth;
        const uint64_t key = tableKey(pos);
        const auto tt = slot(key);
        if (!excluded && !pv && !visits && tt.key == key && tt.depth >= depth) {
            const int score = fromStored(tt.score, ply);
            if (tt.bound == exact || (tt.bound == upper && score <= alpha)
                || (tt.bound == lower && score >= beta)) return score;
        }
        const int original = alpha;
        const bool normalWindow = alpha > -mateThreshold && beta < mateThreshold;
        const int staticScore = check ? -mate : eval(pos);
        staticEval[ply]=staticScore;
        const bool improving=!check && ply>2 && staticScore>staticEval[ply-2];
        if (!excluded && !check && !pv && normalWindow && pos.phase >= 4 && pos.halfmoves < 92) {
            if (depth <= 2 && staticScore + 220 * depth < alpha) {
                int razor = quiesce(pos, alpha, beta, ply, 8);
                if (razor <= alpha) return razor;
            }
            if (depth <= 7 && staticScore - 69 * (depth-improving) >= beta && (anyLegal(pos))) return staticScore;
            const auto nonPawns = pos.sides[pos.turn] & ~pos.pieces[pieceCode(pawn, pos.turn)];
            if (allowNull && depth >= 3 && popCount(nonPawns) >= 2 && staticScore >= beta + 15) {
                const int reduction = 3 + depth / 5 + std::min((staticScore - beta) / 215, 2);
                previous[ply]=0;
                const int score = -negamax(pos.passTurn(), depth - 1 - reduction, -beta, -beta + 1,
                                           ply + 1, false);
                if (score >= beta && score < mateThreshold && anyLegal(pos)) return score;
            }
        }
        const uint32_t hint = tt.key == key ? tt.move : 0;
        int extension=0;
        if(!excluded && hint && normalWindow && ply < 16 && depth>=6 && tt.depth>=depth-3 &&
           tt.bound!=upper && std::abs(tt.score)<mateThreshold && !visits) {
            const int singular=fromStored(tt.score,ply)-depth*3;
            const int other=negamax(pos,(depth-1)/2,singular-1,singular,ply,false,hint);
            if(other<singular) extension=1;
            else if(other>=beta && singular>=beta && !pv) return other;
        }
        if(!hint && depth>=5 && !check) --depth;
        Ordered options(*this, pos, false, hint, ply);
        bool bestQuiet=false;
        Position child;
        int legal = 0, best = -mate + ply;
        uint32_t bestMove = 0;
        for (int index = 0; index < options.moves.count; ++index) {
            const auto move = options.next(index);
            if (legal > 0 && !pv && !check && normalWindow && best>-mateThreshold && depth<=4 && pos.phase>=4 && move.quiet() && legal>=3+2*depth*depth) continue;
            if (!legalChild(pos, move, child, kingFrom)) continue;
            const auto encoded = move.key();
            if(excluded && encoded==excluded) continue;
            ++legal;
            previous[ply]=child.board[move.to]*64+move.to;
            const bool quiet = move.quiet();
            if (legal > 1 && quiet && !pv && !check && normalWindow && best > -mateThreshold
                && depth <= 4 && pos.phase >= 4 && !inCheck(child, child.turn)) {
                if (legal > (3 + depth * depth)/(2-improving)) continue;
                if (!profitable(pos,move,-65*depth)) continue;
                if(depth<=3 && staticScore + 95 + 98*depth < alpha) continue;
            } else if(legal>1 && !pv && !check && !quiet && !move.promotion && normalWindow && depth<=4 &&
                      best>-mateThreshold && !profitable(pos,move,-70*depth) && !inCheck(child,child.turn)){
                continue;
            }
            int score;
            if (legal == 1) {
                score = -negamax(child, depth - 1 + (encoded==hint ? extension : 0), -beta, -alpha, ply + 1);
            } else {
                int reduced = 0;
                if (!check && normalWindow && depth >= 3 && legal >= (pv ? 5 : 3) && quiet
                    && encoded != hint && encoded != killers[ply][0] && encoded != killers[ply][1]
                    && !inCheck(child, child.turn)) {
                    reduced = 1 + (legal >= 10) + (depth >= 7) + (!pv && legal >= 6);
                    const bool pawnMove = pieceKind[pos.board[move.from]] == pawn;
                    if (pawnMove && (move.to / 8 == 6 || move.to / 8 == 1)) --reduced;
                    if (pv && legal < 9) --reduced;
                    int strength = history[pos.turn][pos.board[move.from]][move.to]+cont(ply,pos.board[move.from],move.to);
                    if (!pv && (strength<-700 || (!improving && strength<0))) ++reduced;
                    if (strength>1750) --reduced;
                    if (strength>4900) --reduced;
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
                bestMove = encoded; bestQuiet=quiet;
            }
            alpha = std::max(alpha, score);
            if (alpha >= beta) {
                if (quiet) {
                    reply(ply)=encoded;
                    if (killers[ply][0] != encoded) {
                        killers[ply][1] = killers[ply][0];
                        killers[ply][0] = encoded;
                    }
                    for (int prev = 0; prev < index; ++prev) {
                        auto prior = options.moves.values[prev];
                        if (prior.quiet()) {
                            int &penalty = history[pos.turn][pos.board[prior.from]][prior.to];
                            update(cont(ply,pos.board[prior.from],prior.to),-std::min(550,depth*depth*17));
                            penalty -= std::min(320, depth * depth * 8) * (12000 + penalty) / 12000;
                        }
                    }
                    int &value = history[pos.turn][pos.board[move.from]][move.to];
                    update(cont(ply,pos.board[move.from],move.to),std::min(900,depth*depth*27));
                    value += std::min(400, depth * depth * 12) * (12000 - value) / 12000;
                } else if (move.capture!=none) {
                    update(captures[pos.board[move.from]][move.to][pieceKind[pos.board[move.capture]]],std::min(800,depth*depth*22));
                    for (int prev=0;prev<index;++prev){
                        auto m=options.moves.values[prev];
                        if(m.capture!=none) update(captures[pos.board[m.from]][m.to][pieceKind[pos.board[m.capture]]],-std::min(500,depth*depth*15));
                    }
                }
                break;
            }
        }
        if (excluded) return legal ? best : -mate+ply;
        if (!legal) return check ? -mate + ply : drawn(pos.turn);
        if(!visits && bestQuiet && !check && std::abs(best)<mateThreshold
            && (best>original || best<staticScore) && (best<beta || best>staticScore)) {
            auto &corr=correction[pawnIndex(pos)];
            int change=std::clamp(best-staticScore,-160,160)*std::min(depth+1,12)/2;
            corr=std::clamp(corr+change,-6000,6000);
        }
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
                if (((move.key()^entry.move) & ~(127u<<12)) || !legalChild(pos, move, child, kingFrom)) continue;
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
        :
          gameHistory(played), rootSide(side), contempt(drawPenalty), nodeLimit(limit),
          deadline(Clock::now() + std::chrono::duration_cast<Clock::duration>(std::chrono::duration<double>(seconds))) {
            if (played.size()!=lastGame.size()+2 || lastGame.empty() || !std::equal(lastGame.begin(),lastGame.end(),played.begin()))
            {
                table.assign(1<<18, TableEntry{});
                continuation.assign(832*832,0);
                correction.assign(32768,0);
            }
            if(evalTable.empty())evalTable.resize(65536);
            lastGame.assign(played.begin(),played.end());
        }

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
            int width=depth<5 ? mate*2 : 32;
            int lo=std::max(-mate,result.score-width), hi=std::min(mate,result.score+width);
            try {
              for(;;) {
                int alpha=lo,evaluated=0,best=-mate-1;
                Move choice=roots.front().move;
                for(auto& c:roots) c.score=-mate;
                for (auto &candidate : roots) {
                    previous[0]=candidate.child.board[candidate.move.to]*64+candidate.move.to;
                    int local = alpha;
                    if (evaluated) {
                        const int reduction = depth >= 4 && evaluated >= 6 && candidate.move.quiet()
                            && !inCheck(candidate.child, candidate.child.turn) ? 1 + (evaluated >= 16) : 0;
                        candidate.score = -negamax(candidate.child, depth - 1 - reduction, -local - 1, -local, 1);
                        if (reduction && candidate.score > local)
                            candidate.score = -negamax(candidate.child, depth - 1, -local - 1, -local, 1);
                        if (candidate.score > local && candidate.score < hi)
                            candidate.score = -negamax(candidate.child, depth - 1, -hi, -local, 1);
                    } else {
                        candidate.score = -negamax(candidate.child, depth - 1, -hi, -local, 1);
                    }
                    if(candidate.score>best) {
                        best=candidate.score;
                        choice=candidate.move;
                    }
                    if(candidate.score>alpha) {
                        alpha=candidate.score;
                        if(alpha<hi) {
                            result.score=best;
                            line(pos,choice,depth,result);
                        }
                    }
                    if(alpha>=hi)break;
                    ++evaluated;
                }
                std::stable_sort(roots.begin(),roots.end(),[](auto &a,auto &b){return a.score>b.score;});
                if(best<=lo && lo>-mate) lo=std::max(-mate,best-width);
                else if(best>=hi && hi<mate) hi=std::min(mate,best+width);
                else {
                    result.score=best;
                    line(pos,choice,depth,result);
                    break;
                }
                width*=2;
              }
            } catch (const Timeout &) {
                break;
            }
            result.depth = depth;
            if (std::abs(result.score) >= mateThreshold || Clock::now() >= deadline) break;
        }
        result.nodes = nodes;
    }
};

} // namespace earthshift_blaze
