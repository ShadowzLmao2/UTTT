simplify_table: bool  = False # smaller table
ask_to_import: bool   = False # ask whether to import a game
x_and_o_numbers: bool = False # O moves first
track_moves: bool     = True # track all moves
display_moves: bool   = False # show the moves after the game
auto_draw: bool  = False # draw once nobody can win (A in GUI)
stop_at_win: bool = True # GUI stops checking once it finds a win
save_evaluations: bool = True # GUI saves solved results
github_evaluations: str = "" # "yourname/repository" for GUI results (see gui.py)
small_optimizations: bool = True # small speedups that need no extra memory
more_cache: bool = False # remember repeated results: more memory, slightly faster


# Moves the GUI's computer follows, from the start, in README notation. First match wins.
# E.g. ai_openings: list[str] = ["55"]   (board 5, square 5)
ai_openings: list[str] = []
