// C port of solver.py's search().
//
// Program:  gcc -O3 -march=native uttt.c -o uttt          then  ./uttt CODE
// Library:  gcc -O3 -march=native -shared -fPIC -pthread -DUTTT_LIB uttt.c -o uttt.so
// Windows:  gcc -O3 -shared -static -pthread -DUTTT_LIB uttt.c -o uttt.dll
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#ifdef _MSC_VER
#include <intrin.h>
#define __builtin_popcountll(x) ((int)__popcnt64(x))
static int low_bit(unsigned x) { unsigned long i; _BitScanForward(&i, x); return (int)i; }
#else
#define low_bit(x) __builtin_ctz(x)
#endif
#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT
#endif

// Speed-up switches, set from core/config.py by build_solver.py.
#ifndef OPT_LAZY_SORT
#define OPT_LAZY_SORT 1         // sort moves only if the first does not cut off
#endif
#ifndef OPT_SPLIT_SCORING
#define OPT_SPLIT_SCORING 1     // free-choice and sending moves scored apart
#endif
#ifndef OPT_HIDE_TLS
#define OPT_HIDE_TLS 1
#endif
#ifndef OPT_BLOCKERS
#define OPT_BLOCKERS 0          // marks on no winnable line share a table entry
#endif
#ifndef BLOCKERS_UPTO
#define BLOCKERS_UPTO 81        // only for positions with up to this many filled
#endif
#ifndef OPT_CLOSED_BOARDS
#define OPT_CLOSED_BOARDS 0     // ignore who won a board that can't help its winner
#endif
#ifndef OPT_FOUR_WAY
#define OPT_FOUR_WAY 0          // 4 entries per bucket instead of 2
#endif
#define WAYS (OPT_FOUR_WAY ? 4 : 2)
#ifndef OPT_HISTORY
#define OPT_HISTORY 0           // moves that caused cutoffs before are tried sooner
#endif
#ifndef OPT_SIDE_KILLERS
#define OPT_SIDE_KILLERS 0      // each side keeps its own last cutoff moves
#endif
#ifndef OPT_REPLY_HISTORY
#define OPT_REPLY_HISTORY 0     // history also by the two moves before, kept for a whole solve
#endif
#define REPLY_HISTORY (OPT_HISTORY && OPT_REPLY_HISTORY)
#ifndef OPT_TEAM
#define OPT_TEAM 0              // threads search the same position and split the moves
#endif
#ifndef OPT_OWN_SMALL
#define OPT_OWN_SMALL 0         // threads sharing a solve each get their own table for late positions
#endif
#ifndef TEAM_UPTO
#define TEAM_UPTO 58            // split moves only below positions with up to this many filled
#endif

#define FULL 511
typedef uint64_t u64;
// 81 squares: boards 0-6 in lo, 7-8 in hi
typedef struct { u64 lo, hi; } Sq;
// Positions are stored as 104-bit fingerprints (collisions are negligible).
// check: first hash; data: result plus 40 bits of the second.
typedef struct { u64 check, data; } Entry;
typedef struct { u64 h, extra; } Print;

static uint8_t WINS[512], FILLED[512];
static uint16_t COMPLETES[512], TWOS[512 * 512];
static Sq SQUARES[512];                     // every square of a set of boards
static uint16_t HELPS[512];         // boards still on a line, given the boards a side can't win
static uint16_t BLOCKERS[19683];    // by pattern: filled squares whose owner no longer matters

static Entry *table;
static void *table_memory;                   // for free()
static u64 buckets;                         // a power of 2, two entries in each
static int abort_all;                       // set to stop every thread

// Late positions, the bulk of the search, use a small cache-sized table.
#ifndef SPLIT
#define SPLIT 67            // fill level that goes there
#endif
#ifndef ALONE_BITS
#define ALONE_BITS 15       // 1 MB, for a solve on one thread
#endif
#ifndef SMALL_BITS
#define SMALL_BITS 17       // 2^17 buckets of 32 bytes: 4 MB, when threads share one solve
#endif
#ifdef __GNUC__
__attribute__((aligned(64)))
#endif
static Entry small_table[2 << (SMALL_BITS > ALONE_BITS ? SMALL_BITS : ALONE_BITS)];
static u64 small_mask = (1ULL << ALONE_BITS) - 1;       // buckets in use, less one
#if OPT_OWN_SMALL
// Cores writing to one table keep taking its cache lines from each other, so threads
// that share a solve each use one of these instead. Made when first needed, then reused.
#define OWN_TABLES 64
static Entry *own_tables[OWN_TABLES];
static int own_taken[OWN_TABLES], sharing;
#define LATE_PARAMS , Entry *late, u64 late_mask
#define LATE_ARGS(th) , (th)->late, (th)->late_mask
#define LATE_TABLE late
#define LATE_MASK late_mask
#define LATE_PASS , late, late_mask
#else
#define LATE_PARAMS
#define LATE_ARGS(th)
#define LATE_TABLE small_table
#define LATE_MASK small_mask
#define LATE_PASS
#endif
static inline Entry *bucket(u64 h, int depth LATE_PARAMS) {
    if (depth > SPLIT) return LATE_TABLE + WAYS * (h & (LATE_MASK / (WAYS / 2)));
    return table + WAYS * (h & (buckets / (WAYS / 2) - 1));
}

static inline int board_of(Sq s, int b) {
    return (int)((b < 7 ? s.lo >> 9 * b : s.hi >> 9 * (b - 7)) & FULL);
}
static inline void add_bits(Sq *s, int b, u64 bits) {
    if (b < 7) s->lo |= bits << 9 * b;
    else s->hi |= bits << 9 * (b - 7);
}

// ---- learned move ordering (train.py) ----
// Corrections to the hand score, in 1/64ths. All zero = no learning.
#define SCALE 64
#define PATTERNS 19683          // 3x3 fillings: 3^9
#define WEIGHTS (PATTERNS * 10 + 3)
static int16_t weights[WEIGHTS];
#define W_PLAY(p, c) weights[(p) * 9 + (c)]     // play c on board p
#define W_SEND(p) weights[PATTERNS * 9 + (p)]   // send opponent to p
#define W_FREE weights[PATTERNS * 10]           // let the opponent play anywhere
#define W_SAME weights[PATTERNS * 10 + 1]       // same board
#define W_KILLER weights[PATTERNS * 10 + 2]     // last cutoff move
static uint16_t TERNARY[512];                   // a 9-bit set as a base-3 number
// board pattern: own and taken squares
static inline int pattern(int own, int used) { return TERNARY[own] + 2 * TERNARY[used ^ (own & used)]; }

#ifdef UTTT_TRAIN
// On success, raise the working move's weights and lower the failed ones'.
static const int TURN[8][9] = {
    {0, 1, 2, 3, 4, 5, 6, 7, 8}, {2, 5, 8, 1, 4, 7, 0, 3, 6}, {8, 7, 6, 5, 4, 3, 2, 1, 0},
    {6, 3, 0, 7, 4, 1, 8, 5, 2}, {2, 1, 0, 5, 4, 3, 8, 7, 6}, {6, 7, 8, 3, 4, 5, 0, 1, 2},
    {0, 3, 6, 1, 4, 7, 2, 5, 8}, {8, 5, 2, 7, 4, 1, 6, 3, 0}};
static uint16_t TURNED[8][PATTERNS];
static int train_depth = 81;    // learn only up to this many filled
typedef struct { int play, cell, send, is_free, same, killer; } Parts;

// Weight cap (10 points): unbounded weights drowned the hand score and hurt.
#define LIMIT (10 * SCALE)
static void nudge(int16_t *w, int by) {
    int v = *w + by - *w * (by < 0 ? -by : by) / LIMIT;
    *w = (int16_t)(v > LIMIT ? LIMIT : v < -LIMIT ? -LIMIT : v);
}
static void learn(const Parts *p, int by) {
    for (int t = 0; t < 8; t++) {   // symmetries teach the same
        nudge(&W_PLAY(TURNED[t][p->play], TURN[t][p->cell]), by);
        if (p->send >= 0) nudge(&W_SEND(TURNED[t][p->send]), by);
    }
    if (p->is_free) nudge(&W_FREE, by);
    if (p->same) nudge(&W_SAME, by);
    if (p->killer) nudge(&W_KILLER, by);
}
#endif

static void init_tables(void) {
    static const int lines[8] = {0007, 0070, 0700, 0111, 0222, 0444, 0421, 0124};
    if (WINS[FULL]) return;
    for (int m = 0; m < 512; m++) {
        for (int i = 0; i < 8; i++) if ((m & lines[i]) == lines[i]) WINS[m] = 1;
        for (int b = 0; b < 9; b++) {
            FILLED[m] += m >> b & 1;
            if (m >> b & 1) add_bits(&SQUARES[m], b, FULL);
        }
    }
    for (int m = 0; m < 512; m++)
        for (int c = 0; c < 9; c++)
            if (!(m >> c & 1) && WINS[m | 1 << c]) COMPLETES[m] |= 1 << c;
    for (int mine = 0; mine < 512; mine++)
        for (int used = 0; used < 512; used++) {
            if ((used & mine) != mine) continue;
            for (int c = 0; c < 9; c++)
                if (!(used >> c & 1) && (COMPLETES[mine | 1 << c] & ~used))
                    TWOS[mine << 9 | used] |= 1 << c;
        }
    for (int m = 0; m < 512; m++)
        for (int c = 8; c >= 0; c--) TERNARY[m] = 3 * TERNARY[m] + (m >> c & 1);
    for (int dead = 0; dead < 512; dead++)
        for (int b = 0; b < 9; b++)
            for (int i = 0; i < 8; i++)
                if (lines[i] >> b & 1 && !(lines[i] & ~(1 << b) & dead)) HELPS[dead] |= 1 << b;
    for (int used = 0; used < 512; used++)
        for (int mine = 0; mine < 512; mine++) {
            if ((used & mine) != mine) continue;
            int other = used & ~mine, found = 0;
            for (int c = 0; c < 9; c++) {
                if (!(used >> c & 1)) continue;
                int matters = 0;    // a line through c whose other two lack one colour
                for (int i = 0; i < 8; i++) {
                    int rest = lines[i] & ~(1 << c);
                    if (lines[i] >> c & 1 && !(rest & mine && rest & other)) matters = 1;
                }
                if (!matters) found |= 1 << c;
            }
            BLOCKERS[pattern(mine, used)] = found;
        }
#ifdef UTTT_TRAIN
    for (int p = 0; p < PATTERNS; p++)
        for (int t = 0; t < 8; t++) {
            int turned = 0, rest = p;
            for (int c = 0; c < 9; c++, rest /= 3) {
                int where = 1;
                for (int i = 0; i < TURN[t][c]; i++) where *= 3;
                turned += rest % 3 * where;
            }
            TURNED[t][p] = turned;
        }
#endif
}

#define KEY_MASK ((1ULL << 40) - 1)     // shorten's dead ends
// A table entry's data: 32 fingerprint bits, 14 bits of generation, then low, high,
// move + 1 and depth. Only entries of the current generation count, so starting a
// new solve needs no wiping.
#define GEN_ONE (1ULL << 32)
#define GEN_MASK (0x3FFFULL << 32)
#define TAG_MASK (GEN_MASK | 0xFFFFFFFFULL)
#define DEPTH(c) ((int)((c) >> 57))
static u64 generation = GEN_ONE;          // never 0, so empty entries don't match
static inline u64 tag_of(Print f) { return (f.extra & 0xFFFFFFFFULL) | generation; }
static inline int live(u64 data) { return (data & GEN_MASK) == generation; }

// Fingerprint of a key; h also picks the bucket.
static inline Print fingerprint(u64 a, u64 b, u64 c) {
    u64 h = a * 0x9E3779B97F4A7C15ULL;
    h = (h ^ h >> 29 ^ b) * 0xBF58476D1CE4E5B9ULL;
    h = (h ^ h >> 32 ^ c) * 0x94D049BB133111EBULL;
    u64 g = a * 0xD6E8FEB86659FD93ULL ^ (b ^ b >> 31) * 0xA0761D6478BD642FULL
            ^ (c ^ c >> 27) * 0xE7037ED1A0B428DBULL;
    Print f = {h ^ h >> 31, (g ^ g >> 29) >> 24};
    return f;
}

// Lock-free: check is XORed with data, so torn writes fail the test.
#define LOAD(x) __atomic_load_n(&(x), __ATOMIC_RELAXED)
#define SAVE(x, v) __atomic_store_n(&(x), (v), __ATOMIC_RELAXED)
static inline Entry get_entry(const Entry *e) {
    u64 data = LOAD(e->data);
    Entry r = {LOAD(e->check) ^ data, data};
    return r;
}
static inline void put_entry(Entry *e, Entry n) {
    SAVE(e->check, n.check ^ n.data);
    SAVE(e->data, n.data);
}
static inline int same(Entry x, Print f) {
    return x.check == f.h && (x.data & TAG_MASK) == tag_of(f);
}

static inline void store(Entry *e, Print f, int low, int high, int move, int depth) {
    Entry n = {f.h, tag_of(f) | (u64)(low + 1) << 46 | (u64)(high + 1) << 48
                    | (u64)(move + 1) << 50 | (u64)depth << 57};
#if OPT_FOUR_WAY
    int worst = 0, worst_depth = -1;
    for (int i = 0; i < 4; i++) {
        Entry x = get_entry(&e[i]);
        if (same(x, f)) { put_entry(&e[i], n); return; }
        if (i < 3) {        // an empty or old slot, else the smallest subtree
            int d = live(x.data) ? DEPTH(x.data) : 128;
            if (d > worst_depth) { worst_depth = d; worst = i; }
        }
    }
    if (depth <= worst_depth) {
        if (worst_depth < 128) put_entry(&e[3], get_entry(&e[worst]));
        put_entry(&e[worst], n);
    } else put_entry(&e[3], n);
#else
    Entry x = get_entry(&e[0]), y = get_entry(&e[1]);
    if (same(x, f)) put_entry(&e[0], n);
    else if (same(y, f)) put_entry(&e[1], n);
    // slot 0 keeps the bigger subtree
    else if (!live(x.data) || depth <= DEPTH(x.data)) { put_entry(&e[1], x); put_entry(&e[0], n); }
    else put_entry(&e[1], n);
#endif
}

#if OPT_TEAM
// Moves some thread of a team is searching now. Losing or overwriting one only costs speed.
#define BUSY_SLOTS (1 << 12)
static u64 busy[BUSY_SLOTS][4];
static inline int is_busy(u64 mark) {
    u64 *slot = busy[mark & (BUSY_SLOTS - 1)];
    for (int i = 0; i < 4; i++) if (__atomic_load_n(&slot[i], __ATOMIC_RELAXED) == mark) return 1;
    return 0;
}
static inline void set_busy(u64 mark) {
    u64 *slot = busy[mark & (BUSY_SLOTS - 1)];
    for (int i = 0; i < 4; i++)
        if (!__atomic_load_n(&slot[i], __ATOMIC_RELAXED)) {
            __atomic_store_n(&slot[i], mark, __ATOMIC_RELAXED);
            return;
        }
    __atomic_store_n(&slot[0], mark, __ATOMIC_RELAXED);
}
static inline void end_busy(u64 mark) {
    u64 *slot = busy[mark & (BUSY_SLOTS - 1)];
    for (int i = 0; i < 4; i++)
        if (__atomic_load_n(&slot[i], __ATOMIC_RELAXED) == mark) {
            __atomic_store_n(&slot[i], 0, __ATOMIC_RELAXED);
            return;
        }
}
static int team_size;               // 2 or more while a team searches
#define SKIPPED (-0x7FFFFFFF - 1)   // a move put off until later
#endif

// per top level move, for the progress bar
#define LEVELS 8

// Per-thread state, passed by pointer: thread-locals are slow on Windows gcc.
typedef struct {
    u64 nodes;
    u64 expanded, probes;       // for the score: see uttt_work()
    int (*check)(void);         // nonzero stops
    int stopped, ply, root_beta, killers[20];
#if OPT_OWN_SMALL
    Entry *late;                // this thread's table for late positions
    u64 late_mask;
#endif
#if OPT_HISTORY
    int history[2][81];         // by side (ply parity): how often each move cut off
#endif
#if REPLY_HISTORY
    // The same by the opponent's last move (answers) and our own before it (follows).
    int (*answers)[81], (*follows)[81];     // [82][81]: reply_tables
    int path[83];               // moves down to here, after a first 81 (none)
    u64 history_of;             // the generation all history belongs to
#endif
    int at_move[LEVELS], move_count[LEVELS];
} Thread;
#if REPLY_HISTORY
// Kept out of the struct above, whose starting values are stored in the built file.
static __thread int reply_tables[2][82][81];
#endif
static __thread Thread thread = {.killers = {-1, -1, -1, -1, -1, -1, -1, -1, -1, -1,
                                             -1, -1, -1, -1, -1, -1, -1, -1, -1, -1}};

#if OPT_HISTORY
// A move's history stays within +-HISTORY_MAX; old results fade as new ones arrive.
#define HISTORY_MAX 40960
#define HISTORY_SHIFT 3         // so history adds at most 5120 either way to a move score
// Cutoffs nearer the start count for more: double for each 2 fewer squares filled.
static inline int history_weight(int depth) {
    int w = (80 - depth) / 2;
    return 1 << (w > 12 ? 12 : w < 0 ? 0 : w);
}
static inline void history_add(int *h, int by) { *h += by - *h * (by < 0 ? -by : by) / HISTORY_MAX; }
#endif

// The state's address, hidden from the compiler: otherwise it builds it into
// search() and looks the thread-local up on every node (slow, above all on Windows).
static inline Thread *my_thread(void) {
    Thread *th = &thread;
#if defined(__GNUC__) && OPT_HIDE_TLS
    __asm__("" : "+r"(th));
#endif
    return th;
}

// Makes positions that play the same look the same in the table.
static inline void normalise(Sq *mine, Sq *theirs, int my_dead, int their_dead, int closed, int depth) {
    (void)depth;
    Sq taken = {mine->lo | theirs->lo, mine->hi | theirs->hi};
#if OPT_BLOCKERS
    if (depth <= BLOCKERS_UPTO)
        for (int boards = FULL & ~closed; boards; boards &= boards - 1) {
            int b = low_bit(boards), m = board_of(*mine, b), used = m | board_of(*theirs, b);
            if (FILLED[used] < 5) continue;     // too empty to have any
            int same_for_both = BLOCKERS[pattern(m, used)];
            add_bits(mine, b, same_for_both);
            add_bits(theirs, b, same_for_both);
        }
#endif
    int useless = my_dead & their_dead & ~closed;       // only occupancy matters
#if OPT_CLOSED_BOARDS
    // Nor who won a board on none of the winner's remaining lines: count it as drawn.
    // A closed board that a side is not dead on was won by that side.
    if (closed)
        useless |= closed & ((~my_dead & ~HELPS[my_dead]) | (~their_dead & ~HELPS[their_dead]));
#endif
    if (useless) {
        u64 lo = taken.lo & SQUARES[useless].lo, hi = taken.hi & SQUARES[useless].hi;
        mine->lo |= lo; mine->hi |= hi;
        theirs->lo |= lo; theirs->hi |= hi;
    }
}

// probe ahead up to this filled (0 = off)
#ifndef LOOK_AHEAD
#define LOOK_AHEAD 65
#endif
// Does the table show `move` reaches beta?
static int known_good(Sq mine, Sq theirs, int my_dead, int their_dead, int closed, int move, int beta LATE_PARAMS) {
    int b = move / 9, c = move % 9, bit = 1 << b;
    add_bits(&mine, b, 1ULL << c);
    int m = board_of(mine, b), t = board_of(theirs, b);
    if (WINS[m]) {
        closed |= bit; their_dead |= bit;
        add_bits(&mine, b, FULL);
        if (b < 7) theirs.lo &= ~((u64)FULL << 9 * b);
        else theirs.hi &= ~((u64)FULL << 9 * (b - 7));
    } else if ((m | t) == FULL) {
        closed |= bit; my_dead |= bit; their_dead |= bit;
        add_bits(&mine, b, FULL);
        add_bits(&theirs, b, FULL);
    } else if (!WINS[FULL & ~m]) their_dead |= bit;
    if (!WINS[FULL & ~my_dead] && !WINS[FULL & ~their_dead]) return 0 >= beta;
    int depth = __builtin_popcountll(mine.lo | theirs.lo) + __builtin_popcountll(mine.hi | theirs.hi);
    normalise(&mine, &theirs, my_dead, their_dead, closed, depth);
    int target = closed >> c & 1 ? -1 : c;
    u64 a = theirs.lo, b_key = mine.lo;     // child is opponent's view
    u64 c_key = theirs.hi | mine.hi << 18 | (u64)(target + 1) << 36;
    Print f = fingerprint(a, b_key, c_key);
    Entry *e = bucket(f.h, depth LATE_PASS);
    for (int i = 0; i < WAYS; i++) {
        Entry x = get_entry(&e[i]);
        if (same(x, f)) return -((int)(x.data >> 48 & 3) - 1) >= beta;
    }
    return 0;
}

// Highest first.
static inline void sort_moves(int *scored, int count) {
    for (int k = 1; k < count; k++) {
        int packed = scored[k], i = k;
        while (i && scored[i - 1] < packed) { scored[i] = scored[i - 1]; i--; }
        scored[i] = packed;
    }
}

// 1, 0 or -1 for the mover, within alpha..beta.
static int search(Thread *th, Sq mine, Sq theirs, int my_dead, int their_dead, int my_won, int their_won,
                  int closed, int target, int alpha, int beta, int *root_move) {
    th->nodes++;
    if (!(th->nodes & 0xFFFF)
        && (__atomic_load_n(&abort_all, __ATOMIC_RELAXED) || (th->check && th->check()))) th->stopped = 1;
    if (th->stopped) return 0;
    if (closed == FULL) return 0;

    // Can either side still win?
    if (!WINS[FULL & ~my_dead]) {
        if (alpha >= 0 || !WINS[FULL & ~their_dead]) return 0;
    } else if (beta <= 0 && !WINS[FULL & ~their_dead]) return 0;

    Sq taken = {mine.lo | theirs.lo, mine.hi | theirs.hi};
    Sq k_mine = mine, k_theirs = theirs;
    int depth = __builtin_popcountll(taken.lo) + __builtin_popcountll(taken.hi);   // squares filled
    normalise(&k_mine, &k_theirs, my_dead, their_dead, closed, depth);
    u64 a = k_mine.lo, b_key = k_theirs.lo;
    u64 c_key = k_mine.hi | k_theirs.hi << 18 | (u64)(target + 1) << 36;
    Print f = fingerprint(a, b_key, c_key);
    Entry *e = bucket(f.h, depth LATE_ARGS(th));

    int low = -1, high = 1, first = -1;
    u64 found = 0;
    for (int i = 0; i < WAYS; i++) {
        Entry x = get_entry(&e[i]);
        if (same(x, f)) {
            found = x.data;
            break;
        }
    }
    if (found) {
        low = (int)(found >> 46 & 3) - 1;
        high = (int)(found >> 48 & 3) - 1;
        first = (int)(found >> 50 & 127) - 1;
        if (root_move) *root_move = first;
        if (low >= beta || low == high) return low;
        if (high <= alpha) return high;
    }

    // opponent's game-winning squares
    int threat[9] = {0}, threat_boards = 0;
    for (int m = COMPLETES[their_won] & ~closed; m; m &= m - 1) {
        int b = low_bit(m);
        threat[b] = COMPLETES[board_of(theirs, b)] & ~board_of(taken, b);
        if (threat[b]) threat_boards |= 1 << b;
    }

    // score moves, dropping immediate losses
    int *killer = &th->killers[(OPT_SIDE_KILLERS ? (th->ply & 1) * 10 : 0) + target + 1];
    int finishing = COMPLETES[my_won], last = *killer, count = 0;
#if OPT_HISTORY
    int *history = th->history[th->ply & 1];
#if REPLY_HISTORY
    int *answers = th->answers[th->path[th->ply + 1]], *follows = th->follows[th->path[th->ply]];
#define HISTORY(move) ((history[move] >> HISTORY_SHIFT) + (answers[move] >> 3) + (follows[move] >> 5))
#else
#define HISTORY(move) (history[move] >> HISTORY_SHIFT)
#endif
#else
#define HISTORY(move) 0
#endif
#if OPT_TEAM
    int scored[162], top = -0x7FFFFFFF;      // room to put moves off
#else
    int scored[81], top = -0x7FFFFFFF;
#endif
#ifdef UTTT_TRAIN
    Parts parts[81];
#endif
    th->expanded++;
    int killer_bonus = SCALE * 10 + W_KILLER;
    for (int boards = target < 0 ? FULL & ~closed : 1 << target; boards; boards &= boards - 1) {
        int b = low_bit(boards);
        int m = board_of(mine, b), used = m | board_of(theirs, b);
        if (finishing >> b & 1) {
            int w = COMPLETES[m] & ~used;
            if (w) {
                int move = b * 9 + low_bit(w);
                store(e, f, 1, 1, move, depth);
                if (root_move) *root_move = move;
                return 1;
            }
        }
#if OPT_SPLIT_SCORING
        int twos = TWOS[m << 9 | used];
        int here = pattern(m, used);
        const int16_t *play = &W_PLAY(here, 0);
        unsigned open = FULL & ~used, completes = COMPLETES[m], bit = 1u << b;
        // cells whose move fills or wins the board
        unsigned closing = open & (open - 1) ? completes & open : open;
        // cells giving a free choice, and the rest
        unsigned frees = open & (closed | (closing & bit)), sends = open & ~frees;
        if (threat_boards) {        // drop moves that allow an immediate loss
            if (threat_boards & ~bit) frees = 0;
            else frees &= closing | (threat[b] & (threat[b] - 1) ? 0 : threat[b]);
            sends &= ~(threat_boards & ~bit);
            if (threat[b] & ~bit) sends &= ~bit;
        }
        for (; frees; frees &= frees - 1) {
            int c = low_bit(frees), move = b * 9 + c;
            int score = SCALE * (200 * (int)(completes >> c & 1) + 40 * (twos >> c & 1) - 200) + play[c] + W_FREE;
            score += move == last ? killer_bonus : 0;
            score += move == first ? 1 << 22 : 0;
            score += HISTORY(move);
#ifdef UTTT_TRAIN
            parts[move] = (Parts){here, c, -1, 1, 0, move == last};
#endif
            int packed = score * 128 + move;
            scored[count++] = packed;
            if (OPT_LAZY_SORT) top = packed > top ? packed : top;
        }
        for (; sends; sends &= sends - 1) {
            int c = low_bit(sends), move = b * 9 + c;
            int score = SCALE * (200 * (int)(completes >> c & 1) + 40 * (twos >> c & 1)) + play[c];
            int reply = board_of(taken, c), other = board_of(theirs, c), same_cell = 0;
            if (b == c) { score += SCALE * 10 + W_SAME; same_cell = 1 << c; }
            // opponent's view; include this move
            int sent = pattern(other, reply | same_cell);
            score += W_SEND(sent) - SCALE * 10 * (9 - FILLED[reply]);
            // moves allowing a threat first: searches less
            score += COMPLETES[other] & ~reply & ~same_cell ? SCALE * 12 : 0;
            score += move == last ? killer_bonus : 0;
            score += move == first ? 1 << 22 : 0;
            score += HISTORY(move);
#ifdef UTTT_TRAIN
            parts[move] = (Parts){here, c, sent, 0, b == c, move == last};
#endif
            int packed = score * 128 + move;
            scored[count++] = packed;
            if (OPT_LAZY_SORT) top = packed > top ? packed : top;
        }
#else
        int twos = TWOS[m << 9 | used];
        int here = pattern(m, used);
        for (int free = FULL & ~used; free; free &= free - 1) {
            int c = low_bit(free), move = b * 9 + c;
            int won = COMPLETES[m] >> c & 1;
            int closes = won || (used | 1 << c) == FULL;
            int score = SCALE * (200 * won + 40 * (twos >> c & 1)) + W_PLAY(here, c);
            int sent = -1, is_free = 0;
            if ((closes ? closed | 1 << b : closed) >> c & 1) {     // free choice
                if (threat_boards) {
                    if (threat_boards & ~(1 << b)) continue;
                    if (!closes && (threat[b] & ~(1 << c))) continue;
                }
                score += W_FREE - SCALE * 200;
                is_free = 1;
            } else {
                if (b == c) {
                    if (threat[b] & ~(1 << c)) continue;
                    score += SCALE * 10 + W_SAME;
                } else if (threat[c]) continue;
                int reply = board_of(taken, c);
                // opponent's view; include this move
                sent = pattern(board_of(theirs, c), b == c ? reply | 1 << c : reply);
                score += W_SEND(sent) - SCALE * 10 * (9 - FILLED[reply]);
                // moves allowing a threat first: searches less
                if (COMPLETES[board_of(theirs, c)] & ~board_of(taken, c) & ~(b == c ? 1 << c : 0)) score += SCALE * 12;
            }
            if (move == last) score += SCALE * 10 + W_KILLER;
            if (move == first) score += 1 << 22;
            score += HISTORY(move);
#ifdef UTTT_TRAIN
            parts[move] = (Parts){here, c, sent, is_free, !is_free && b == c, move == last};
#endif
            (void)sent, (void)is_free;
            int packed = score * 128 + move;
            scored[count++] = packed;
            if (OPT_LAZY_SORT) top = packed > top ? packed : top;
        }
#endif
    }
    if (!count) {       // every move loses
        store(e, f, -1, -1, -1, depth);
        return -1;
    }

    if (!OPT_LAZY_SORT) sort_moves(scored, count);
    if (depth <= LOOK_AHEAD) {
        if (OPT_LAZY_SORT) sort_moves(scored, count);
        for (int i = 0; i < count; i++) {
            int move = scored[i] & 127;
            th->probes++;
            if (known_good(mine, theirs, my_dead, their_dead, closed, move, beta LATE_ARGS(th))) {
                store(e, f, beta, high, move, depth);
                if (root_move) *root_move = move;
                return beta;
            }
        }
    }
    int at = low > alpha ? low : alpha, best = -2, best_move = -1;
#if OPT_TEAM
    // A move another thread is on is left for later: its answer may be in the table by then.
    int share = team_size > 1 && depth <= TEAM_UPTO, first_look = count;
#endif
    for (int i = 0; i < count; i++) {
        if (OPT_LAZY_SORT && i == 1) sort_moves(scored, count);    // the first move usually cuts
        int move = (i || !OPT_LAZY_SORT ? scored[i] : top) & 127, b = move / 9, c = move % 9, bit = 1 << b;
#if OPT_TEAM
        u64 mark = 0;
        if (share) {
            mark = f.h ^ (u64)(move + 1) * 0xD6E8FEB86659FD93ULL;
            if (i && i < first_look && is_busy(mark)) {
                scored[count++] = scored[i];
                scored[i] = SKIPPED;
                continue;
            }
            set_busy(mark);
        }
#endif
        Sq nm = mine, nt = theirs;
        add_bits(&nm, b, 1ULL << c);
        int new_won = my_won, new_closed = closed, dead = my_dead, other_dead = their_dead;
        int m = board_of(nm, b), t = board_of(theirs, b);
        if (WINS[m]) {
            new_won |= bit; new_closed |= bit; other_dead |= bit;
            add_bits(&nm, b, FULL);                     // all mine
            if (b < 7) nt.lo &= ~((u64)FULL << 9 * b);
            else nt.hi &= ~((u64)FULL << 9 * (b - 7));
        } else if ((m | t) == FULL) {
            new_closed |= bit; dead |= bit; other_dead |= bit;
            add_bits(&nm, b, FULL);                     // drawn: set for both
            add_bits(&nt, b, FULL);
        } else if (!WINS[FULL & ~m]) {
            other_dead |= bit;
        }
        int value = 0, level = th->ply++;
#if REPLY_HISTORY
        th->path[level + 2] = move;
#endif
        if (level < LEVELS) { th->at_move[level] = i; th->move_count[level] = count; }
        if (WINS[FULL & ~dead] || WINS[FULL & ~other_dead])
            value = -search(th, nt, nm, other_dead, dead, their_won, new_won, new_closed,
                            new_closed >> c & 1 ? -1 : c, -beta, -at, NULL);
        th->ply = level;
#if OPT_TEAM
        if (mark) end_busy(mark);
#endif
        if (th->stopped) return 0;      // don't store half-finished results
        if (value > best) {
            best = value; best_move = move;
            if (value > at) {
                at = value;
                if (at >= beta) {
                    *killer = move;
#if OPT_HISTORY
                    int by = history_weight(depth);
                    history_add(&history[move], by);
#if REPLY_HISTORY
                    history_add(&answers[move], by);
                    history_add(&follows[move], by);
#endif
                    for (int j = 0; j < i; j++) {      // tried, no cutoff
#if OPT_TEAM
                        if (scored[j] == SKIPPED) continue;
#endif
                        history_add(&history[scored[j] & 127], -by);
#if REPLY_HISTORY
                        history_add(&answers[scored[j] & 127], -by);
                        history_add(&follows[scored[j] & 127], -by);
#endif
                    }
#endif
#ifdef UTTT_TRAIN
                    if (i && depth <= train_depth) {    // the earlier moves were mistakes
                        learn(&parts[move], i < 4 ? i : 4);
                        for (int j = 0; j < i && j < 4; j++) learn(&parts[scored[j] & 127], -1);
                    }
#endif
                    break;
                }
            }
        }
    }

    if (best >= beta) low = best;
    else if (best <= alpha || best <= low) high = best;
    else low = high = best;
    store(e, f, low, high, best_move, depth);
    if (root_move) *root_move = best_move;
    return best;
}

// ---- library interface ----

// Zeroed, cache-line aligned table.
static int new_table(u64 n) {
    void *memory = calloc(n * 2 * sizeof *table + 63, 1);
    if (!memory) return 0;
    free(table_memory);
    table_memory = memory;
    table = (Entry *)(((uintptr_t)memory + 63) & ~(uintptr_t)63);
    return 1;
}

// Room for `entries` positions (16 bytes each). 0 on failure.
EXPORT int uttt_init(u64 entries) {
    init_tables();
    u64 n = 1;
    while (n * 2 < entries) n *= 2;
    if (!new_table(n)) {
        free(table_memory);
        table_memory = NULL;
        table = NULL;
    }
    buckets = table ? n : 0;
    return table != NULL;
}

// Forget every position: move to a new generation, wiping only when they run out.
EXPORT void uttt_clear(void) {
    generation += GEN_ONE;
    if (generation > GEN_MASK) {
        memset(small_table, 0, sizeof small_table);
#if OPT_OWN_SMALL
        for (int i = 0; i < OWN_TABLES; i++)
            if (own_tables[i]) memset(own_tables[i], 0, (2 << ALONE_BITS) * sizeof(Entry));
#endif
        if (table) memset(table, 0, buckets * 2 * sizeof *table);
        generation = GEN_ONE;
    }
}

#if OPT_TEAM
// Call with the number of threads before a team search, and with 0 after it.
EXPORT void uttt_team(int threads) {
    memset(busy, 0, sizeof busy);
    team_size = threads;
}
#endif

EXPORT void uttt_abort(int on) {
    __atomic_store_n(&abort_all, on, __ATOMIC_RELAXED);
}

// Work since last call (move lists, lookaheads), then reset.
EXPORT void uttt_work(u64 *out) {
    out[0] = thread.expanded;
    out[1] = thread.probes;
    thread.expanded = thread.probes = 0;
}

// uttt_work() without the reset.
EXPORT void uttt_peek(u64 *out) {
    out[0] = thread.expanded;
    out[1] = thread.probes;
}

// Set WEIGHTS. 0 if count is wrong.
// A smaller table suits many separate solves; a bigger one, threads sharing a solve.
EXPORT void uttt_set_shared(int shared) {
    small_mask = (1ULL << (shared ? SMALL_BITS : ALONE_BITS)) - 1;
#if OPT_OWN_SMALL
    sharing = shared;
#endif
}

EXPORT int uttt_set_weights(const int16_t *values, int count) {
    if (count != WEIGHTS) return 0;
    memcpy(weights, values, sizeof weights);
    return 1;
}

#ifdef UTTT_TRAIN
EXPORT void uttt_get_weights(int16_t *values) { memcpy(values, weights, sizeof weights); }
EXPORT void uttt_train_depth(int filled) { train_depth = filled; }
#endif

EXPORT void uttt_new_solve(void) {
    for (int i = 0; i < 20; i++) thread.killers[i] = -1;
#if REPLY_HISTORY
    thread.history_of = 0;      // no generation is 0, so history is wiped
#endif
}

// -2 if callback() stopped it.
EXPORT int uttt_search(u64 mine_lo, u64 mine_hi, u64 theirs_lo, u64 theirs_hi,
                       int my_dead, int their_dead, int my_won, int their_won,
                       int closed, int target, int alpha, int beta,
                       int (*callback)(void), int *move, u64 *searched) {
    Sq mine = {mine_lo, mine_hi}, theirs = {theirs_lo, theirs_hi};
    Thread *th = my_thread();
    th->check = callback;
    th->stopped = 0;
    th->nodes = 0;
    th->ply = 0;
    th->root_beta = beta;
#if REPLY_HISTORY
    if (th->history_of != generation) {             // a new solve starts fresh
        th->history_of = generation;
        memset(th->history, 0, sizeof th->history);
        memset(reply_tables, 0, sizeof reply_tables);
    }
    th->answers = reply_tables[0];
    th->follows = reply_tables[1];
    th->path[0] = th->path[1] = 81;
#elif OPT_HISTORY
    memset(th->history, 0, sizeof th->history);     // each question starts fresh
#endif
    *move = -1;
#if OPT_OWN_SMALL
    th->late = small_table;         // the shared one, if none of our own can be had
    th->late_mask = small_mask;
    int own = -1;
    if (sharing)
        for (int i = 0; i < OWN_TABLES; i++)
            if (!__atomic_exchange_n(&own_taken[i], 1, __ATOMIC_ACQUIRE)) {
                if (!own_tables[i]) {       // on a cache line boundary; kept until exit
                    void *memory = calloc((2 << ALONE_BITS) * sizeof(Entry) + 63, 1);
                    if (memory) own_tables[i] = (Entry *)(((uintptr_t)memory + 63) & ~(uintptr_t)63);
                }
                if (own_tables[i]) {
                    th->late = own_tables[i];
                    th->late_mask = (1ULL << ALONE_BITS) - 1;
                }
                own = i;
                break;
            }
#endif
    int result = search(th, mine, theirs, my_dead, their_dead, my_won, their_won,
                        closed, target, alpha, beta, move);
#if OPT_OWN_SMALL
    if (own >= 0) __atomic_store_n(&own_taken[own], 0, __ATOMIC_RELEASE);
#endif
    *searched = th->nodes;
    return th->stopped ? -2 : result;
}

// Progress 0..1. *question: 1 = win?, 2 = draw?. Call from check().
EXPORT double uttt_done(int *question) {
    double done = 0, weight = 1;
    Thread *th = &thread;
    for (int i = 0; i < th->ply && i < LEVELS; i++) {
        done += weight * th->at_move[i] / th->move_count[i];
        weight /= th->move_count[i];
    }
    *question = th->root_beta == 0 ? 2 : 1;
    return done;
}

// ---- random candidates for hardPos.py ----

typedef struct { int marks[2][9], won[2], closed, player, target, winner; } Board;

static void board_play(Board *g, int b, int c) {
    int p = g->player;
    g->marks[p][b] |= 1 << c;
    if (WINS[g->marks[p][b]]) {
        g->won[p] |= 1 << b;
        g->closed |= 1 << b;
        if (WINS[g->won[p]]) g->winner = p;
    } else if ((g->marks[0][b] | g->marks[1][b]) == FULL)
        g->closed |= 1 << b;
    g->target = g->closed >> c & 1 ? -1 : c;
    g->player = p ^ 1;
}

static u64 draw(u64 *state, u64 n) {        // 0 to n - 1
    u64 x = *state;
    x ^= x << 13; x ^= x >> 7; x ^= x << 17;
    *state = x;
    return x % n;
}

// Like repeat_key(): smallest over the 8 symmetries.
static void board_key(const Board *g, const int *perms, int *key) {
    for (int s = 0; s < 8; s++) {
        const int *perm = perms + s * 9;
        int turned[11];
        for (int b = 0; b < 9; b++) {
            int value = 1 << 18 | (g->won[0] >> b & 1) | (g->won[1] >> b & 1) << 1;
            if (!(g->closed >> b & 1)) {
                value = 0;
                for (int c = 0; c < 9; c++)
                    value |= (g->marks[0][b] >> c & 1) << perm[c]
                           | (g->marks[1][b] >> c & 1) << (perm[c] + 9);
            }
            turned[perm[b]] = value;
        }
        turned[9] = g->target < 0 ? -1 : perm[g->target];
        turned[10] = g->player;
        int i = 0;
        if (s) while (i < 11 && turned[i] == key[i]) i++;
        if (!s || (i < 11 && turned[i] < key[i])) memcpy(key, turned, sizeof turned);
    }
}

// As features().
static void board_features(const Board *g, int *f) {
    int open = 0, live[2] = {0, 0}, threats[2] = {0, 0}, me = g->player;
    for (int b = 0; b < 9; b++) {
        if (g->closed >> b & 1) continue;
        open++;
        for (int p = 0; p < 2; p++) {
            int theirs = g->marks[p ^ 1][b];
            live[p] += WINS[FULL & ~theirs];
            threats[p] += FILLED[COMPLETES[g->marks[p][b]] & ~theirs];
        }
    }
    int values[9] = {1, open, live[me], live[me ^ 1], threats[me], threats[me ^ 1],
                     FILLED[g->won[me]], FILLED[g->won[me ^ 1]], g->target < 0};
    memcpy(f, values, sizeof values);
}

// `tries` attempts at `empties` open; returns hits. parents: `count` games of 81 slots.
// Each hit: 81 moves, length, 11 key and 9 feature numbers.
EXPORT int uttt_candidates(const int *parents, const int *sizes, int count, int empties,
                           double fresh, int tries, const int *perms, u64 *state,
                           int *moves, int *lengths, int *keys, int *features) {
    init_tables();
    int hits = 0;
    for (int t = 0; t < tries; t++) {
        Board g = {.target = -1, .winner = -1};
        int *out = moves + hits * 81, n = 0;
        if (count && draw(state, 1000000) >= (u64)(fresh * 1000000)) {
            int k = (int)draw(state, count), keep = sizes[k] - 1 - (int)draw(state, 16);
            for (; n < keep; n++) {
                out[n] = parents[k * 81 + n];
                board_play(&g, out[n] / 9, out[n] % 9);
            }
        }
        int left = 0;
        for (int b = 0; b < 9; b++)
            if (!(g.closed >> b & 1)) left += 9 - FILLED[g.marks[0][b] | g.marks[1][b]];
        while (left > empties && g.winner < 0 && g.closed != FULL) {
            int legal[81], options = 0;
            for (int b = 0; b < 9; b++) {
                if (g.closed >> b & 1 || (g.target >= 0 && b != g.target)) continue;
                for (int m = FULL & ~(g.marks[0][b] | g.marks[1][b]); m; m &= m - 1)
                    legal[options++] = b * 9 + low_bit(m);
            }
            int move = legal[draw(state, options)], b = move / 9;
            board_play(&g, b, move % 9);
            out[n++] = move;
            left--;
            if (g.closed >> b & 1) left -= 9 - FILLED[g.marks[0][b] | g.marks[1][b]];
        }
        if (g.winner >= 0 || g.closed == FULL || left != empties) continue;
        lengths[hits] = n;
        board_key(&g, perms, keys + hits * 11);
        board_features(&g, features + hits * 9);
        hits++;
    }
    return hits;
}

// ---- rate_moves.py's lookahead ----

#define AHEAD_WIN 1000000
#define AHEAD_NEAR (AHEAD_WIN - 1000)
#ifndef AHEAD                   // lookahead table entries (32 bytes each)
#define AHEAD (1 << 22)
#endif
// Key in a, b, c (c = 0: empty). packed from low: low, high (21 bits), move + 1 (7), tag (15).
typedef struct { u64 a, b, c, packed; } Ahead;
static Ahead *ahead;

// As evaluate().
static int guess_value(const Board *g) {
    static const int lines[8] = {0007, 0070, 0700, 0111, 0222, 0444, 0421, 0124};
    static const int value[9] = {3, 2, 3, 2, 4, 2, 3, 2, 3}, line_worth[4] = {5, 60, 300, 0};
    int total[2] = {0, 0}, drawn = g->closed & ~(g->won[0] | g->won[1]);
    for (int p = 0; p < 2; p++) {
        int blocked = g->won[p ^ 1] | drawn;
        for (int i = 0; i < 8; i++)
            if (!(lines[i] & blocked)) total[p] += line_worth[FILLED[lines[i] & g->won[p]]];
        for (int b = 0; b < 9; b++) {
            if (g->won[p] >> b & 1) total[p] += 40 * value[b];
            if (g->closed >> b & 1) continue;
            int threats = COMPLETES[g->marks[p][b]] & ~g->marks[p ^ 1][b];
            total[p] += value[b] * (6 * FILLED[threats] + FILLED[g->marks[p][b]]);
        }
    }
    int me = g->player;
    return total[me] - total[me ^ 1] + (g->target < 0 ? 40 : 0);
}

static __thread int ahead_killer[82][2], ahead_history[2][81];

// Where each cell goes under each symmetry, and back.
static uint8_t turn_to[8][9], turn_from[8][9];
static uint16_t turned[8][512];
#define TURN_MARKS 8        // only worth it early

static void init_turns(void) {
    if (turned[7][FULL]) return;
    for (int s = 0; s < 8; s++) {
        for (int i = 0; i < 9; i++) {
            int x = i % 3, y = i / 3, t;
            if (s & 1) x = 2 - x;
            if (s & 2) y = 2 - y;
            if (s & 4) { t = x; x = y; y = t; }
            turn_to[s][i] = (uint8_t)(y * 3 + x);
            turn_from[s][y * 3 + x] = (uint8_t)i;
        }
        for (int m = 0; m < 512; m++)
            for (int i = 0; i < 9; i++)
                if (m >> i & 1) turned[s][m] |= 1 << turn_to[s][i];
    }
}

// `unknown`: value of unfinished lines for `mover` (0 = evaluate).
static int look(const Board *g, int depth, int alpha, int beta, int mover, int unknown) {
    if (g->winner >= 0) return -AHEAD_WIN;
    if (g->closed == FULL) return 0;
    if (depth == 0)
        return !unknown ? guess_value(g) : g->player == mover ? unknown : -unknown;

    u64 key[3] = {0, 0, 0}, v[9];
    int marks = 0, turn = 0;
    for (int b = 0; b < 9; b++) {
        v[b] = g->closed >> b & 1
             ? 1 << 18 | (g->won[0] >> b & 1) | (g->won[1] >> b & 1) << 1
             : g->marks[0][b] | g->marks[1][b] << 9;
        key[b / 3] |= v[b] << 19 * (b % 3);
        marks += FILLED[g->marks[0][b] | g->marks[1][b]];
    }
    key[2] |= (u64)(g->target + 1) << 57 | (u64)g->player << 61 | 1ULL << 62;
    // early mirrored positions share entries
    if (marks <= TURN_MARKS && depth >= 3)
        for (int s = 1; s < 8; s++) {
            u64 other[3] = {0, 0, 0};
            for (int b = 0; b < 9; b++) {
                int from = turn_from[s][b];
                u64 w = v[from];
                if (!(g->closed >> from & 1))
                    w = turned[s][g->marks[0][from]] | (u64)turned[s][g->marks[1][from]] << 9;
                other[b / 3] |= w << 19 * (b % 3);
            }
            other[2] |= (u64)(g->target < 0 ? 0 : turn_to[s][g->target] + 1) << 57
                      | (u64)g->player << 61 | 1ULL << 62;
            if (other[2] < key[2] || (other[2] == key[2] && (other[1] < key[1]
                || (other[1] == key[1] && other[0] < key[0])))) {
                memcpy(key, other, sizeof key);
                turn = s;
            }
        }
    u64 extra = (u64)depth << 2 | (unknown > 0 ? 2 : unknown < 0 ? 1 : 0);
    u64 hash = ((key[0] * 0x9E3779B97F4A7C15ULL ^ key[1]) * 0xC2B2AE3D27D4EB4FULL ^ key[2])
               * 0x165667B19E3779F9ULL + (extra & 3) * 0x27D4EB2F165667C5ULL;
    Ahead *e = &ahead[(hash ^ hash >> 29) & (AHEAD - 1)];
    int tag = (int)extra << 1 | mover;
    int low = -AHEAD_WIN, high = AHEAD_WIN, first = -1;
    // move helps at any depth; bounds need same depth and side
    if (e->a == key[0] && e->b == key[1] && e->c == key[2] && ((int)(e->packed >> 49) >> 1 & 3) == (int)(extra & 3)) {
        first = (int)(e->packed >> 42 & 127) - 1;
        if (first >= 0 && turn) first = turn_from[turn][first / 9] * 9 + turn_from[turn][first % 9];
        if ((int)(e->packed >> 49) == tag) {
            low = (int)(e->packed & 0x1FFFFF) - AHEAD_WIN;
            high = (int)(e->packed >> 21 & 0x1FFFFF) - AHEAD_WIN;
            if (low >= beta || low == high) return low;
            if (high <= alpha) return high;
        }
    }

    int moves[81], count = 0, p = g->player;
    for (int b = 0; b < 9; b++) {
        if (g->closed >> b & 1 || (g->target >= 0 && b != g->target)) continue;
        for (int m = FULL & ~(g->marks[0][b] | g->marks[1][b]); m; m &= m - 1)
            moves[count++] = b * 9 + low_bit(m);
    }
    // order: last best, board wins, others' cutoffs
    int order[81], rank[81], n = 0;
    for (int i = 0; i < count; i++) {
        int m = moves[i], b = m / 9, c = m % 9;
        int score = m == first ? 1 << 30
                  : (COMPLETES[g->marks[p][b]] >> c & 1) << 29
                    | (m == ahead_killer[depth][0]) << 28 | (m == ahead_killer[depth][1]) << 27;
        if (!score) score = ahead_history[p][m] - ((g->closed >> c & 1) << 26) + (1 << 26);
        int j = n++;
        while (j && rank[j - 1] < score) { rank[j] = rank[j - 1]; order[j] = order[j - 1]; j--; }
        rank[j] = score; order[j] = m;
    }

    int best = -AHEAD_WIN - 1, best_move = first, floor = alpha;
    for (int i = 0; i < n; i++) {
        Board next = *g;
        board_play(&next, order[i] / 9, order[i] % 9);
        // Null-window first; full search only if it beats the best.
        int ceiling = i && depth > 2 && floor + 1 < beta ? floor + 1 : beta, value;
        for (;;) {
            value = -look(&next, depth - 1, -ceiling - (ceiling > AHEAD_NEAR) + (ceiling < -AHEAD_NEAR),
                          -floor - (floor > AHEAD_NEAR) + (floor < -AHEAD_NEAR), mover, unknown);
            value -= (value > AHEAD_NEAR) - (value < -AHEAD_NEAR);
            if (ceiling == beta || value < ceiling || value >= beta) break;
            ceiling = beta;
        }
        if (value > best) { best = value; best_move = order[i]; }
        if (value > floor) floor = value;
        if (floor >= beta) {
            if (ahead_killer[depth][0] != order[i]) {
                ahead_killer[depth][1] = ahead_killer[depth][0];
                ahead_killer[depth][0] = order[i];
            }
            if (ahead_history[p][order[i]] < 1 << 24) ahead_history[p][order[i]] += depth * depth;
            break;
        }
    }
    if (best <= alpha) high = best;
    else if (best >= beta) low = best;
    else low = high = best;
    int kept = best_move;
    if (kept >= 0 && turn) kept = turn_to[turn][kept / 9] * 9 + turn_to[turn][kept % 9];
    *e = (Ahead){key[0], key[1], key[2], (u64)(low + AHEAD_WIN) | (u64)(high + AHEAD_WIN) << 21
                 | (u64)(kept + 1) << 42 | (u64)tag << 49};
    return best;
}

// Value for the mover (24 board numbers). 0 if out of memory.
EXPORT int uttt_lookahead(const int *state, int depth, int mover, int unknown, int *value) {
    init_tables();
    init_turns();
    if (!ahead && !(ahead = calloc(AHEAD, sizeof *ahead))) return 0;
    Board g;
    memcpy(&g, state, sizeof g);
    *value = look(&g, depth, -AHEAD_WIN, AHEAD_WIN, mover, unknown);
    return 1;
}

// Windowed: outside it, the value is only a bound.
EXPORT int uttt_lookwindow(const int *state, int depth, int alpha, int beta, int *value) {
    init_tables();
    init_turns();
    if (!ahead && !(ahead = calloc(AHEAD, sizeof *ahead))) return 0;
    Board g;
    memcpy(&g, state, sizeof g);
    *value = look(&g, depth, alpha, beta, 0, 0);
    return 1;
}

// ---- shorten search: fewer board digits ----

#define SEEN (1 << 21)
// dead end: fingerprint, failed budget + 1 from bit 40
typedef Entry Seen;

typedef struct {
    int left[2][9], placed[2][9], spare[18];    // see shorten.py
    int won[2], closed, shortfall, total, count, goal_target, shuffle, out_of_time;
    long long cap;
    u64 random;
    double deadline;
    int *moves;
    Seen *seen;
} Short;

static double now(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec + t.tv_nsec / 1e9;
}

static int place(Short *s, int player, int target, int budget) {
    if (s->count == s->total) return target == s->goal_target;
    int need = s->shortfall;
    if (target < 0) need = need ? need : 1;
    else if (s->spare[target * 2 + player] > 0) need--;
    if (need > budget) return 0;

    u64 a = 0, b_key = 0, c_key = (u64)(target + 1) << 36;
    for (int b = 0; b < 7; b++) {
        a |= (u64)s->left[0][b] << 9 * b;
        b_key |= (u64)s->left[1][b] << 9 * b;
    }
    c_key |= (u64)(s->left[0][7] | s->left[0][8] << 9)
           | (u64)(s->left[1][7] | s->left[1][8] << 9) << 18;
    Print f = fingerprint(a, b_key, c_key);
    Seen *seen = &s->seen[f.h & (SEEN - 1)];
    if (seen->check == f.h && (seen->data & KEY_MASK) == f.extra
        && (int)(seen->data >> 40) - 1 >= budget) return 0;

    if (--s->cap < 0 || (!(s->cap & 255) && (now() > s->deadline || LOAD(abort_all)))) {
        s->out_of_time = 1;
        return 0;
    }

    int other = player ^ 1, rest = budget - (target < 0), n = 0, order[81];
    double ranks[81];
    for (int b = 0; b < 9; b++) {
        if ((target >= 0 && b != target) || (s->closed >> b & 1)) continue;
        for (int cells = s->left[player][b]; cells; cells &= cells - 1) {
            int c = low_bit(cells);
            int marks = s->placed[player][b] | 1 << c, wins = WINS[marks];
            if (wins) {
                // closing board must be complete
                if ((s->left[player][b] ^ 1 << c) || s->left[other][b]) continue;
                if (WINS[s->won[player] | 1 << b] && s->count + 1 < s->total) continue;
            }
            int shut = (s->closed >> c & 1)
                || (c == b && (wins || (marks | s->placed[other][b]) == FULL));
            double rank = (s->spare[c * 2 + other] >= 0) - (s->spare[b * 2 + player] > 0)
                          + (shut || s->spare[c * 2 + other] < 0) * 0.5;
            if (s->shuffle) {
                s->random ^= s->random << 13;
                s->random ^= s->random >> 7;
                s->random ^= s->random << 17;
                rank += (s->random >> 11) * (1.5 / 9007199254740992.0);
            }
            int i = n++;
            while (i && ranks[i - 1] > rank) {
                ranks[i] = ranks[i - 1]; order[i] = order[i - 1]; i--;
            }
            ranks[i] = rank; order[i] = b * 9 + c;
        }
    }

    for (int i = 0; i < n; i++) {
        int b = order[i] / 9, c = order[i] % 9;
        int out = b * 2 + player, into = c * 2 + other;
        int old_short = s->shortfall, old_closed = s->closed, old_won = s->won[player];
        s->shortfall -= s->spare[out] > 0;
        s->spare[out]--;
        s->shortfall += s->spare[into] >= 0;
        s->spare[into]++;
        s->left[player][b] ^= 1 << c;
        s->placed[player][b] |= 1 << c;
        if (WINS[s->placed[player][b]]) {
            s->won[player] |= 1 << b;
            s->closed |= 1 << b;
        } else if ((s->placed[0][b] | s->placed[1][b]) == FULL) s->closed |= 1 << b;
        s->moves[s->count++] = order[i];
        int found = place(s, other, s->closed >> c & 1 ? -1 : c, rest);
        if (!found) s->count--;
        s->placed[player][b] ^= 1 << c;
        s->left[player][b] ^= 1 << c;
        s->spare[into]--;
        s->spare[out]++;
        s->shortfall = old_short;
        s->closed = old_closed;
        s->won[player] = old_won;
        if (found) return 1;
        if (s->out_of_time) return 0;
    }
    seen->check = f.h;
    seen->data = f.extra | (u64)(budget + 1) << 40;
    return 0;
}

// Board digits needed.
static int board_digits(const int *moves, int total) {
    int marks[2][9] = {{0}}, closed = 0, target = -1, digits = 0;
    for (int i = 0; i < total; i++) {
        int b = moves[i] / 9, c = moves[i] % 9, p = i & 1;
        digits += target < 0;
        marks[p][b] |= 1 << c;
        if (WINS[marks[p][b]] || (marks[0][b] | marks[1][b]) == FULL) closed |= 1 << b;
        target = closed >> c & 1 ? -1 : c;
    }
    return digits;
}

// marks: X's boards, then O's. Seeks under `limit` digits.
// 1: fewest found. 2: fewer found, timed out. 0: none. -1: timed out. -2: no memory.
EXPORT int uttt_shorten(const int *marks, int goal_target, int limit, double seconds, int *moves) {
    init_tables();
    Short s = {0};
    s.goal_target = goal_target;
    s.moves = moves;
    for (int p = 0; p < 2; p++)
        for (int b = 0; b < 9; b++) {
            s.left[p][b] = marks[p * 9 + b];
            for (int c = 0; c < 9; c++)
                if (s.left[p][b] >> c & 1) {
                    s.total++;
                    s.spare[b * 2 + p]++;
                    s.spare[c * 2 + (p ^ 1)]--;
                }
        }
    for (int i = 0; i < 18; i++) if (s.spare[i] > 0) s.shortfall += s.spare[i];
    if (!s.total) return 0;
    s.seen = calloc(SEEN, sizeof *s.seen);
    if (!s.seen) return -2;
    s.random = 0x123456789ULL;
    s.deadline = now() + seconds;

    int trial[81];
    s.moves = trial;
    // Alternates the lowest untried length with best - 1, so savings are kept early.
    int low = s.shortfall > 1 ? s.shortfall : 1, high = limit, found = 0;
    double attempt[2] = {2000, 2000};
    for (int turn = 0; low < high; turn++) {
        int top = (turn & 1) && high - 1 > low, budget = top ? high - 1 : low;
        s.cap = (long long)attempt[top];
        s.out_of_time = 0;
        s.shuffle = turn > 1;
        s.count = 0;
        if (place(&s, 0, -1, budget)) {
            found = 1;
            high = board_digits(trial, s.total);
            memcpy(moves, trial, s.total * sizeof *moves);
        } else if (s.out_of_time) {
            attempt[top] *= 1.3;
        } else if (top) {
            low = high;             // nothing under the best so far
        } else {
            low++;
            attempt[0] = 2000;
        }
        if (now() > s.deadline || LOAD(abort_all)) break;     // uttt_abort(1) stops it
    }
    int result = found ? (low >= high ? 1 : 2) : (low >= high ? 0 : -1);
    free(s.seen);
    return result;
}

// ---- command line program ----
#ifndef UTTT_LIB
static int marks[2][9], won[2], closed, player, target = -1, winner = -1;

static int legal(int b, int c) {
    return winner < 0 && !(closed >> b & 1) && (target < 0 || b == target)
        && !((marks[0][b] | marks[1][b]) >> c & 1);
}

static void play(int b, int c) {
    marks[player][b] |= 1 << c;
    if (WINS[marks[player][b]]) {
        won[player] |= 1 << b; closed |= 1 << b;
        if (WINS[won[player]]) winner = player;
    } else if ((marks[0][b] | marks[1][b]) == FULL) closed |= 1 << b;
    target = closed >> c & 1 ? -1 : c;
    player ^= 1;
}

// One digit per move, plus the board when free.
static int read_code(const char *s) {
    while (*s) {
        if (*s < '1' || *s > '9') return 0;
        int b = target;
        if (b < 0) { b = *s++ - '1'; if (*s < '1' || *s > '9') return 0; }
        int c = *s++ - '1';
        if (!legal(b, c)) return 0;
        play(b, c);
    }
    return 1;
}

int main(int argc, char **argv) {
    init_tables();
    if (argc != 2) { fprintf(stderr, "usage: uttt CODE\n"); return 1; }
    if (!read_code(argv[1])) { fprintf(stderr, "illegal or malformed code\n"); return 1; }
    if (winner >= 0 || closed == FULL) { puts("This game is already over."); return 0; }
    if (!uttt_init(1 << 23)) { fprintf(stderr, "not enough memory\n"); return 1; }

    int p = player, dead[2] = {0, 0};
    Sq s[2] = {{0, 0}, {0, 0}};
    for (int b = 0; b < 9; b++)
        for (int q = 0; q < 2; q++) {
            if (closed >> b & 1) {
                if (!(won[q ^ 1] >> b & 1)) add_bits(&s[q], b, FULL);
                if (!(won[q] >> b & 1)) dead[q] |= 1 << b;
            } else {
                add_bits(&s[q], b, marks[q][b]);
                if (!WINS[FULL & ~marks[q ^ 1][b]]) dead[q] |= 1 << b;
            }
        }

    uttt_new_solve();
    clock_t start = clock();
    u64 total = 0, searched;
    int goal, move = -1, result = -1;
    for (goal = 1; goal >= 0; goal--) {     // can I win? if not, can I draw?
        int value = uttt_search(s[p].lo, s[p].hi, s[p ^ 1].lo, s[p ^ 1].hi,
                                dead[p], dead[p ^ 1], won[p], won[p ^ 1], closed, target,
                                goal - 1, goal, NULL, &move, &searched);
        total += searched;
        if (value >= goal) { result = goal; break; }
        move = -1;
    }
    for (int i = 0; move < 0 && i < 81; i++) if (legal(i / 9, i % 9)) move = i;
    printf("%c %s\nbest move: board %d, square %d\n%.3f s, %llu positions\n",
           "XO"[p], result == 1 ? "wins" : result == 0 ? "draws" : "loses",
           move / 9 + 1, move % 9 + 1, (double)(clock() - start) / CLOCKS_PER_SEC,
           (unsigned long long)total);
    return 0;
}
#endif
