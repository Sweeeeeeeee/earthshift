#pragma once

#include <algorithm>
#include <array>
#include <cstdint>

namespace earthshift_blaze {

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

inline constexpr int learnedTable[832][2]={{0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}, {-98, 54}, {-98, 54}, {-98, 54}, {-98, 54}, {-98, 54}, {-98, 54}, {-98, 54}, {-98, 54}, {-119, 140}, {-770, 417}, {331, -193}, {129, 147}, {504, -511}, {680, -606}, {-407, 435}, {1550, -1411}, {-1761, 953}, {-1269, 440}, {1069, -1331}, {1188, -726}, {1224, -858}, {-1265, 1072}, {1987, -744}, {-251, 145}, {-536, -177}, {-503, 1199}, {577, -619}, {-139, 257}, {1011, -1900}, {-881, 2934}, {-231, -1209}, {1196, 269}, {-1897, 1653}, {-1032, 2041}, {-1719, 1160}, {871, -1507}, {-1047, -252}, {213, 803}, {-1603, 691}, {1865, -1204}, {1057, -423}, {-564, 71}, {2856, -567}, {1131, -641}, {481, 1362}, {-75, -754}, {-861, -725}, {872, -1928}, {-248, 1204}, {-622, -157}, {277, 6}, {2964, -904}, {490, -5}, {-2384, 537}, {-647, -892}, {-2124, 1449}, {-98, 54}, {-98, 54}, {-98, 54}, {-98, 54}, {-98, 54}, {-98, 54}, {-98, 54}, {-98, 54}, {49, -299}, {-180, 213}, {-171, 158}, {-97, 60}, {151, -29}, {336, -323}, {-77, 88}, {-452, 554}, {-408, 271}, {-899, 541}, {56, 111}, {-303, 171}, {287, -458}, {-388, 70}, {-114, 198}, {-310, 504}, {-1089, 169}, {-639, 264}, {-137, -340}, {316, 149}, {1377, -692}, {862, -326}, {-160, -384}, {16, -122}, {-925, -552}, {119, -662}, {378, -686}, {1335, -1670}, {3436, -2177}, {-7, 42}, {-47, 1018}, {-275, 83}, {-78, 266}, {239, 103}, {516, 925}, {1924, -278}, {90, -8}, {879, -1015}, {-93, -1037}, {-494, 315}, {-80, -443}, {-119, 604}, {95, 1769}, {345, 36}, {73, -1132}, {-254, 1350}, {-830, -1272}, {-675, -781}, {-80, 172}, {-266, -70}, {444, -114}, {-360, 497}, {333, 113}, {110, 2313}, {-799, 611}, {-187, -203}, {-151, 93}, {-1095, 1887}, {-26, 214}, {-711, 201}, {502, -467}, {-313, 235}, {-673, -1143}, {-310, 318}, {-667, 414}, {-326, 392}, {-9, 70}, {-365, 314}, {-557, 404}, {-155, 397}, {-196, 93}, {-52, 57}, {-349, 316}, {-573, 253}, {-302, 106}, {-379, 175}, {-587, 533}, {-380, 590}, {603, -437}, {-123, 114}, {-479, 444}, {-110, -763}, {760, -777}, {-260, 48}, {348, -321}, {236, 217}, {-43, 1650}, {-386, 258}, {-4, 414}, {-119, -1282}, {-245, 1194}, {880, -603}, {1288, -995}, {94, 818}, {698, 1279}, {-23, -47}, {-632, -164}, {931, 259}, {356, 630}, {374, 856}, {2323, -2002}, {68, 399}, {-469, -773}, {-594, 208}, {1398, 1101}, {-158, -314}, {470, -699}, {543, 1760}, {2120, 299}, {-737, -232}, {-17, -793}, {-1175, -1283}, {-132, 374}, {28, -2334}, {-264, 55}, {980, -650}, {-320, -1173}, {746, -338}, {-1074, -2253}, {-41, -70}, {-115, 218}, {125, 42}, {245, 191}, {-38, 17}, {-266, 70}, {-2575, 1025}, {-119, 158}, {-201, 95}, {-54, -91}, {-530, 178}, {-834, 602}, {-293, 365}, {-275, 343}, {-134, 78}, {-137, 169}, {994, -462}, {-990, 660}, {-781, 169}, {338, -470}, {-622, 436}, {598, -466}, {384, -413}, {567, -400}, {836, -814}, {425, -617}, {1010, -989}, {234, -234}, {199, -624}, {-289, 381}, {-490, 31}, {36, -141}, {1088, -1171}, {-615, 344}, {485, -862}, {-805, 234}, {74, -30}, {826, -378}, {-129, 176}, {871, -647}, {-167, 782}, {-98, 156}, {-183, -23}, {-156, -570}, {-348, -86}, {-179, -323}, {-15, -360}, {-383, -23}, {-977, 823}, {766, -551}, {1679, -962}, {234, 302}, {448, -130}, {-781, 310}, {478, -170}, {-362, 30}, {-982, 2941}, {128, 2369}, {-81, 528}, {758, -327}, {248, -398}, {-598, 541}, {821, -301}, {11, 84}, {1003, -2953}, {880, 75}, {-639, -118}, {-762, 6}, {1286, -314}, {-1854, 719}, {-942, -628}, {-804, 2700}, {-419, 517}, {-356, -145}, {-124, -533}, {-89, -69}, {-112, -25}, {-217, 5}, {148, 90}, {-144, -27}, {171, 739}, {-359, -460}, {-218, -589}, {124, -183}, {472, -85}, {-16, -19}, {482, 865}, {-125, 376}, {-12, 88}, {-248, -336}, {-241, -70}, {-290, -594}, {68, 237}, {146, 216}, {82, 491}, {181, 99}, {-28, -213}, {-109, 474}, {-313, -713}, {-333, -74}, {-48, 741}, {244, 393}, {102, 240}, {201, 1486}, {-150, -973}, {-25, 1369}, {461, 275}, {92, 693}, {62, 352}, {-277, -317}, {302, -127}, {-234, 602}, {-277, -330}, {126, 203}, {185, 290}, {361, 2559}, {34, 698}, {224, 1171}, {-344, 342}, {-292, -1382}, {-127, -639}, {39, -138}, {-60, -245}, {397, -759}, {57, -575}, {-157, -1448}, {90, -2795}, {169, -89}, {-24, 233}, {94, 212}, {6, 16}, {192, -67}, {-93, -2004}, {159, -817}, {-110, 1112}, {112, -38}, {-33, 214}, {-320, 255}, {-540, 456}, {-514, 457}, {-348, 300}, {-113, 124}, {-81, 56}, {-266, 181}, {70, -67}, {-475, 383}, {-677, 531}, {-768, 666}, {-136, 177}, {-41, 57}, {-402, 379}, {-433, 363}, {34, -41}, {-801, 616}, {-330, 199}, {-152, 141}, {119, -23}, {-359, 348}, {-400, 439}, {-214, 235}, {342, -305}, {1396, -1313}, {1330, -1334}, {1611, -1548}, {1347, -1166}, {175, -47}, {-1579, 1586}, {-1293, 1250}, {-1, 57}, {-107, 102}, {-1362, 1271}, {-2277, 2214}, {1458, -1050}, {1866, -1703}, {1398, -1180}, {607, -568}, {4077, -3536}, {-1167, 904}, {3240, -2492}, {654, -594}, {-655, 942}, {-241, -204}, {-1047, 250}, {-1628, 881}, {-712, 610}, {2234, -2522}, {660, 302}, {1181, 263}, {351, 993}, {-594, 842}, {-2229, -230}, {-1372, 217}, {-1694, 797}, {587, 674}, {1246, -510}, {2286, 1426}, {1563, -668}, {425, -608}, {-539, -972}, {-2385, -250}, {-2003, 984}, {98, -54}, {98, -54}, {98, -54}, {98, -54}, {98, -54}, {98, -54}, {98, -54}, {98, -54}, {2124, -1449}, {647, 892}, {2384, -537}, {-490, 5}, {-2964, 904}, {-277, -6}, {622, 157}, {248, -1204}, {-872, 1928}, {861, 725}, {75, 754}, {-481, -1362}, {-1131, 641}, {-2856, 567}, {564, -71}, {-1057, 423}, {-1865, 1204}, {1603, -691}, {-213, -803}, {1047, 252}, {-871, 1507}, {1719, -1160}, {1032, -2041}, {1897, -1653}, {-1196, -269}, {231, 1209}, {881, -2934}, {-1011, 1900}, {139, -257}, {-577, 619}, {503, -1199}, {536, 177}, {251, -145}, {-1987, 744}, {1265, -1072}, {-1224, 858}, {-1188, 726}, {-1069, 1331}, {1269, -440}, {1761, -953}, {-1550, 1411}, {407, -435}, {-680, 606}, {-504, 511}, {-129, -147}, {-331, 193}, {770, -417}, {119, -140}, {98, -54}, {98, -54}, {98, -54}, {98, -54}, {98, -54}, {98, -54}, {98, -54}, {98, -54}, {310, -318}, {673, 1143}, {313, -235}, {-502, 467}, {711, -201}, {26, -214}, {1095, -1887}, {151, -93}, {187, 203}, {799, -611}, {-110, -2313}, {-333, -113}, {360, -497}, {-444, 114}, {266, 70}, {80, -172}, {675, 781}, {830, 1272}, {254, -1350}, {-73, 1132}, {-345, -36}, {-95, -1769}, {119, -604}, {80, 443}, {494, -315}, {93, 1037}, {-879, 1015}, {-90, 8}, {-1924, 278}, {-516, -925}, {-239, -103}, {78, -266}, {275, -83}, {47, -1018}, {7, -42}, {-3436, 2177}, {-1335, 1670}, {-378, 686}, {-119, 662}, {925, 552}, {-16, 122}, {160, 384}, {-862, 326}, {-1377, 692}, {-316, -149}, {137, 340}, {639, -264}, {1089, -169}, {310, -504}, {114, -198}, {388, -70}, {-287, 458}, {303, -171}, {-56, -111}, {899, -541}, {408, -271}, {452, -554}, {77, -88}, {-336, 323}, {-151, 29}, {97, -60}, {171, -158}, {180, -213}, {-49, 299}, {201, -95}, {119, -158}, {2575, -1025}, {266, -70}, {38, -17}, {-245, -191}, {-125, -42}, {115, -218}, {41, 70}, {1074, 2253}, {-746, 338}, {320, 1173}, {-980, 650}, {264, -55}, {-28, 2334}, {132, -374}, {1175, 1283}, {17, 793}, {737, 232}, {-2120, -299}, {-543, -1760}, {-470, 699}, {158, 314}, {-1398, -1101}, {594, -208}, {469, 773}, {-68, -399}, {-2323, 2002}, {-374, -856}, {-356, -630}, {-931, -259}, {632, 164}, {23, 47}, {-698, -1279}, {-94, -818}, {-1288, 995}, {-880, 603}, {245, -1194}, {119, 1282}, {4, -414}, {386, -258}, {43, -1650}, {-236, -217}, {-348, 321}, {260, -48}, {-760, 777}, {110, 763}, {479, -444}, {123, -114}, {-603, 437}, {380, -590}, {587, -533}, {379, -175}, {302, -106}, {573, -253}, {349, -316}, {52, -57}, {196, -93}, {155, -397}, {557, -404}, {365, -314}, {9, -70}, {326, -392}, {667, -414}, {419, -517}, {804, -2700}, {942, 628}, {1854, -719}, {-1286, 314}, {762, -6}, {639, 118}, {-880, -75}, {-1003, 2953}, {-11, -84}, {-821, 301}, {598, -541}, {-248, 398}, {-758, 327}, {81, -528}, {-128, -2369}, {982, -2941}, {362, -30}, {-478, 170}, {781, -310}, {-448, 130}, {-234, -302}, {-1679, 962}, {-766, 551}, {977, -823}, {383, 23}, {15, 360}, {179, 323}, {348, 86}, {156, 570}, {183, 23}, {98, -156}, {167, -782}, {-871, 647}, {129, -176}, {-826, 378}, {-74, 30}, {805, -234}, {-485, 862}, {615, -344}, {-1088, 1171}, {-36, 141}, {490, -31}, {289, -381}, {-199, 624}, {-234, 234}, {-1010, 989}, {-425, 617}, {-836, 814}, {-567, 400}, {-384, 413}, {-598, 466}, {622, -436}, {-338, 470}, {781, -169}, {990, -660}, {-994, 462}, {137, -169}, {134, -78}, {275, -343}, {293, -365}, {834, -602}, {530, -178}, {54, 91}, {33, -214}, {-112, 38}, {110, -1112}, {-159, 817}, {93, 2004}, {-192, 67}, {-6, -16}, {-94, -212}, {24, -233}, {-169, 89}, {-90, 2795}, {157, 1448}, {-57, 575}, {-397, 759}, {60, 245}, {-39, 138}, {127, 639}, {292, 1382}, {344, -342}, {-224, -1171}, {-34, -698}, {-361, -2559}, {-185, -290}, {-126, -203}, {277, 330}, {234, -602}, {-302, 127}, {277, 317}, {-62, -352}, {-92, -693}, {-461, -275}, {25, -1369}, {150, 973}, {-201, -1486}, {-102, -240}, {-244, -393}, {48, -741}, {333, 74}, {313, 713}, {109, -474}, {28, 213}, {-181, -99}, {-82, -491}, {-146, -216}, {-68, -237}, {290, 594}, {241, 70}, {248, 336}, {12, -88}, {125, -376}, {-482, -865}, {16, 19}, {-472, 85}, {-124, 183}, {218, 589}, {359, 460}, {-171, -739}, {144, 27}, {-148, -90}, {217, -5}, {112, 25}, {89, 69}, {124, 533}, {356, 145}, {2003, -984}, {2385, 250}, {539, 972}, {-425, 608}, {-1563, 668}, {-2286, -1426}, {-1246, 510}, {-587, -674}, {1694, -797}, {1372, -217}, {2229, 230}, {594, -842}, {-351, -993}, {-1181, -263}, {-660, -302}, {-2234, 2522}, {712, -610}, {1628, -881}, {1047, -250}, {241, 204}, {655, -942}, {-654, 594}, {-3240, 2492}, {1167, -904}, {-4077, 3536}, {-607, 568}, {-1398, 1180}, {-1866, 1703}, {-1458, 1050}, {2277, -2214}, {1362, -1271}, {107, -102}, {1, -57}, {1293, -1250}, {1579, -1586}, {-175, 47}, {-1347, 1166}, {-1611, 1548}, {-1330, 1334}, {-1396, 1313}, {-342, 305}, {214, -235}, {400, -439}, {359, -348}, {-119, 23}, {152, -141}, {330, -199}, {801, -616}, {-34, 41}, {433, -363}, {402, -379}, {41, -57}, {136, -177}, {768, -666}, {677, -531}, {475, -383}, {-70, 67}, {266, -181}, {81, -56}, {113, -124}, {348, -300}, {514, -457}, {540, -456}, {320, -255}};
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
        base += sign * (terms.base+learnedTable[code*64+square][0]);
        taper += sign * (terms.taper+learnedTable[code*64+square][1]);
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

// Reverse attacks use the actual Earthshift route, including the squares
// between an entry and an exit. A portal makes attacks directional.
struct AttackIndex {
    uint64_t immediate[2][64][7]{};
    uint64_t sliders[64]{};
    uint64_t pawnControl[2][64]{};
    AttackIndex() {
        for (int side : {0, 1}) for (int target = 0; target < 64; ++target) {
            for (int source = 0; source < 64; ++source) {
                const auto [start, count] = attackRanges[(side * 64 + target) * 64 + source];
                for (int i = start; i < start + count; ++i) {
                    auto a = attackRoutes[i];
                    if (a.blockers) sliders[target] |= bit(source);
                    else for (int kind = 1; kind <= 6; ++kind) if (a.kinds & (1 << (kind - 1))) {
                        immediate[side][target][kind] |= bit(source);
                        if (kind == pawn) pawnControl[side][source] |= bit(target);
                    }
                }
            }
        }
    }
};
inline const AttackIndex routes;
// Precompute attacks for each bishop/rook and blocker subset.
// Earthshift routes may be asymmetric and have multiple exits to one target.
struct Slide {
    uint64_t mask = 0;
    unsigned offset = 0;
};
struct Sliders {
    Slide slides[2][64]{};
    uint64_t moves[209664]{};
    Sliders() {
        unsigned n = 0;
        for(int kind: {bishop,rook}) for(int s=0; s<64; ++s) {
            auto &slide=slides[kind-bishop][s];
            auto [start,count]=pieceRanges[(kind-knight)*64+s];
            for(int i=start;i<start+count;++i) slide.mask|=pieceRoutes[i].blockers;
            slide.offset=n;
            uint64_t occ=0;
            do {
                uint64_t targets=0;
                for(int i=start;i<start+count;++i)
                    if(!(pieceRoutes[i].blockers & occ)) targets|=bit(pieceRoutes[i].to);
                moves[n++]=targets;
                occ=(occ-slide.mask)&slide.mask;
            } while(occ);
        }
    }
    uint64_t lookup(int kind,int sq,uint64_t occ) const {
        auto [mask,offset]=slides[kind-bishop][sq];
        #ifdef __BMI2__
        unsigned ix=__builtin_ia32_pext_di(occ,mask);
        #else
        unsigned ix=0, step=1;
        while(mask) {
            if(occ & (mask & -mask)) ix |= step;
            step<<=1;
            mask&=mask-1;
        }
        #endif
        return moves[offset+ix];
    }
    uint64_t from(int kind,int sq,uint64_t occ) const {
        if(kind==queen) return lookup(bishop,sq,occ)|lookup(rook,sq,occ);
        if(kind==bishop || kind==rook) return lookup(kind,sq,occ);
        return captureMasks[(kind-knight)*64+sq];
    }
};
inline const Sliders sliding;
inline uint64_t defenders(const Position& pos,int target,int side,uint64_t occ) {
    auto masks=routes.immediate[side][target];
    auto pieces=pos.pieces+6*side;
    uint64_t direct=(masks[pawn]&pieces[pawn])|(masks[knight]&pieces[knight])|(masks[king]&pieces[king]);
    uint64_t sliders=routes.sliders[target] | masks[bishop] | masks[rook];
    auto tests=sliders & occ & (pieces[bishop] | pieces[rook] | pieces[queen]);
    while(tests) {
        const int sq=takeFirst(tests);
        if(sliding.from(pieceKind[pos.board[sq]],sq,occ)&bit(target)) direct|=bit(sq);
    }
    return direct&occ;
}
inline bool profitable(const Position& pos,const Move& m,int threshold=0) {
    if(m.promotion || m.rookFrom!=none || m.from==m.to) return true;
    int margin=(m.capture==none ? 0 : pieceValue[pieceKind[pos.board[m.capture]]])-threshold;
    if(margin<0) return false;
    margin=pieceValue[pieceKind[pos.board[m.from]]]-margin;
    if(margin<=0) return true;
    auto occ=pos.occupied() & ~bit(m.from);
    if(m.capture!=none) occ&=~bit(m.capture);
    int side=1-pos.turn;
    bool ok=true;
    for(;;) {
        uint64_t attackers=defenders(pos,m.to,side,occ);
        if(!attackers) break;
        ok=!ok;
        int kind=pawn;
        while(!(pos.pieces[pieceCode(kind,side)]&attackers)) ++kind;
        if(kind==king) return defenders(pos,m.to,1-side,occ) ? !ok : ok;
        occ^=bit(first(pos.pieces[pieceCode(kind,side)]&attackers));
        margin=pieceValue[kind]-margin;
        if(margin<int(ok)) break;
        side^=1;
    }
    return ok;
}

inline bool attacked(const Position &pos, int target, unsigned bySide) {
    auto masks = routes.immediate[bySide][target];
    auto pieces = pos.pieces + 6 * bySide;
    if ((masks[pawn] & pieces[pawn]) | (masks[knight] & pieces[knight])
        | (masks[king] & pieces[king]) | (masks[bishop] & (pieces[bishop] | pieces[queen]))
        | (masks[rook] & (pieces[rook] | pieces[queen]))) return true;
    const auto occupied = pos.occupied();
    auto attackers = routes.sliders[target] & (pieces[bishop] | pieces[rook] | pieces[queen]);
    while (attackers) {
        const int source = takeFirst(attackers);
        if(sliding.from(pieceKind[pos.board[source]],source,occupied)&bit(target)) return true;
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

inline Moves generate(const Position &pos, bool tactical = false, bool unique = false) {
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
        if (unique) {
            auto targets=sliding.from(kind,source,occupied) & ~bit(enemyKing);
            targets &= tactical ? enemy : (~pos.sides[pos.turn] | bit(source));
            while(targets) {
                int target=takeFirst(targets);
                moves.add(source,target,none,0,(enemy&bit(target))?target:none);
            }
            if(!tactical && kind==king) generateCastles(pos,source,moves);
        } else if (tactical) {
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
    auto own=pos.sides[pos.turn];
    auto enemy=pos.sides[1-pos.turn];
    while(own) {
        int sq=takeFirst(own),kind=pieceKind[pos.board[sq]];
        if(kind==pawn) {
            Moves moves;
            generatePawn(pos,sq,false,moves);
            for(const auto&m:moves) if(legalChild(pos,m,child,kingFrom)) return true;
        } else {
            auto can=sliding.from(kind,sq,pos.occupied()) & ~(pos.sides[pos.turn] | bit(pos.kingSquare(1-pos.turn)));
            while(can) {
                int t=takeFirst(can);
                Move m={uint8_t(sq),uint8_t(t),none,0,uint8_t(enemy&bit(t)?t:none),none};
                if(legalChild(pos,m,child,kingFrom)) return true;
            }
        }
    }
    for (const auto &move : generate(pos)) if (legalChild(pos, move, child, kingFrom)) return true;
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

// The context weights are zero. Skip recomputing unweighted terms.
inline int originalEval(const Position &pos) {
    const int phase=std::min(pos.phase,24);
    int mg=pos.base+pos.taper*phase/24;
    if(phase<=14) {
        for(int side=0;side<2;++side) {
            uint64_t pawns=pos.pieces[pieceCode(pawn,side)] & (side ? 0xffffffffff000000ULL : 0xffffffffffULL);
            auto enemy=pos.pieces[pieceCode(pawn,side^1)];
            int defender=pos.kingSquare(side^1);
            while(pawns) {
                int sq=takeFirst(pawns),idx=side*64+sq;
                if(pawnBlockers[idx]&enemy) continue;
                int advance=side?sq/8:7-sq/8;
                auto [start,count]=pawnRanges[idx];
                for(int j=start;j<start+count;++j) {
                    auto r=pawnRoutes[j];
                    if(r.fileStep || pos.board[r.to]) continue;
                    int d=std::min(5,int(kingDistance[defender][r.to]));
                    int steps=advance-2;
                    mg+=(side?1:-1)*steps*(steps+d)*(15-phase)*32;
                }
            }
        }
    }
    const int relevant=pos.turn?mg:-mg;
    return (relevant+(relevant<0?-128:128))/256+tempo;
}
template<class Add> inline void features(const Position &pos,Add add) {
    auto occ=pos.occupied();
    uint64_t pawns[2]={pos.pieces[pawn],pos.pieces[6+pawn]};
    uint64_t pa[2]{}, ctrl[2]{}, twice[2]{}, weak[2]{}, by[2][7]{};
    int pressure[2]{}, hitters[2]{};
    for(int c=0;c<2;++c) {
        auto pp=pawns[c];
        while(pp) {
            auto a=routes.pawnControl[c][takeFirst(pp)];
            twice[c]|=pa[c]&a;
            pa[c]|=a;
        }
        ctrl[c]=by[c][pawn]=pa[c];
    }
    add(0,pos.turn?1:-1);
    for(int c=0;c<2;++c) {
        auto us=pos.sides[c], them=pos.sides[1-c];
        auto bits=pos.pieces+c*6;
        int k=pos.kingSquare(c), opp=pos.kingSquare(1-c),sign=c?1:-1;
        auto inner=captureMasks[4*64+opp]&~bit(opp);
        auto outer=kingArea[opp]&~inner;
        auto p=pawns[c];
        add(1,sign*popCount(p));
        add(2,sign*popCount(bits[knight]));
        add(3,sign*popCount(bits[bishop]));
        add(4,sign*popCount(bits[rook]));
        add(5,sign*popCount(bits[queen]));
        add(6,sign*(popCount(bits[bishop])>=2));
        add(7,sign*popCount(p&pa[c]));
        add(8,sign*popCount(p&captureMasks[4*64+k]));
        add(9,sign*popCount(p&kingArea[k]));
        add(10,sign*popCount(pa[c]&inner));
        while(p) {
            int s=takeFirst(p),idx=c*64+s,r=c?s/8:7-s/8;
            auto front=pawnForward[idx];
            if(pawns[c]&front)add(11,sign);
            if(!(pawnBlockers[idx]&pawns[1-c])) {
                add(12+r,sign);
                if(!(front&occ))add(19,sign*r);
                if(pa[c]&bit(s))add(20,sign*r);
                add(21,sign*(int(kingDistance[opp][s])-int(kingDistance[k][s])));
            } else if(r>=4) add(22,sign*(r-3));
            if(!(pawnSupport[idx]&pawns[c])) add(23,sign);
        }
        auto pieces=us&~pawns[c];
        while(pieces) {
            int sq=takeFirst(pieces), kind=pieceKind[pos.board[sq]];
            auto a=sliding.from(kind,sq,occ)&~bit(sq);
            twice[c]|=ctrl[c]&a;
            ctrl[c]|=a;
            by[c][kind]|=a;
            if(kind==king)continue;
            int mobility=popCount(a&~us&~pa[1-c]);
            add(24+kind-2,sign*mobility);
            if(mobility<=1)add(28+kind-2,sign);
            if(pa[c]&bit(sq))add(32,sign);
            int hits=popCount(inner&a);
            if(hits) {
                pressure[c]+=hits*(kind==queen?4:kind==rook?3:2);
                ++hitters[c];
            }
            add(33,sign*popCount(a&outer));
            if(kind==rook) {
                if(!(rookFiles[sq]&pawns[c]))add((rookFiles[sq]&pawns[1-c])?34:35,sign);
                if(a&bits[rook])add(36,sign);
            }
            if(a&them&~pawns[1-c])add(37,sign);
        }
        add(38,sign*std::min(pressure[c]*hitters[c],65));
        add(39,sign*hitters[c]);
        add(40,sign*popCount(pawns[c]&~(pa[c]|ctrl[c])));
        if(popCount(them)==1)add(41,sign*(16-kingDistance[k][opp]-kingDegree[opp]));
    }
    for(int c=0;c<2;c++) {
        int e=1-c,sign=c?1:-1;
        auto enemy=pos.pieces+6*e;
        int k=pos.kingSquare(e);
        auto ring=captureMasks[4*64+k]&~bit(k);
        auto vulnerable=ctrl[c]&(~ctrl[e]|(twice[c]&~twice[e]));
        auto targets=pos.sides[e]&~(enemy[king]|enemy[pawn]);
        auto minor=by[c][knight]|by[c][bishop];
        add(42,sign*popCount(vulnerable & ring));
        add(43,sign*popCount(ctrl[c]&~ctrl[e]));
        add(44,sign*popCount(twice[c]&~pa[e]));
        add(45,sign*popCount(pa[c]&targets));
        add(46,sign*popCount(minor&(enemy[queen]|enemy[rook])));
        add(47,sign*popCount(by[c][rook]&enemy[queen]));
        add(48,sign*popCount(targets&~ctrl[e]));
        add(49,sign*popCount(vulnerable & targets));
        add(50,sign*popCount(vulnerable & pawns[e]));
        add(51,sign*popCount(targets & pa[e]));
        add(52,sign*popCount(ring&~ctrl[c]&~pos.sides[e]));
        add(53,sign*popCount(ring&twice[c]));
        add(54,sign*popCount(kingArea[k]&ctrl[c]&~ctrl[e]));
        add(55,sign*popCount((ctrl[c]&~by[c][queen]) & (c?0xffffffff00000000ULL:0xffffffffULL)));
        add(56,sign*popCount((by[c][knight]&routes.immediate[c][k][knight])&~ctrl[e]&~pos.sides[c]));
        add(57,sign*popCount((ring&by[c][queen])&twice[c]&~twice[e]));
        if(pos.turn==c) {
            add(58,sign*popCount(vulnerable & targets));
            add(59,sign*popCount((pa[c]|minor)&(enemy[queen]|enemy[rook])));
        }
    }
}

inline int evaluate(const Position& pos) {
    static constexpr int weights[2][60] = {{1929, -454, -430, 1517, -10721, 10315, 5313, 899, 945, 1095, -107, -2192, 0, -1299, -1020, 10, 1157, 3507, -1700, -585, 796, -1190, -3645, -513, 1497, 821, 710, 458, -1245, -2262, -419, 517, -1077, 1344, 3659, 8620, 1471, 3623, 592, -1199, -1377, -5690, 2147, -57, 266, 13778, 7939, 2818, 2211, 4824, 2149, 1077, 19, 807, 3429, -28, 6320, 2653, 2203, 3828}, {-2959, -504, -2368, -3024, 4168, -13093, 6633, 924, 664, -830, -667, -4028, 0, -1774, -826, 4182, 6719, 10995, 10191, 1999, -810, 2077, -495, -537, 14, 1061, 251, 201, -1832, -2667, -2180, -207, 937, -115, 1687, -989, 1529, 5731, -18, -830, 1904, -2781, -1302, 421, 737, 4899, -559, 842, -1580, 2048, 10594, -937, 578, 795, -1379, 491, -16, 2027, 7466, 2607}};
    int mg=0,eg=0;
    features(pos,[&](int i,int v){mg+=weights[0][i]*v;eg+=weights[1][i]*v;});
    int phase=std::min(pos.phase,24);
    int extra=(mg*phase+eg*(24-phase))/(24*256);
    return originalEval(pos)+(pos.turn?extra:-extra);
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

} // namespace earthshift_blaze
