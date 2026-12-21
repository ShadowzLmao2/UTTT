def rotateCWMatrix(matrix):
    return [[matrix[8-j][i] for j in range(9)] for i in range(9)]

def rotateCCWMatrix(matrix):
    return [[matrix[j][8 - i] for j in range(9)] for i in range(9)]

def flipUpMatrix(matrix):
    return [[matrix[8-i][j] for j in range(9)] for i in range(9)]

def flipRightMatrix(matrix):
    return [[matrix[i][8-j] for j in range(9)] for i in range(9)]

def rotateSmall(matrix):
    return [[matrix[i][2-j] for j in range(3)] for i in range(3)]
