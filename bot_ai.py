"""
bot_ai.py — strategic Guan Dan bot.

Design goals (see also the notes in server.py where this is wired in):

  * Shed low cards in as few plays as possible: prefer big structured combos
    (steel boards, tractors, straights, full houses) over dumping singles.
  * Full houses ("hung") are used to bury a low pair under a triple.
  * Bombs are a resource, not a reflex:
      - never bomb a trick a teammate is already winning;
      - bomb to seize control from an opponent who is *controlling* the game
        (winning lots of tricks) or who is *low on cards* (about to finish);
      - otherwise the bomb is saved, and when we do bomb we spend the
        cheapest adequate one.
  * Endgame awareness: when an opponent is down to a few cards, lead things
    they are unlikely to be able to answer instead of feeding them a cheap
    card to finish on.

Everything is validated through the real engine (get_hand_type_and_power /
beats_hand) so the bot can never propose an illegal play, and wild cards are
never mutated — they are simply included in a candidate and the engine infers
their role.
"""

from collections import defaultdict
from guan_dan import get_hand_type_and_power, beats_hand, card_compare_rank

RANK_MIN, RANK_MAX = 2, 14
ENDGAME_CARDS = 10   # once anyone (either side) is at/under this, bombs become fair game
VERY_LOW      = 3    # an opponent this low is an urgent finishing threat
CONTROL_VALUE = 14   # card values above this (level card = 998, jokers) are hoarded
BOMB_TYPES    = ("Bomb", "Straight Flush", "Joker Bomb")


# ── helpers ────────────────────────────────────────────────────────────────

def _split(cards):
    nat, wilds, jok = [], [], []
    for c in cards:
        if c.is_joker:   jok.append(c)
        elif c.is_wild:  wilds.append(c)
        else:            nat.append(c)
    return nat, wilds, jok

def _by_rank(nat):
    d = defaultdict(list)
    for c in nat:
        d[c.rank].append(c)
    return d

def _typed(combo, wild_rank, want=None):
    """Return (type, power) if `combo` is a legal hand (optionally of a wanted
    type), else None."""
    t, p = get_hand_type_and_power(combo, wild_rank)
    if t is None:
        return None
    if want and t not in want:
        return None
    return t, p

def _nwilds(combo):
    return sum(1 for c in combo if c.is_wild)

def _bomb_rank_counts(hand):
    """Ranks we hold 4+ natural copies of — i.e. standing bombs to protect."""
    by = _by_rank([c for c in hand if not c.is_wild and not c.is_joker])
    return {r: len(cs) for r, cs in by.items() if len(cs) >= 4}

def _breaks_bomb(combo, bomb_counts):
    """Would playing `combo` shrink a standing 4+ bomb below bomb size?"""
    if not bomb_counts:
        return False
    used = defaultdict(int)
    for c in combo:
        if not c.is_wild and not c.is_joker:
            used[c.rank] += 1
    for r, total in bomb_counts.items():
        u = used.get(r, 0)
        if u > 0 and total - u < 4:
            return True
    return False


# ── candidate generators (rank/suit construction, engine-validated later) ───

def gen_same_rank(hand, size, wild_rank):
    """Same-rank combos of exactly `size` cards (2=pair, 3=triple, 4+=bomb),
    padding with wilds where useful."""
    nat, wilds, _ = _split(hand)
    out = []
    for _, cs in _by_rank(nat).items():
        for k in range(1, min(len(cs), size) + 1):
            w = size - k
            if 0 <= w <= len(wilds):
                combo = cs[:k] + wilds[:w]
                if len(combo) == size:
                    out.append(combo)
    return out

def gen_straights(hand, wild_rank):
    nat, wilds, _ = _split(hand)
    by = _by_rank(nat)
    out = []
    for base in range(RANK_MIN, RANK_MAX - 3):          # base .. base+4
        window  = range(base, base + 5)
        present = [r for r in window if by.get(r)]
        missing = [r for r in window if not by.get(r)]
        if len(missing) <= len(wilds):
            combo = [by[r][0] for r in present] + wilds[:len(missing)]
            if len(combo) == 5:
                out.append(combo)
    return out

def gen_tractors(hand, wild_rank):
    nat, wilds, _ = _split(hand)
    by = _by_rank(nat)
    out = []
    for base in range(RANK_MIN, RANK_MAX - 1):          # 3 consecutive pairs
        combo, need = [], 0
        for r in range(base, base + 3):
            take = by.get(r, [])[:2]
            combo += take
            need  += 2 - len(take)
        if need <= len(wilds):
            combo += wilds[:need]
            if len(combo) == 6:
                out.append(combo)
    return out

def gen_steelboards(hand, wild_rank):
    nat, wilds, _ = _split(hand)
    by = _by_rank(nat)
    out = []
    for base in range(RANK_MIN, RANK_MAX):              # 2 consecutive triples
        combo, need = [], 0
        for r in range(base, base + 2):
            take = by.get(r, [])[:3]
            combo += take
            need  += 3 - len(take)
        if need <= len(wilds):
            combo += wilds[:need]
            if len(combo) == 6:
                out.append(combo)
    return out

def gen_hungs(hand, wild_rank):
    """Full houses (triple + pair, distinct ranks)."""
    nat, wilds, _ = _split(hand)
    by = _by_rank(nat)
    ranks = sorted(by.keys())
    out = []
    for tr in ranks:
        for pr in ranks:
            if tr == pr:
                continue
            tcs, pcs = by[tr][:3], by[pr][:2]
            need = (3 - len(tcs)) + (2 - len(pcs))
            if tcs and pcs and need <= len(wilds):
                combo = tcs + pcs + wilds[:need]
                if len(combo) == 5:
                    out.append(combo)
    return out

def gen_bombs(hand, wild_rank):
    nat, wilds, jok = _split(hand)
    by = _by_rank(nat)
    out = []
    for _, cs in by.items():
        for n in range(4, len(cs) + len(wilds) + 1):
            k = min(len(cs), n)
            w = n - k
            if k >= 1 and w <= len(wilds):
                out.append(cs[:k] + wilds[:w])
    smalls = [c for c in jok if c.rank == 15]
    bigs   = [c for c in jok if c.rank == 16]
    if len(smalls) >= 2 and len(bigs) >= 2:
        out.append(smalls[:2] + bigs[:2])                # joker bomb
    suited = defaultdict(dict)
    for c in nat:
        suited[c.suit].setdefault(c.rank, c)
    for _, by_r in suited.items():                       # straight flush
        for base in range(RANK_MIN, RANK_MAX - 3):
            window  = range(base, base + 5)
            present = [r for r in window if r in by_r]
            missing = [r for r in window if r not in by_r]
            if len(missing) <= len(wilds):
                combo = [by_r[r] for r in present] + wilds[:len(missing)]
                if len(combo) == 5:
                    out.append(combo)
    return out

def all_bomb_combos(hand, wild_rank):
    seen, out = set(), []
    for combo in gen_bombs(hand, wild_rank):
        v = _typed(combo, wild_rank, BOMB_TYPES)
        if not v:
            continue
        key = tuple(sorted(c.id for c in combo))
        if key in seen:
            continue
        seen.add(key)
        out.append(combo)
    return out

def _bomb_strength(combo, wild_rank):
    """Sortable strength roughly matching beats_hand ordering among bombs."""
    t, p = get_hand_type_and_power(combo, wild_rank)
    if t == "Joker Bomb":
        return (100.0, p)
    if t == "Straight Flush":
        return (5.5, p)          # SF beats <=5 bombs, loses to >=6 bombs
    return (float(len(combo)), p)


# ── beating a specific table hand ──────────────────────────────────────────

def _beats_same_type(hand, table, t_type, n, wild_rank):
    if t_type == "Single":
        combos = [[c] for c in hand]
    elif t_type in ("Pair", "Triple", "Bomb"):
        combos = gen_same_rank(hand, n, wild_rank)
    elif t_type == "Straight":
        combos = gen_straights(hand, wild_rank)
    elif t_type == "Tractor":
        combos = gen_tractors(hand, wild_rank)
    elif t_type == "Steel Board":
        combos = gen_steelboards(hand, wild_rank)
    elif t_type == "Hung":
        combos = gen_hungs(hand, wild_rank)
    else:
        combos = []              # SF / Joker Bomb tables: only bombs beat them
    out = []
    for combo in combos:
        if len(combo) == n and beats_hand(combo, table, wild_rank):
            tt, _ = get_hand_type_and_power(combo, wild_rank)
            if tt == t_type:
                out.append(combo)
    return out


# ── leading ────────────────────────────────────────────────────────────────

DISPOSE_MAX = 10   # combos at/under this value are "disposable" low cards

def _lead(bot, wild_rank, opponents, urgent):
    hand = bot.hand
    bombs = _bomb_rank_counts(hand)
    cands = []

    def add(combos, want):
        for c in combos:
            v = _typed(c, wild_rank, want)
            if v and not _breaks_bomb(c, bombs):   # never split a standing bomb to lead
                cands.append((v[1], c))             # (power, combo)

    add(gen_steelboards(hand, wild_rank), ("Steel Board",))
    add(gen_tractors(hand, wild_rank),    ("Tractor",))
    add(gen_straights(hand, wild_rank),   ("Straight",))
    add(gen_hungs(hand, wild_rank),       ("Hung",))
    add(gen_same_rank(hand, 3, wild_rank),("Triple",))
    add(gen_same_rank(hand, 2, wild_rank),("Pair",))
    for c in hand:
        v = _typed([c], wild_rank, ("Single",))
        if v and not _breaks_bomb([c], bombs):
            cands.append((v[1], [c]))

    if not cands:   # everything left is a bomb — must still lead, so lead lowest card
        return [min(hand, key=lambda c: card_compare_rank(c.rank, wild_rank))]

    # Endgame: a dangerous opponent is nearly out. Don't hand them a cheap card
    # to finish on — lead a long combo they probably can't match.
    if urgent and opponents:
        longs = [c for _, c in cands if len(c) >= 5]
        if longs:
            longs.sort(key=lambda c: (-len(c), get_hand_type_and_power(c, wild_rank)[1]))
            return longs[0]

    # Prefer to unload the most LOW cards in one play — this is what makes the
    # bot bury a low pair inside a full house, lead tractors/straights, etc.
    # "Disposable" = value at/under DISPOSE_MAX; high combos (J and up, level
    # card, jokers) are held back as control.
    disposable = [(p, c) for (p, c) in cands if p <= DISPOSE_MAX]
    if disposable:
        disposable.sort(key=lambda it: (-len(it[1]), it[0], _nwilds(it[1])))
        return disposable[0][1]

    # Only high cards remain — lead the lowest, smallest thing.
    cands.sort(key=lambda it: (it[0], len(it[1]), _nwilds(it[1])))
    return cands[0][1]


def _committed_ids(hand, wild_rank):
    """Card ids tied up in a big multi-card structure we'd rather not fragment
    just to win a small trick (keeping them intact = fewer plays to go out)."""
    remaining = list(hand); used = set()
    for gen, want in ((gen_steelboards, "Steel Board"), (gen_tractors, "Tractor"),
                      (gen_straights, "Straight"), (gen_hungs, "Hung")):
        changed = True
        while changed:
            changed = False
            for c in gen(remaining, wild_rank):
                t, _ = get_hand_type_and_power(c, wild_rank)
                if t == want and all(cd in remaining for cd in c):
                    for cd in c:
                        used.add(cd.id); remaining.remove(cd)
                    changed = True; break
    return used


# ── following ──────────────────────────────────────────────────────────────

def _follow(bot, game, wild_rank, opponents, holder_is_partner,
            endgame, urgent, controlling_opp, opp_ahead=False, partner_low=False):
    hand  = bot.hand
    table = game.table_hand
    t_type, t_power = get_hand_type_and_power(table, wild_rank)
    n = len(table)

    same    = [] if t_type in BOMB_TYPES else _beats_same_type(hand, table, t_type, n, wild_rank)
    bombs   = [c for c in all_bomb_combos(hand, wild_rank) if beats_hand(c, table, wild_rank)]

    # 1) If any legal answer empties our hand, go out — finishing always helps,
    #    even over a partner and even if it means spending a bomb.
    for combo in same + bombs:
        if len(combo) == len(hand):
            return combo

    # 2) Partner is already winning this trick — don't overtake them.
    if holder_is_partner:
        return None

    # Don't shatter a standing bomb just to win an ordinary trick.
    bomb_counts = _bomb_rank_counts(hand)
    same = [c for c in same if not _breaks_bomb(c, bomb_counts)]

    # 3) Cheapest ordinary (non-bomb) beat — but prefer one that doesn't break a
    #    big structure; if only structure-breaking beats exist and the trick
    #    isn't vital, pass to keep the hand efficient.
    if same:
        same.sort(key=lambda c: get_hand_type_and_power(c, wild_rank)[1])
        committed = _committed_ids(hand, wild_rank)
        clean = [c for c in same if not any(cd.id in committed for cd in c)]
        vital = (endgame or controlling_opp is not None or opp_ahead
                 or partner_low or len(hand) <= 8)
        if clean:
            same = clean
        elif not vital:
            return None
        cheapest = same[0]
        cp = get_hand_type_and_power(cheapest, wild_rank)[1]
        if vital or cp <= CONTROL_VALUE:
            return cheapest
        return None

    # 4) No ordinary beat — spend a bomb only once we're in the endgame (someone
    #    on either side <= 10 cards) or to break a controlling opponent. Before
    #    that, save it.
    if not bombs:
        return None
    if not (endgame or controlling_opp is not None or opp_ahead or partner_low):
        return None
    bombs.sort(key=lambda c: _bomb_strength(c, wild_rank))   # spend the cheapest
    return bombs[0]


# ── entry point ─────────────────────────────────────────────────────────────

def choose_play(bot, game, tracker, all_players):
    """Return a list of Card to play, or None to pass."""
    hand = bot.hand
    if not hand:
        return None
    wild_rank = game.wild_rank

    finished  = {id(p) for p in tracker.rankings} if tracker else set()
    opponents = [p for p in all_players
                 if p.team != bot.team and id(p) not in finished and p.hand]
    teammates = [p for p in all_players
                 if p.team == bot.team and p is not bot and id(p) not in finished and p.hand]

    holder = getattr(game, "highest_play_player", None)
    holder_is_partner = (holder is not None and holder is not bot
                         and holder.team == bot.team and bool(holder.hand))

    min_opp = min((len(p.hand) for p in opponents), default=99)
    # "Endgame" = anyone NOT on the opposing team (this bot or a teammate) OR any
    # opponent has dropped to <= 10 cards. Bombs are saved until this point, then
    # used freely to take control; before it, they're held back.
    own_sizes = [len(hand)] + [len(p.hand) for p in teammates]
    endgame = (min(own_sizes) <= ENDGAME_CARDS) or (min_opp <= ENDGAME_CARDS)
    urgent  = min_opp <= VERY_LOW

    # A "controlling" opponent = one who has won noticeably more tricks than
    # anyone else (they keep starting hands and dictating play).
    controlling_opp = None
    tw = getattr(game, "trick_wins", {}) or {}
    if opponents and tw:
        ranked = sorted(opponents, key=lambda p: tw.get(p.position, 0), reverse=True)
        top = ranked[0]
        top_wins = tw.get(top.position, 0)
        rest = [tw.get(p.position, 0) for p in all_players if p is not top]
        if top_wins >= 3 and top_wins >= (max(rest) if rest else 0) + 2:
            controlling_opp = top

    # An opponent who holds the trick while at least 3 cards ahead of us is
    # "running" — worth spending a bomb to break, even before the <=10 endgame.
    opp_holds = (holder is not None and holder is not bot
                 and holder.team != bot.team and bool(holder.hand))
    opp_ahead = opp_holds and len(holder.hand) <= len(hand) - 3
    # A teammate about to finish is worth protecting by seizing the lead.
    partner_low = any(len(t.hand) <= 4 for t in teammates)

    if not game.table_hand:
        return _lead(bot, wild_rank, opponents, urgent)
    return _follow(bot, game, wild_rank, opponents, holder_is_partner,
                   endgame, urgent, controlling_opp, opp_ahead, partner_low)