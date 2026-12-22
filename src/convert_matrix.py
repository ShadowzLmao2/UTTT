# Turn and mirror grids stored as lists of lists. Each function returns a new grid.

def rotateCWMatrix(matrix: list[list[int]]) -> list[list[int]]:
    return [[matrix[8-j][i] for j in range(9)] for i in range(9)]

def rotateCCWMatrix(matrix: list[list[int]]) -> list[list[int]]:
    return [[matrix[j][8 - i] for j in range(9)] for i in range(9)]

def flipUpMatrix(matrix: list[list[int]]) -> list[list[int]]:
    return [[matrix[8-i][j] for j in range(9)] for i in range(9)]

def flipRightMatrix(matrix: list[list[int]]) -> list[list[int]]:
    return [[matrix[i][8-j] for j in range(9)] for i in range(9)]

# Despite the name, this mirrors a 3x3 grid (reverses each inner list).
def rotateSmall(matrix: list[list[int]]) -> list[list[int]]:
    return [[matrix[i][2-j] for j in range(3)] for i in range(3)]
