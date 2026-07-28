# GUAN DAN GAME BACKEND... GOOD LUCK CAMERON :3
import random

ACE = 14

class GameSession:
    def __init__(self, players, wild_rank=2, first_seat=0):
        self.players         = players
        self.current_turn    = first_seat
        self.highest_play_player = None
        self.table_hand      = []
        self.pass_count      = 0
        self.wild_rank       = wild_rank
        self.last_play_seat  = None

    def next_turn(self):
        start = self.current_turn
        self.current_turn = (self.current_turn + 1) % 6
        steps = 0
        while len(self.players[self.current_turn].hand) == 0:
            self.current_turn = (self.current_turn + 1) % 6
            steps += 1
            if steps >= 6:
                # All players have empty hands — round is over
                break

    def to_dict(self):
        return {
            "current_turn": self.current_turn,
            "table_hand":   [c.to_dict() for c in self.table_hand],
            "highest_play_player": self.highest_play_player.name if self.highest_play_player else None,
            "wild_rank":    self.wild_rank,
            "players":      [p.to_dict(hide_hand=True) for p in self.players]
        }


def card_compare_rank(rank, wild_rank):
    if rank == 16: return 1000   # Big Joker
    if rank == 15: return 999    # Small Joker
    if rank == wild_rank: return 998
    return rank


class FinishTracker:
    def __init__(self):
        self.rankings = []

    def check_for_winner(self, player):
        print(f"🔍 check_for_winner: {player.name} hand={len(player.hand)} tracker_id={id(self)}")
        if len(player.hand) == 0 and player not in self.rankings:
            self.rankings.append(player)
            print(f"🎉 {player.name} finished! #{len(self.rankings)}")


class Player:
    def __init__(self, name, position, team):
        self.name     = name
        self.position = position
        self.team     = team
        self.hand     = []

    def to_dict(self, hide_hand=False):
        return {
            "name":       self.name,
            "position":   self.position,
            "team":       self.team,
            "hand_count": len(self.hand),
            "hand":       [c.to_dict() for c in self.hand] if not hide_hand else []
        }


class Card:
    _id_counter = 0

    def __init__(self, rank, suit, is_joker=False):
        self.id       = Card._id_counter
        Card._id_counter += 1
        self.rank     = rank
        self.suit     = suit
        self.is_joker = is_joker
        self.is_wild  = False

    def __eq__(self, other):
        return isinstance(other, Card) and self.id == other.id

    def to_dict(self):
        return {
            "id":       self.id,
            "rank":     self.rank,
            "suit":     self.suit,
            "is_joker": self.is_joker,
            "is_wild":  self.is_wild
        }

    def __repr__(self):
        if self.is_joker:
            return f"[{self.suit}]"
        return f"[{self.rank} of {self.suit}]"


def cards():
    suits = ["Hearts", "Diamonds", "Clubs", "Spades"]
    ranks = range(2, 15)
    full_deck = []
    for _ in range(3):
        for suit in suits:
            for rank in ranks:
                full_deck.append(Card(rank, suit))
        full_deck.append(Card(15, "Xiao_mao", is_joker=True))
        full_deck.append(Card(16, "Da_mao",   is_joker=True))
    random.shuffle(full_deck)
    return full_deck


def dealing_cards(players, full_deck):
    for _ in range(27):
        for p in players:
            if full_deck:
                p.hand.append(full_deck.pop(0))
    return [p.hand for p in players]


def sort_cards(player, mode="rank"):
    if mode == "rank":
        player.hand.sort(key=lambda c: (not c.is_wild, c.rank, c.suit))
    elif mode == "suit":
        player.hand.sort(key=lambda c: (c.suit, c.rank))
    return player.hand


def get_ranks(cards):
    return sorted([c.rank for c in cards])

def is_same_rank(cards):
    if not cards: return False
    # Wilds cannot combine with jokers
    if any(c.is_wild for c in cards) and any(c.is_joker for c in cards):
        return False
    # Wild cards match any rank — find the rank from non-wild cards
    non_wilds = [c for c in cards if not c.is_wild]
    if not non_wilds:
        return True  # all wilds — always same rank
    target_rank = non_wilds[0].rank
    return all(c.rank == target_rank or c.is_wild for c in cards)

def is_pair(cards):
    return len(cards) == 2 and is_same_rank(cards)

def is_trip(cards):
    return len(cards) == 3 and is_same_rank(cards)

def is_hung(cards):
    if len(cards) != 5: return False
    # Separate wilds and non-wilds
    wilds = [c for c in cards if c.is_wild]
    non_wilds = [c for c in cards if not c.is_wild]
    # Wilds cannot combine with jokers (same rule as is_same_rank/is_straight/
    # is_tractor) — a wild joining the joker pair to fake a joker triple is
    # not a legal full house.
    if wilds and any(c.is_joker for c in non_wilds): return False
    non_wild_ranks = sorted([c.rank for c in non_wilds])
    num_wilds = len(wilds)
    # Check AAA-BB or AA-BBB patterns, wilds can fill either group
    from collections import Counter
    rank_counts = Counter(non_wild_ranks)
    if len(rank_counts) == 1:
        # All same rank non-wilds + wilds -> valid hung if 5 total
        return True
    if len(rank_counts) == 2:
        counts = sorted(rank_counts.values())
        # With wilds filling the rest, we need groups of 3+2 or 2+3
        total = counts[0] + counts[1] + num_wilds
        if total == 5:
            # Check if wilds can make it 3+2
            for r1, r2 in [(counts[0]+num_wilds, counts[1]), (counts[0], counts[1]+num_wilds)]:
                if sorted([r1, r2]) in [[2,3], [3,2]]:
                    return True
            # Simpler: if largest group <= 3 and smallest >= 2 with wilds
            for give in range(num_wilds+1):
                c1 = counts[0] + give
                c2 = counts[1] + (num_wilds - give)
                if sorted([c1,c2]) == [2,3]:
                    return True
        return False
    return False

def is_joker_bomb(cards):
    if len(cards) != 4: return False
    ranks = get_ranks(cards)
    return ranks == [15, 15, 16, 16]

def is_bomb(cards):
    return len(cards) >= 4 and is_same_rank(cards)

def is_straight(cards):
    if len(cards) != 5: return False
    wilds = [c for c in cards if c.is_wild]
    non_wilds = sorted([c for c in cards if not c.is_wild], key=lambda c: c.rank)
    if any(c.is_joker for c in non_wilds): return False
    num_wilds = len(wilds)
    if not non_wilds: return False
    # Check if non-wild ranks + wilds filling gaps can form 5 consecutive ranks
    nw_ranks = [c.rank for c in non_wilds]
    # No duplicate ranks allowed in a straight (wilds can't duplicate existing ranks)
    if len(set(nw_ranks)) != len(nw_ranks): return False
    span = nw_ranks[-1] - nw_ranks[0]
    if span > 4: return False  # too spread out even with wilds
    gaps = span + 1 - len(nw_ranks)  # number of missing ranks in the span
    if gaps <= num_wilds and len(nw_ranks) + num_wilds == 5:
        return True
    return False

def is_stealboard(cards):
    if len(cards) != 6: return False
    ranks = get_ranks(cards)
    if ranks[0] == ranks[2] and ranks[3] == ranks[5]:
        return ranks[3] == ranks[0] + 1
    return False

def is_tractor(cards):
    if len(cards) != 6: return False
    wilds = [c for c in cards if c.is_wild]
    non_wilds = [c for c in cards if not c.is_wild]
    if any(c.is_joker for c in non_wilds): return False
    num_wilds = len(wilds)
    if num_wilds == 0:
        ranks = get_ranks(cards)
        if ranks[0]==ranks[1] and ranks[2]==ranks[3] and ranks[4]==ranks[5]:
            return ranks[2]==ranks[0]+1 and ranks[4]==ranks[2]+1
        return False
    # With wilds: try to fill gaps in a 3-pair consecutive sequence
    from collections import Counter
    rank_counts = Counter(c.rank for c in non_wilds)
    # We need pairs of 3 consecutive ranks, wilds can complete a pair or add a rank
    # Try all possible base ranks for a 3-consecutive-pair tractor
    nw_ranks = sorted(rank_counts.keys())
    if not nw_ranks: return False
    lo, hi = nw_ranks[0], nw_ranks[-1]
    for base in range(max(2, lo-2), min(hi, 14)+1):
        needed = [base, base+1, base+2]
        wilds_left = num_wilds
        ok = True
        for r in needed:
            cnt = rank_counts.get(r, 0)
            if cnt == 0:
                wilds_left -= 2  # need a full pair from wilds
            elif cnt == 1:
                wilds_left -= 1  # need one more to complete pair
            elif cnt > 2:
                ok = False; break
        if ok and wilds_left == 0:
            return True
    return False

def is_tonghuasuan(cards):
    if len(cards) != 5: return False
    # ALL non-wild cards must share the same suit (wild's own suit is irrelevant)
    non_wilds = [c for c in cards if not c.is_wild and not c.is_joker]
    if len(non_wilds) < 2: return False  # need at least 2 real cards to confirm suit
    first_suit = non_wilds[0].suit
    # ALL non-wild cards must be same suit
    if not all(c.suit == first_suit for c in non_wilds): return False
    # The wild card is Hearts — if non-wilds are NOT Hearts, it's still a straight flush
    # (wild adapts its suit). But if non-wilds ARE Hearts, the wild coincidentally matches.
    # Either way, we only care that non-wilds share a suit.
    return is_straight(cards)

def _straight_non_wild_suits_all_same(cards):
    """Helper: are all non-wild cards the same suit?"""
    non_wilds = [c for c in cards if not c.is_wild and not c.is_joker]
    if len(non_wilds) < 2: return False
    return len(set(c.suit for c in non_wilds)) == 1

def beats_hand(new_hand, table_hand, wild_rank=2):
    new_type,  new_power  = get_hand_type_and_power(new_hand,   wild_rank)
    table_type, table_power = get_hand_type_and_power(table_hand, wild_rank)

    if not table_hand:
        return new_type is not None

    if new_type == "Joker Bomb":
        if table_type == "Joker Bomb":
            return len(new_hand) > len(table_hand)
        return True

    if new_type in ["Bomb", "Straight Flush"]:
        if table_type not in ["Bomb", "Straight Flush"]:
            return True
        if new_type == "Straight Flush" and table_type == "Bomb":
            return len(table_hand) <= 5
        if new_type == "Bomb" and table_type == "Straight Flush":
            return len(new_hand) >= 6
        if new_type == table_type:
            if new_type == "Bomb" and len(new_hand) != len(table_hand):
                return len(new_hand) > len(table_hand)
            return new_power > table_power
        return False

    if new_type == table_type and len(new_hand) == len(table_hand):
        return new_power > table_power

    return False


def assign_wild_card_choice(cards, wild_rank, target_rank, target_suit=None):
    if target_rank in (15, 16):
        raise ValueError("Wild cards cannot be turned into Jokers.")
    for c in cards:
        if c.rank == wild_rank and c.suit == "Hearts":
            c.rank    = target_rank
            if target_suit:
                c.suit = target_suit
            c.is_wild = True
    return cards


def effective_rank(cards, wild_rank):
    """Get the effective rank of a hand — uses non-wild card rank if wilds present."""
    non_wilds = [c for c in cards if not c.is_wild]
    if non_wilds:
        return non_wilds[0].rank
    return wild_rank  # all wilds — use wild_rank itself

def get_hand_type_and_power(cards, wild_rank=2):
    if not cards:
        return None, 0

    if is_joker_bomb(cards):
        return "Joker Bomb", 10000

    if is_tonghuasuan(cards):
        non_wilds = [c for c in cards if not c.is_wild]
        return "Straight Flush", max(c.rank for c in non_wilds)

    if is_bomb(cards):
        bomb_rank_power = card_compare_rank(effective_rank(cards, wild_rank), wild_rank)
        return "Bomb", (len(cards) * 100) + bomb_rank_power

    if is_stealboard(cards):
        return "Steel Board", get_ranks(cards)[0]

    if is_tractor(cards):
        non_wilds = [c for c in cards if not c.is_wild]
        return "Tractor", min(c.rank for c in non_wilds) if non_wilds else wild_rank

    if is_straight(cards):
        non_wilds = [c for c in cards if not c.is_wild]
        return "Straight", max(c.rank for c in non_wilds) if non_wilds else wild_rank

    if is_hung(cards):
        non_wilds = [c for c in cards if not c.is_wild]
        from collections import Counter
        rank_counts = Counter(c.rank for c in non_wilds)
        ranks = list(rank_counts.keys())
        if len(ranks) == 0:
            triple_rank = wild_rank
        elif len(ranks) == 1:
            triple_rank = ranks[0]
        else:
            r1, r2 = ranks[0], ranks[1]
            if rank_counts[r1] == 3 or rank_counts[r2] == 3:
                # Unambiguous — whichever rank already naturally has 3.
                triple_rank = r1 if rank_counts[r1] == 3 else r2
            else:
                # Ambiguous (e.g. natural 2+2 plus 1 wild, natural 1+2 plus
                # 2 wilds, or natural 1+1 plus 3 wilds — multiple
                # assignments are mathematically consistent). The higher
                # rank always wins the tie, so a hand's value never depends
                # on what order its cards happened to be listed in.
                triple_rank = max(r1, r2)
        return "Hung", card_compare_rank(triple_rank, wild_rank)

    if is_trip(cards):
        return "Triple", card_compare_rank(effective_rank(cards, wild_rank), wild_rank)

    if is_pair(cards):
        return "Pair", card_compare_rank(effective_rank(cards, wild_rank), wild_rank)

    if len(cards) == 1:
        return "Single", card_compare_rank(cards[0].rank, wild_rank)

    return None, 0


def process_player_action(game, player, chosen_cards=None, tracker=None):
    if not chosen_cards:
        # Leading a new trick (empty table) can't be passed — you must play.
        if not game.table_hand:
            return False, "You must play a card to start the hand — you can't pass."
        game.pass_count += 1
        if game.pass_count == 5:
            msg = f"All players passed! {game.highest_play_player.name} wins the trick."
            game.table_hand  = []
            game.current_turn = game.players.index(game.highest_play_player)
            game.pass_count  = 0
            # If the trick winner already finished (their winning play was
            # their last card), they can't lead — pass the lead onward to
            # the next player who still has cards, or the game deadlocks
            # waiting on an empty hand.
            if len(game.players[game.current_turn].hand) == 0:
                game.next_turn()
            return True, msg
        else:
            game.next_turn()
            return True, f"{player.name} passed."

    hand_ids = [c.id for c in player.hand]
    if not all(c.id in hand_ids for c in chosen_cards):
        return False, "Error: You don't possess those cards!"

    if beats_hand(chosen_cards, game.table_hand, wild_rank=game.wild_rank):
        for card in chosen_cards:
            player.hand = [hc for hc in player.hand if hc.id != card.id]

        game.table_hand          = chosen_cards
        game.highest_play_player = player
        game.last_play_seat      = player.position
        game.pass_count          = 0

        if tracker:
            tracker.check_for_winner(player)

        game.next_turn()
        return True, "Play successful."
    else:
        return False, "Invalid Play! Your cards do not beat the current table hand."


# ── MATCH SESSION ──────────────────────────────────────────────────────────────

class MatchSession:
    """
    Full Guan Dan match across multiple rounds.

    Scoring rules:
      - Both teams start at score 2 (= high card rank for the round).
      - Only the WINNING team's score advances each round.
      - Advance amount is based on the sum of the other two teammates' places:
          sum 10 (4th+6th)  -> +2
          sum  9 (3rd+6th)  -> +3
          sum  8 (2nd+6th)  -> +4
          sum  7 (2nd+5th)  -> +5
          sum  5 (2nd+3rd)  -> +6
      - The round's wild_rank = winning team's current score.
      - The LOSING team plays at the same rank (they don't have their own rank).

    Win condition:
      - A team wins the entire match when they win a round at Ace (score 14) AND
        in that round they have 1 player in top 3 AND at least 1 player NOT in last.

    Tribute:
      - Triggered from round 2 onward.
      - If winning team got 1st+2nd+3rd: TWO givers (5th->2nd, 6th->1st).
      - If winning team got 1st+2nd:      ONE giver  (6th->1st).
      - Otherwise: no tribute.
      - Rejection: giver can reject IF they collectively hold enough big jokers:
          2 givers: need 3 big jokers total between both givers to escape
          1 giver:  needs 2 big jokers to escape
    """

    RANK_SEQUENCE = list(range(2, 15))   # 2 .. 14 (Ace)

    # Scoring table: sum-of-other-two-teammates-places -> score advance
    # Sum 8 is ambiguous (2nd+6th OR 4th+4th) so we check combinations directly.
    SCORE_TABLE = {
        (2, 3): 6,   # sum 5
        (2, 4): 5,   # sum 6  (note: originally listed as 2nd+5th=7->+5; adjusted)
        (2, 5): 5,   # sum 7
        (2, 6): 4,   # sum 8
        (3, 6): 3,   # sum 9
        (4, 6): 2,   # sum 10
    }

    def __init__(self, players):
        self.players          = players
        self.team_scores      = {0: 0, 1: 0}  # index into RANK_SEQUENCE (0 = rank 2)
        self.round_number     = 1
        self.match_over       = False
        self.winner_team      = None
        self.last_round_rankings = []
        self.pending_tribute  = []
        self.game             = None
        self.last_loser_seat  = 0   # seat of 6th-place player from last round (leads next)

    @property
    def current_high_card(self):
        # The round always plays at the WINNING team's rank (or rank 2 for round 1).
        # In round 1 both start at index 0 = rank 2.
        winning_team_last = self._winning_team_last_round()
        if winning_team_last is None:
            return self.RANK_SEQUENCE[self.team_scores[0]]
        return self.RANK_SEQUENCE[self.team_scores[winning_team_last]]

    def _winning_team_last_round(self):
        """Returns the team that won the most recent round, or None for round 1."""
        if not self.last_round_rankings:
            return None
        return self.last_round_rankings[0].team

    # ── ROUND SETUP ───────────────────────────────────────────────────────────

    def start_new_round(self):
        for p in self.players:
            p.hand = []

        # NOTE: card ids deliberately keep incrementing across rounds — see
        # reset_card_ids() in server.py. Resetting them here made ids ambiguous
        # between rounds and corrupted the client's hand sync.
        deck = cards()
        dealing_cards(self.players, deck)

        wild_rank = self.current_high_card
        self.game = GameSession(self.players, wild_rank=wild_rank,
                                first_seat=self.last_loser_seat)

        for p in self.players:
            for c in p.hand:
                if c.rank == wild_rank and c.suit == "Hearts":
                    c.is_wild = True

        return self.game

    # ── SCORING ───────────────────────────────────────────────────────────────

    def _other_team_placements(self, rankings, winning_team):
        """Returns sorted (low->high) placement numbers of the NON-first-place
        teammates (i.e. the 2nd and 3rd members of the winning team by finish order)."""
        team_places = [i+1 for i, p in enumerate(rankings) if p.team == winning_team]
        # team_places[0] is always 1 (1st place) since that defines the winning team
        return tuple(sorted(team_places[1:]))  # the other two teammates' places

    def calculate_score_advance(self, rankings):
        """How many ranks does the winning team's score advance?"""
        winning_team = rankings[0].team
        other_places = self._other_team_placements(rankings, winning_team)
        return self.SCORE_TABLE.get(other_places, 1)  # default +1 if not in table

    def check_win_condition(self, rankings):
        """
        A team wins the match if:
          1. They win a round where their score is at Ace (rank 14).
          2. In that round they have at least 1 player in top 3 (places 1-3).
          3. At least 1 of their players is NOT last (not 6th place).
        Condition 1 is always true (they won = 1st place = top 3).
        So we just check: score is Ace AND not all their players are last.
        """
        winning_team = rankings[0].team
        score_index  = self.team_scores[winning_team]
        if score_index < len(self.RANK_SEQUENCE) - 1:
            return False  # not at Ace yet

        # Check: at least one winning-team player is NOT 6th
        winning_team_places = [i+1 for i, p in enumerate(rankings) if p.team == winning_team]
        has_top3  = any(p <= 3 for p in winning_team_places)  # always true (1st place)
        has_not_last = any(p < 6 for p in winning_team_places)
        return has_top3 and has_not_last

    def advance_round(self, rankings):
        """Call once a round ends. Updates scores and checks for match win."""
        self.last_round_rankings = rankings
        self.last_loser_seat     = rankings[5].position

        winning_team  = rankings[0].team
        advance_by    = self.calculate_score_advance(rankings)
        new_index     = self.team_scores[winning_team] + advance_by

        # Cap at Ace
        new_index = min(new_index, len(self.RANK_SEQUENCE) - 1)
        self.team_scores[winning_team] = new_index

        self.round_number += 1

        # Check win
        if self.check_win_condition(rankings):
            self.match_over  = True
            self.winner_team = winning_team
        else:
            self.match_over  = False

        return self.match_over

    # ── TRIBUTE ───────────────────────────────────────────────────────────────

    def calculate_tribute_pairs(self, rankings):
        """
        Tribute rules:
          - Winning team got 1st+2nd+3rd -> TWO givers: 5th->2nd, 6th->1st
          - Winning team got 1st+2nd      -> ONE giver:  6th->1st
          - Otherwise                     -> no tribute
        """
        if not rankings or len(rankings) < 6:
            return []

        winning_team         = rankings[0].team
        second_is_winner     = rankings[1].team == winning_team
        third_is_winner      = rankings[2].team == winning_team

        pairs = []
        if second_is_winner and third_is_winner:
            pairs.append({"giver": rankings[4], "receiver": rankings[1]})
            pairs.append({"giver": rankings[5], "receiver": rankings[0]})
        elif second_is_winner:
            pairs.append({"giver": rankings[5], "receiver": rankings[0]})

        self.pending_tribute = pairs
        return pairs

    def can_reject_tribute(self, pairs, all_givers):
        """
        Returns True if the givers collectively qualify to reject tribute.
          2 givers: need 3 big jokers total among both givers
          1 giver:  needs 2 big jokers
        """
        big_joker_count = sum(
            1 for p in all_givers for c in p.hand if c.is_joker and c.rank == 16
        )
        if len(pairs) == 2:
            return big_joker_count >= 3
        else:
            return big_joker_count >= 2

    def get_highest_card(self, player, wild_rank):
        if not player.hand:
            return None
        return max(player.hand, key=lambda c: card_compare_rank(c.rank, wild_rank))

    def is_valid_tribute_return(self, card, wild_rank):
        """Return card must be rank <= 10, not a joker, not the wild rank."""
        if card.is_joker:        return False
        if card.rank == wild_rank: return False
        return card.rank <= 10

    def execute_tribute(self, giver, receiver, return_card_id=None, reject=False, rejected_before=False):
        if reject:
            if rejected_before:
                return False, f"{giver.name} already rejected tribute once and cannot reject again."
            return True, f"{giver.name} rejected tribute."

        highest = self.get_highest_card(giver, self.current_high_card)
        if highest is None:
            return False, f"{giver.name} has no cards to give."

        giver.hand = [c for c in giver.hand if c.id != highest.id]
        receiver.hand.append(highest)

        if return_card_id is None:
            return False, f"{receiver.name} must choose a return card (10 or lower)."

        return_card = next((c for c in receiver.hand if c.id == return_card_id), None)
        if return_card is None:
            return False, "Chosen return card not found in receiver's hand."

        if not self.is_valid_tribute_return(return_card, self.current_high_card):
            return False, "Invalid return card: must be rank 10 or lower, not this round's wild card."

        receiver.hand = [c for c in receiver.hand if c.id != return_card.id]
        giver.hand.append(return_card)

        return True, f"{giver.name} gave {highest} to {receiver.name}; received {return_card} in return."


def run_text_game_simulation():
    print("--- Guan Dan 6-Player Test ---")
    player_names = ["Cameron", "AI_Bob", "AI_Charlie", "AI_David", "AI_Eve", "AI_Frank"]
    players = [Player(name, i, i % 2) for i, name in enumerate(player_names)]
    match = MatchSession(players)
    match.start_new_round()
    game = match.game
    tracker = FinishTracker()
    print(f"Round 1, high card: {match.current_high_card}")
    print(f"Cameron's hand: {game.players[0].hand[:5]}")

if __name__ == "__main__":
    run_text_game_simulation()