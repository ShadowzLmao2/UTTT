simplify_table: bool  = False # if True, makes the table take up less space
ask_to_import: bool   = False # if True, asks the user if they want to import a game
x_and_o_numbers: bool = False # if True, O plays first and X plays 
track_moves: bool     = True # if True, it tracks all moves played
display_moves: bool   = False # if True, displays all tracked moves at the end of the game
auto_draw: bool  = False # if True, ends the game as a draw once nobody can win (A in the GUI)
stop_at_win: bool = True # if True, the GUI stops checking other moves once it finds a win
save_evaluations: bool = True # if True, the GUI keeps its solved results in a file between runs
github_evaluations: str = "" # "yourname/repository" to keep the GUI's results on GitHub (see play_window.py)


# Openings the computer player in the GUI follows, written as moves from the start of
# the game (both players), in the README's notation. While the game so far matches the
# start of a line, the computer plays that line's next move. The first match wins, so
# put the line you like best first. Example, which opens in the centre:
#     ai_openings: list[str] = ["55"]        (board 5, square 5)
ai_openings: list[str] = []
