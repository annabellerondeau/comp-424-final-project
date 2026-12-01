from agents.agent import Agent
from store import register_agent
from helpers import (get_valid_moves, execute_move, check_winner, copy_state, top_view, has_line, LINES, state_key)
from constants import *
import time

THREAT_BONUS = 50
DOUBLE_THREAT_BONUS = 800
WINNING_THREAT = 5000 # I have a single gap in a line and it is my turn
TIME_LIMIT = 1.5
WIN_SCORE = 100000
SCORE_BLOCK_WEIGHT = 0.3
TRAP_BONUS = (0, 5, 15)
REPEAT_PENALTY = 30 # repeating a move that was already done is penalized
FREE_LARGE_WEIGHT = 25

CELL_LINES = {} # all possible winning lines on the board

for r in range(BOARD_SIZE):
    for c in range(BOARD_SIZE):
        lines_through_square = []

        for line in LINES[WIN_LENGTH]:      # every row, column and diagonal
            if (r, c) in line:              # does this line pass through square (r, c)?
                lines_through_square.append(line)

        CELL_LINES[(r, c)] = lines_through_square

#---------------------------------------------------------------------------
# HELPERS
#---------------------------------------------------------------------------

def after(board, reserves, player, move): # returns state after player makes a legal move
    next_board, next_reserves = copy_state(board, reserves)
    execute_move(next_board, next_reserves, player, move)
    return next_board, next_reserves


def opponent_has_immediate_win(board, reserves, opponent): # return if the opponent can win on their next move
    for move in get_valid_moves(board, reserves, opponent):
        next_board, _ = after(board, reserves, opponent, move)
        if check_winner(next_board, opponent) == opponent:
            return True
    return False


def largest_available_size(owners, sizes, reserves, who):
    for size in (LARGE, MEDIUM, SMALL):
        if reserves[who, size] > 0:
            return size # return largest size in the reserve
        if ALLOW_MOVES: # return largest size currently on the board that could be moved
            for r in range(BOARD_SIZE):
                for c in range(BOARD_SIZE):
                    if owners[r, c] == who and sizes[r, c] == size:
                        return size
    return -1

def can_be_covered(piece_size, opponent_max_size): # returns trye if the oponent can cover the piece
    return opponent_max_size > piece_size


def can_fill(owners, sizes, r, c, who, who_max): # can who place a piece on (r,c)
    if owners[r, c] == EMPTY:
        return who_max >= 0                      # any piece will do
    if owners[r, c] == 3 - who:                  # the other player's piece
        return who_max > sizes[r, c]             # need a strictly larger one
    return False                                 # own piece or obstacle


def threat_score(n):
        if n >= 2: # basically a win becayse opponent can mostly block one threat per move
            return DOUBLE_THREAT_BONUS
        if n == 1: # could be blocked next round
            return THREAT_BONUS
        return 0

def piece_below_top(board, r, c, top_size): # what piece is revealed if the top piece at (r,c) moves
    for s in range(top_size - 1, -1, -1):      # next size down, then the one below
        if board[r, c, s] != EMPTY:
            return int(board[r, c, s])
    return EMPTY       

def winner_from_owners(owners, last_mover): # returns if someone won, equivalent to check_winner but reuses existing top_view
    other = 3 - last_mover
    if has_line(owners, other):
        return other
    if has_line(owners, last_mover):
        return last_mover
    return 0

# def has_winning_move(board, reserves, who, owners, sizes): # true if who, whose turn it is, can complete the line in one move
#     for line in LINES[WIN_LENGTH]:
#         # lines through the obstacle can never be completed
#         if any(owners[r, c] == OBSTACLE for r, c in line):
#             continue

#         # only a line where `who` already holds all squares but one can be completed now
#         owned = 0
#         gap = None
#         for r, c in line:
#             if owners[r, c] == who:
#                 owned += 1
#             else:
#                 gap = (r, c)
#         if owned != WIN_LENGTH - 1:
#             continue
#         gr, gc = gap

#         # a piece from the reserve that fits on the gap wins
#         for size in (SMALL, MEDIUM, LARGE):
#             if reserves[who, size] > 0:
#                 if owners[gr, gc] == EMPTY or size > sizes[gr, gc]:
#                     return True

#         #  try moving one of our board pieces onto the gap and check the real result (the piece might come from this same line, or lifting it might uncover an opponent's line)   
#         for move in get_valid_moves(board, reserves, who):
#             if move.src is not None and move.dest == (gr, gc):
#                 next_board, _ = after(board, reserves, who, move)
#                 if check_winner(next_board, who) == who:
#                     return True
#     return False

# returns how beneficial would be to lift the top piece at (r,c) for beneficiary? 
# returns 2 for a strong trap (top piece cannot move, the opponent would win), 1 for weak trap and 0 for none
def trap_level(board, owners, sizes, r, c, beneficiary, beneficiary_max):
    if piece_below_top(board, r, c, sizes[r, c]) != beneficiary:
        return 0
    level = 0
    for line in CELL_LINES[(r, c)]:
        if any(owners[a, b] == OBSTACLE for a, b in line):
            continue
        # count beneficiary's pieces in this line as if (r, c) were revealed
        cnt = sum(1 for a, b in line if (a, b) == (r, c) or owners[a, b] == beneficiary)
        if cnt == WIN_LENGTH:
            return 2  # lifting loses immediately
        if cnt == WIN_LENGTH - 1:
            gap = None
            for a, b in line:
                if (a, b) == (r, c):
                    continue  # the square being uncovered
                if owners[a, b] != beneficiary:
                    gap = (a, b) # the missing square
                    break 
            if can_fill(owners, sizes, gap[0], gap[1], beneficiary, beneficiary_max):
                level = 1  # lifting gives them a winning threat
    return level

#---------------------------------------------------------------------------
# HEURISTIC
#---------------------------------------------------------------------------

def evaluate(board, reserves, player, opponent, turn = None, owners = None, sizes = None):
    # Factors that count in the heuristic
    # 1. Score increases by the number of squares I own in lines where there are no obstacles and no pieces from the other player (at the top)
    # 2. Score decreases by the numner of squares the opponent owns in lines where I have no square and there are no obstacles
    # 3. Score fluctuations in 1 and 2 depend on whether or not the pieces can be covered by the other player (0,5 if yes, 1 if no)
    # 4. Score is increased if next turn player can fill the 4th square
    # 5. Pin pieces in place that would allow the opponent to win if moved (a piece that hides an opponent piece that would form a line otherwise)
    # 6. Points for pieces visible on the board, remove points for opponent pieces 
    # 7. Use lines where my opponent has a piece, but I could cover it with a larger piece
    # 8. Keep track of number of large pieces opponent has and block them so that they can no longer block my lines with their large

    if owners is None: # Only recompute if the objects are not passed as argument (expensive computation)
        owners, sizes = top_view(board)

    score = 0
    line_value = (0, 2, 12, 80, 0) #points awarded for having (0, 1, 2, 3) squares in this line
    opp_max = largest_available_size(owners, sizes, reserves, opponent)
    my_max  = largest_available_size(owners, sizes, reserves, player)

    # Squares missing to form a line:
    my_gaps = set()     
    their_gaps = set()
    my_line_gaps = set()
    their_line_gaps = set()

    # Pinned pieces not to move
    # pinned = set()

    # Free larges
    my_free_larges = 0
    their_free_larges = 0

    for line in LINES[WIN_LENGTH]:
        # a player can never win with a line that has an obstacle
        if any(owners[r, c] == OBSTACLE for r, c in line):
            continue

        # Increment score by number of

        my_count = 0     # how many squares each side owns (integer)
        their_count = 0    
        my_sum = 0.0        # same, but coverable pieces count 0.5
        their_sum = 0.0
        my_squares = []

        my_blockers_coverable = True     # can I cover every opponent piece in this line?
        their_blockers_coverable = True  # can the opponent cover every one of my pieces here?

        for r, c in line:
            if owners[r, c] == player:
                my_count += 1
                my_squares.append((r, c))
                if can_be_covered(sizes[r, c], opp_max):
                    my_sum += 0.5
                else:
                    my_sum += 1.0
                    their_blockers_coverable = False
            elif owners[r, c] == opponent:
                their_count += 1
                if can_be_covered(sizes[r, c], my_max):
                    their_sum += 0.5
                else:
                    their_sum += 1.0
                    my_blockers_coverable = False

        if their_count == 0 and my_count > 0: # opponent has no piece in this line
            score += line_value[my_count] * (my_sum / my_count)
        elif my_count == 0 and their_count > 0:
            score -= line_value[their_count] * (their_sum / their_count)
        elif my_count > 0 and their_count > 0:
            if my_blockers_coverable: # if the opponent's pieces could be covered by mine, I could use this line
                score += SCORE_BLOCK_WEIGHT * line_value[my_count] * (my_sum / my_count)
            if their_blockers_coverable:
                score -= SCORE_BLOCK_WEIGHT * line_value[their_count] * (their_sum / their_count) 
        # elif their_count == 3 and my_count == 1:
        #     r, c = my_squares[1]
        #     if (piece_below_top(board, r, c, sizes[r,c]) != EMPTY):
        #         pinned.add(r,c)

        if my_count == WIN_LENGTH - 1:
            gap = next((r, c) for r, c in line if owners[r, c] != player)
            my_line_gaps.add(gap)
            if can_fill(owners, sizes, gap[0], gap[1], player, my_max):
                my_gaps.add(gap)

        if their_count == WIN_LENGTH - 1:
            gap = next((r, c) for r, c in line if owners[r, c] != opponent)
            their_line_gaps.add(gap)
            if can_fill(owners, sizes, gap[0], gap[1], opponent, opp_max):
                their_gaps.add(gap)

    # Update if the next move is a threat for the opponent

    if turn == player and my_gaps:
        score += WINNING_THREAT
    elif turn == opponent and their_gaps:
        score -= WINNING_THREAT
    else:
        score += threat_score(len(my_gaps))
        score -= threat_score(len(their_gaps))

    # Larger visible pieces can cover more opposing pieces.  Prefer keeping
    # large pieces in reserve slightly, so they remain available as replies.
    # bonus for number of pieces visible on the board, penalty for 
    for r in range(BOARD_SIZE):
        for c in range(BOARD_SIZE):
            owner = owners[r, c]
            if owner == player:
                score += int(sizes[r, c]) + 1
                t = trap_level(board, owners, sizes, r, c, opponent, opp_max)
                score -= TRAP_BONUS[t] * (int(sizes[r, c]) + 1)     # my piece trapped: bad for me
                if sizes[r, c] == LARGE and t == 0 and (r, c) not in their_line_gaps:
                    my_free_larges += 1
            elif owner == opponent:
                score -= int(sizes[r, c]) + 1
                t = trap_level(board, owners, sizes, r, c, player, my_max)
                score += TRAP_BONUS[t] * (int(sizes[r, c]) + 1)     # their piece trapped: good for me
                if sizes[r, c] == LARGE and t == 0 and (r, c) not in my_line_gaps:
                    their_free_larges += 1

    # score += int(reserves[player, LARGE]) * 2
    # score -= int(reserves[opponent, LARGE]) * 2
    my_free_larges += int(reserves[player, LARGE])
    their_free_larges += int(reserves[opponent, LARGE])
    score += FREE_LARGE_WEIGHT * (my_free_larges - their_free_larges)
    return score

#---------------------------------------------------------------------------
# ALPHA-BETA
#---------------------------------------------------------------------------

class TimeUp(Exception):
    pass

def max_value(board, reserves, player, opponent, alpha, beta, depth, deadline):
    if time.perf_counter() > deadline:
        raise TimeUp()

    owners, sizes = top_view(board)
    winner = winner_from_owners(owners, opponent) 
    if winner == opponent:
        #return -WIN_SCORE
        return -(WIN_SCORE + depth) # losing sooner (more depth left) is worse
    if winner == player:
        #return WIN_SCORE
        return WIN_SCORE + depth # winning sooner is better
    if depth == 0:
        # if has_winning_move(board, reserves, player, owners, sizes):
        #     return WIN_SCORE - 1 
        return evaluate(board, reserves, player, opponent, turn = player, owners = owners, sizes = sizes)

    for move in order_moves(board, get_valid_moves(board, reserves, player), player):
        next_board, next_reserves = after(board, reserves, player, move)
        alpha = max(alpha, min_value(next_board, next_reserves, player, opponent, alpha, beta, depth - 1, deadline))
        if alpha >= beta:
            return beta
    return alpha

def min_value(board, reserves, player, opponent, alpha, beta, depth, deadline):
    if time.perf_counter() > deadline:
            raise TimeUp()
    
    owners, sizes = top_view(board)
    winner = winner_from_owners(owners, player) # player just moved so we pass as arg
    if winner == player:
        return WIN_SCORE
    if winner == opponent:
        return -WIN_SCORE
    if depth == 0:
        # if has_winning_move(board, reserves, opponent, owners, sizes):
        #     return -(WIN_SCORE - 1)
        return evaluate(board, reserves, player, opponent, turn = opponent, owners = owners, sizes = sizes)

    for move in order_moves(board, get_valid_moves(board, reserves, opponent), opponent):
        next_board, next_reserves = after(board, reserves, opponent, move)
        beta = min(beta, max_value(next_board, next_reserves, player, opponent, alpha, beta, depth - 1, deadline))
        if alpha >= beta:
            return alpha
    return beta

def alpha_beta_decision(board, reserves, player, opponent, depth, deadline, first_move, seen):
    moves = get_valid_moves(board, reserves, player)

    if first_move is not None:
        moves.remove(first_move)
        moves.insert(0, first_move)

    best_move = moves[0]
    alpha = float("-inf")
    beta = float("inf")
    for move in moves:
        next_board, next_reserves = after(board, reserves, player, move)
        value = min_value(next_board, next_reserves, player, opponent,
                            alpha, beta, depth - 1, deadline)
        repeats = seen.get(state_key(next_board, next_reserves, opponent), 0)
        value -= REPEAT_PENALTY * repeats          # the more often seen, the less attractive
        if value > alpha:
            alpha = value
            best_move = move
    return best_move, alpha

def iterative_deepening(board, reserves, player, opponent, seen):
    deadline = time.perf_counter() + TIME_LIMIT
    best_move = None
    depth = 1
    completed_depth = 0
    try:
        while True:
            best_move, value = alpha_beta_decision(board, reserves, player, opponent, depth, deadline, best_move, seen)
            completed_depth = depth
            if value >= WIN_SCORE or value <= -WIN_SCORE:
                break
            depth += 1
    except TimeUp:
        pass
    return best_move

# prioritize better move when going through the tree
def order_moves(board, moves, who):
    owners, sizes = top_view(board)
    def priority(m):
        r, c = m.dest
        p = m.size # prioritiz bigger pieces first
        if owners[r, c] == 3 - who: # covering an opponent piece (attacks / blocks)
            p += 10
        if m.src is None: # placements before board moves
            p += 1  # (board moves can uncover things)
        return p
    return sorted(moves, key=priority, reverse=True)

#---------------------------------------------------------------------------
# AGENT INITIALIZATION
#---------------------------------------------------------------------------

@register_agent("student_agent")          # do not change this string
class StudentAgent(Agent):
    def __init__(self):
        """Set up your agent. This runs once per game, before the first move, and must finish
        within INIT_TIME_LIMIT seconds."""
        super().__init__()
        self.name = "StudentAgent"
        self.seen = {} 

    def step(self, board, reserves, player, opponent):
        """Return the Move you want to play.

        Takes: board, reserves - your own copies of the current position.
               player, opponent - your player number (1 or 2) and the other one.
        Agent.step in agents/agent.py explains each argument and the time limit.
        """
        key = state_key(board, reserves, player)
        self.seen[key] = self.seen.get(key, 0) + 1

        search_move = iterative_deepening(board, reserves, player, opponent, self.seen)
        if search_move is not None:
            next_board, next_reserves = after(board, reserves, player, search_move)
            key = state_key(next_board, next_reserves, opponent)
            self.seen[key] = self.seen.get(key, 0) + 1
            return search_move
        
        moves = get_valid_moves(board, reserves, player)
        survivors = []
        safe = []

        for move in moves:
            next_board, next_reserves = after(board, reserves, player, move)
            winner = check_winner(next_board, player)

            if winner == player:
                return move
            if winner == opponent:
                # Moving a top piece can reveal the opponent's completed line.
                # That loss has priority over any line made by this move.
                continue

            candidate = (move, next_board, next_reserves)
            survivors.append(candidate)
            if not opponent_has_immediate_win(next_board, next_reserves, opponent):
                safe.append(candidate)

        # If every move permits an immediate opponent win, still prefer a move
        # that does not itself lose by the uncovering rule.  This fallback also
        # guarantees a legal move if no alternative exists.
        pool = safe or survivors
        if not pool:
            return moves[0]

        best_move = pool[0][0]
        best_score = evaluate(pool[0][1], pool[0][2], player, opponent)
        for move, next_board, next_reserves in pool[1:]:
            score = evaluate(next_board, next_reserves, player, opponent)
            if score > best_score:
                best_move, best_score = move, score

        return best_move