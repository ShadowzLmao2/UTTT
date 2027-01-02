simplify_table: bool  = False # smaller table
ask_to_import: bool   = False # ask whether to import a game
x_and_o_numbers: bool = False # O moves first
track_moves: bool     = True # track all moves
display_moves: bool   = False # show the moves after the game
auto_draw: bool  = False # draw once nobody can win (A in GUI)
main_menu: bool = True # GUI starts on a menu (False: straight to the board)
stop_at_win: bool = True # GUI stops checking once it finds a win
save_evaluations: bool = True # GUI saves solved results
github_evaluations: str = "" # "yourname/repository" for GUI results (see gui.py)
small_optimizations: bool = True # small speedups that need no extra memory
more_cache: bool = False # remember repeated results: more memory, slightly faster


# C solver speed-ups. After changing one, run: python run/build_solver.py
# Time them all with: python run/benchmark.py --speedups
lazy_sort: bool = True      # tested (with the next two): 23% faster
split_scoring: bool = True  # tested
hide_tls: bool = True       # tested; only matters on Linux
history: bool = True        # try moves that cut off before first: about 1.5x to 2x
reply_history: bool = True  # also by the last two moves, kept for a whole solve: about 1.4x more
own_small_table: bool = True    # cores sharing a solve keep their own late table: about 1.4x
small_table_mb: int = 4     # shared late table (only used with own_small_table off): 1, 2, 4, 8, 16
small_table_alone_mb: int = 1   # late table of one thread (with own_small_table, of each)
look_ahead: int = 65        # check the table for a winning reply up to this many filled (0: never)
small_from: int = 59        # fuller positions than this use the late table (tested: was 63)
# no gain so far, so off
team_search: bool = False   # cores search one position together instead of splitting replies
team_upto: int = 58         # with it, cores split moves below positions with up to this many filled
side_killers: bool = False  # each side remembers its own cutoff moves (nothing more with history)
blockers: bool = False      # marks on no winnable line count as the same position (slower)
blockers_upto: int = 81     # only do that up to this many filled
closed_boards: bool = False # ignore who won a board that can't help its winner (slower)
four_way: bool = False      # 4 table entries per slot instead of 2 (slower)


# Moves the GUI's computer follows, from the start, in README notation. First match wins.
# E.g. ai_openings: list[str] = ["55"]   (board 5, square 5)
ai_openings: list[str] = []
