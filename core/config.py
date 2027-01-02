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
small_table_mb: int = 4     # table for late positions when threads share a solve: 1, 2, 4, 8 or 16
small_table_alone_mb: int = 1   # the same, for a solve on one thread (hardPos.py runs many)
blockers: bool = False      # marks on no winnable line count as the same position (slower so far)
blockers_upto: int = 81     # only do that up to this many filled
closed_boards: bool = False # ignore who won a board that can't help its winner
four_way: bool = False      # new: 4 table entries per slot instead of 2
history: bool = False       # new: try moves that cut off before first (much faster here)
side_killers: bool = False  # new: each side remembers its own cutoff moves
team_search: bool = True   # new: cores search one position together (faster on 2 cores here)
team_upto: int = 58         # with it, cores split moves below positions with up to this many filled
own_small_table: bool = True   # new: cores sharing a solve each keep their own late-position table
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
