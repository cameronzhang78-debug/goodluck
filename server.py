"""
server.py — Guan Dan WebSocket Server
Run with: uvicorn server:app --reload
"""

import json
import time
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from guan_dan import (
    Player, GameSession, FinishTracker, MatchSession,
    cards, dealing_cards, process_player_action, Card, beats_hand,
)
import bot_ai

app = FastAPI()

print("=" * 60)
print("🚀 SERVER STARTING — build marker: TRIBUTE-GATE-v3")
print("   (sequential tribute display, bot tribute_state gate,")
print("    Tribute-1-is-1st-place ordering)")
print("=" * 60)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Serve the game client from the same server, so the deployed app is a single
# URL: visiting it loads the page, and the page opens its WebSocket back to the
# same host (no separate static host, no CORS). Keep the .html file next to this
# server file.
import os, glob
from fastapi.responses import FileResponse, JSONResponse

_HERE = os.path.dirname(os.path.abspath(__file__))
HTML_FILE = os.path.join(_HERE, "guandan_game_animal_crossing.html")

@app.get("/")
async def index():
    # Prefer the known client file; if it was renamed, fall back to any .html
    # sitting next to this server so the page is still served. Only if there's
    # genuinely no HTML in the repo do we report the real problem.
    if os.path.exists(HTML_FILE):
        return FileResponse(HTML_FILE)
    others = sorted(glob.glob(os.path.join(_HERE, "*.html")))
    if others:
        return FileResponse(others[0])
    return JSONResponse(
        {"error": "No game .html file was found next to server.py in the repo. "
                  "Commit guandan_game_animal_crossing.html to the repo root."},
        status_code=500,
    )

SERVER_VERSION = "single-isolated-v1"  # bump when deploying; check via /health

@app.get("/health")
async def health():
    return {"ok": True, "version": SERVER_VERSION,
            "html_present": os.path.exists(HTML_FILE),
            "html_files": [os.path.basename(p) for p in glob.glob(os.path.join(_HERE, "*.html"))]}

# Serve static assets that sit next to server.py in the repo — e.g. thumbnail.png
# (the link-preview image) and the background .mp3. Registered after the routes
# above so "/", "/health" and the /ws/* sockets always win; only safe file types
# are served and path traversal is blocked.
_ASSET_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".ico", ".mp3", ".ogg", ".css", ".js"}

@app.get("/{fname:path}")
async def asset(fname: str):
    safe = os.path.normpath(os.path.join(_HERE, fname))
    if (safe.startswith(_HERE + os.sep)
            and os.path.isfile(safe)
            and os.path.splitext(safe)[1].lower() in _ASSET_EXT):
        return FileResponse(safe)
    return JSONResponse({"error": "not found"}, status_code=404)

# ── LOBBY STATE ───────────────────────────────────────────────────────────────
connections: dict[int, WebSocket] = {}
bot_seats: set[int] = set()            # seats whose players disconnected — now driven by a bot

players: list[Player] = []
match: MatchSession | None = None     # tracks rounds/high-card progression across the whole match
game: GameSession | None = None       # the CURRENT round's live trick-taking session
tracker: FinishTracker | None = None  # finish order tracker for the current round

# Tribute state for the round currently being set up (None when no tribute pending)
tribute_state: dict | None = None

# tribute_complete can arrive at the server well before the client has
# finished walking through its own sequential tribute display (each pair
# gets its own "Team Won" / "Tribute N + card" / "select" / "return card"
# sequence — see guandan_game-46.html's tributePhase walker). Since bot
# pairs can resolve near-instantly, tribute_complete might fire while the
# client is still showing pair 1's very first banner with an entire
# second pair's walkthrough still ahead of it. So the bot lock has to
# cover the WORST case: tribute_complete arriving at the very start of
# the client's walk, not just the tail end of it.
#
# These mirror the client's per-phase constants exactly — keep in sync
# with guandan_game-46.html (TEAM_WON_MS, TRIBUTE_CARD_SHOWN_MS,
# MIN_SELECTING_MS, WINNER_CARD_VIEW_MS, ROUND_BEGINS_BANNER_MS).
TEAM_WON_MS            = 6000
TRIBUTE_CARD_SHOWN_MS  = 2500
MIN_SELECTING_MS       = 1500
WINNER_CARD_VIEW_MS    = 2500
ROUND_BEGINS_BANNER_MS = 2500
ROUND_BEGIN_SAFETY_MARGIN_MS = 2000  # absorbs network/render jitter on top

def round_begin_delay_seconds(num_pairs: int) -> float:
    """UPPER BOUND on how long the client's tribute overlay could still be
    showing after tribute_complete is sent. Bots wait for the client to say
    its overlay has cleared (the "ui_ready" action) and fall back to this
    bound only if that message never arrives — a blind fixed wait froze the
    table for the full duration even when the player had already skipped
    ahead, or when no overlay was shown at all."""
    per_pair_ms = TRIBUTE_CARD_SHOWN_MS + MIN_SELECTING_MS + WINNER_CARD_VIEW_MS
    total_ms = TEAM_WON_MS + per_pair_ms * max(num_pairs, 1) + ROUND_BEGINS_BANNER_MS + ROUND_BEGIN_SAFETY_MARGIN_MS
    return total_ms / 1000.0

round_lock_until: float = 0.0
BOT_MOVE_DELAY: float = 1.3   # seconds a bot "thinks" before each move, for a natural pace


# ── BROADCAST HELPERS ─────────────────────────────────────────────────────────

async def broadcast(message: dict):
    data = json.dumps(message)
    for ws in connections.values():
        try:
            await ws.send_text(data)
        except Exception:
            pass


async def send_to(seat: int, message: dict):
    ws = connections.get(seat)
    if ws:
        await ws.send_text(json.dumps(message))


async def broadcast_game_state():
    """Send each player the full game state, hiding everyone else's hand."""
    if game is None:
        return
    for seat, ws in connections.items():
        state = {
            "type": "game_state",
            "current_turn": game.current_turn,
            "wild_rank": game.wild_rank,
            "round_number": match.round_number if match else 1,
            "team_scores": {
                "0": match.RANK_SEQUENCE[match.team_scores[0]] if match else 2,
                "1": match.RANK_SEQUENCE[match.team_scores[1]] if match else 2,
            },
            "table_hand": [c.to_dict() for c in game.table_hand],
            "highest_play_player": (
                game.highest_play_player.name if game.highest_play_player else None
            ),
            "players": [
                {
                    "name": p.name,
                    "position": p.position,
                    "team": p.team,
                    "hand_count": len(p.hand),
                    "hand": [c.to_dict() for c in p.hand] if p.position == seat else [],
                }
                for p in players
            ],
            "rankings": [p.name for p in tracker.rankings] if tracker else [],
            "your_seat": seat,
        }
        try:
            await ws.send_text(json.dumps(state))
        except Exception:
            pass


async def broadcast_tribute_state():
    if tribute_state is None:
        return
    pairs_view = [
        {
            "giver_seat":    p["giver_seat"],
            "receiver_seat": p["receiver_seat"],
            "resolved":      p["resolved"],
            "given":         True,
            "tribute_card":  p.get("tribute_card"),
            "return_card":   p.get("return_card"),
        }
        for p in tribute_state["pairs"]
    ]
    await broadcast({"type": "tribute_state", "pairs": pairs_view})


# ── ROUND / MATCH FLOW ────────────────────────────────────────────────────────

def reset_card_ids():
    # Intentionally a no-op. Card ids used to restart at 0 every round, which
    # meant round N+1's cards reused round N's ids. The client keys its hand
    # (and its card selection) off those ids, so colliding ids let stale cards
    # survive a round change and produced "Cards not found in hand" when they
    # were later played. Ids are now unique for the life of the process.
    pass


async def start_match():
    global match, players
    match = MatchSession(players)
    await start_round(first_round=True)


async def start_round(first_round=False):
    global game, tracker

    reset_card_ids()
    match.start_new_round()
    game = match.game
    tracker = FinishTracker()

    await broadcast({
        "type": "round_start",
        "round_number": match.round_number,
        "wild_rank": match.current_high_card,
        "first_round": first_round,
    })
    await broadcast_game_state()


async def begin_tribute_phase(previous_rankings):
    """
    Deal new round first, THEN do tribute on the fresh hands.
    """
    global tribute_state, game, tracker

    pairs = match.calculate_tribute_pairs(previous_rankings)

    # DEBUG: force a genuine DOUBLE tribute every round (same pair shape as a
    # real 1st+2nd+3rd sweep), regardless of what the natural rules produced.
    pairs = [
        {"giver": previous_rankings[5], "receiver": previous_rankings[0]},
        {"giver": previous_rankings[4], "receiver": previous_rankings[1]},
    ]
    print("🔧 DEBUG: Forcing DOUBLE tribute (always)")

    # Check joker escape
    all_givers = [players[pr["giver"].position] for pr in pairs]
    if match.can_reject_tribute(pairs, all_givers):
        await broadcast({"type": "tribute_none", "message": "Tribute escaped!"})
        await start_round()
        return

    # Deal the new round NOW so players have cards during tribute
    reset_card_ids()
    match.start_new_round()
    game = match.game
    tracker = FinishTracker()

    # Send round_start so frontend knows new cards are coming
    await broadcast({
        "type": "round_start",
        "round_number": match.round_number,
        "wild_rank": match.current_high_card,
        "first_round": False,
    })

    # Build tribute state
    tribute_state = {
        "pairs": [
            {
                "giver_seat":    pr["giver"].position,
                "receiver_seat": pr["receiver"].position,
                "tribute_card":  None,
                "return_card":   None,
                "resolved":      False,
            }
            for pr in pairs
        ]
    }

    # Auto-give each loser's highest card to winner
    for i, pr in enumerate(pairs):
        giver    = players[pr["giver"].position]
        receiver = players[pr["receiver"].position]
        highest  = match.get_highest_card(giver, match.current_high_card)
        if highest:
            giver.hand = [c for c in giver.hand if c.id != highest.id]
            receiver.hand.append(highest)
            tribute_state["pairs"][i]["tribute_card"] = highest.to_dict()
            print(f"🎁 {giver.name} gave {highest} to {receiver.name}. Receiver has {len(receiver.hand)} cards")

    await broadcast({
        "type": "tribute_begin",
        "pairs": [
            {
                "giver_seat":    p["giver_seat"],
                "receiver_seat": p["receiver_seat"],
                "tribute_card":  p["tribute_card"],
                "resolved":      p["resolved"],
                "return_card":   p.get("return_card"),
            }
            for p in tribute_state["pairs"]
        ],
        "message": "Tribute! Winner: select a card (under Jack) to return.",
    })
    await broadcast_game_state()


async def handle_tribute_action(seat: int, msg: dict):
    """
    Only one action needed: tribute_return (receiver picks card to give back).
    The give step is automatic in begin_tribute_phase.
    """
    global tribute_state

    if tribute_state is None:
        await send_to(seat, {"type": "error", "message": "No tribute pending."})
        return

    action = msg.get("action")

    if action == "tribute_return":
        pair_entry = next(
            (p for p in tribute_state["pairs"]
             if p["receiver_seat"] == seat and not p["resolved"]),
            None
        )
        if pair_entry is None:
            await send_to(seat, {"type": "error", "message": "You are not a tribute receiver."})
            return

        card_id = msg.get("card_id")
        receiver = players[seat]
        giver    = players[pair_entry["giver_seat"]]

        return_card = next((c for c in receiver.hand if c.id == card_id), None)
        if return_card is None:
            await send_to(seat, {"type": "error", "message": "Card not found in your hand."})
            return

        if not match.is_valid_tribute_return(return_card, match.current_high_card):
            await send_to(seat, {
                "type": "error",
                "message": "Must return a card ranked 10 or lower, not the wild card or a joker."
            })
            return

        receiver.hand = [c for c in receiver.hand if c.id != return_card.id]
        giver.hand.append(return_card)
        pair_entry["resolved"] = True
        pair_entry["return_card"] = return_card.to_dict()

        print(f"🎁 Tribute return: {receiver.name} -> {giver.name}: {return_card}")

        await broadcast({
            "type": "tribute_result",
            "success": True,
            "message": f"{receiver.name} returned a card to {giver.name}.",
        })
        # Full multi-pair snapshot, so every client sees every pair's cards —
        # not just the pair the acting player belongs to.
        await broadcast_tribute_state()
        await broadcast_game_state()
        await check_tribute_complete()
        return

    await send_to(seat, {"type": "error", "message": "Invalid tribute action."})


async def check_tribute_complete():
    global tribute_state, round_lock_until

    if all(p["resolved"] for p in tribute_state["pairs"]):
        num_pairs = len(tribute_state["pairs"])
        tribute_state = None
        round_lock_until = time.monotonic() + round_begin_delay_seconds(num_pairs)
        await broadcast({"type": "tribute_complete", "message": "Tribute done! Game begins — loser goes first."})
        await broadcast_game_state()  # send final hands, don't re-deal


async def handle_round_end():
    import asyncio
    finished = tracker.rankings
    last_player = next(p for p in players if p not in finished)
    full_rankings = finished + [last_player]

    match_over = match.advance_round(full_rankings)

    await broadcast({
        "type": "round_end",
        "rankings": [p.name for p in full_rankings],
        "winning_team": full_rankings[0].team,
        "team_scores": {
            "0": match.RANK_SEQUENCE[match.team_scores[0]],
            "1": match.RANK_SEQUENCE[match.team_scores[1]],
        },
        "new_high_card": match.current_high_card,
        "match_over": match_over,
    })

    if match_over:
        await broadcast({
            "type": "match_over",
            "winner_team": match.winner_team,
            "message": f"Team {match.winner_team} wins the match!",
            "final_rankings": [p.name for p in full_rankings],
        })
        return

    # Wait a moment for round_end to display before tribute
    await asyncio.sleep(2.0)
    # Pass full_rankings (the JUST-finished round's order) to tribute
    await begin_tribute_phase(full_rankings)


# ── WEBSOCKET ENDPOINT ────────────────────────────────────────────────────────

def bot_choose_play(bot_player, game, tracker, all_players):
    """Delegates to the strategic bot in bot_ai.py (shared by single-player
    bots and disconnected-seat takeovers)."""
    return bot_ai.choose_play(bot_player, game, tracker, all_players)


async def run_bot(seat: int):
    """Drives a disconnected player's seat for the rest of the match.

    Persists across rounds: the loop is gated on membership in `bot_seats`
    (cleared only when a fresh match starts), so it keeps playing round after
    round instead of stopping when the current round's finish tracker fills.
    Transient states (round-begin lock, pending tribute, between-round resets)
    are skipped, not treated as reasons to quit."""
    import asyncio
    print(f"🤖 Bot taking over seat {seat}")
    while seat in bot_seats:
        await asyncio.sleep(BOT_MOVE_DELAY)
        if seat in connections:                     # human reclaimed the seat
            bot_seats.discard(seat)
            break
        if game is None or tracker is None:          # between rounds / match reset — wait
            continue
        if time.monotonic() < round_lock_until:      # let the round-begins banner play out
            continue
        if tribute_state is not None:                # a tribute is pending — don't act yet
            continue
        if game.current_turn != seat:                # not our turn
            continue

        bot_player = players[seat]
        if not bot_player.hand:                      # already finished this round — wait for next
            continue

        chosen = bot_choose_play(bot_player, game, tracker, players)

        if chosen:
            success, msg = process_player_action(game, bot_player, chosen, tracker)
            if success:
                await broadcast({"type": "action_result", "success": True, "message": f"Bot_{seat} played."})
                await broadcast_game_state()
                if tracker and len(tracker.rankings) == 5:
                    await handle_round_end()
            else:
                # Chosen hand was somehow rejected — pass instead.
                process_player_action(game, bot_player, None, tracker)
                await broadcast({"type": "passed", "seat": seat})
                await broadcast_game_state()
        else:
            process_player_action(game, bot_player, None, tracker)
            await broadcast({"type": "passed", "seat": seat})
            await broadcast({"type": "action_result", "success": True, "message": f"Bot_{seat} passed."})
            await broadcast_game_state()

    print(f"🤖 Bot for seat {seat} stopped.")


@app.websocket("/ws/single")
async def websocket_single(websocket: WebSocket):
    """Single player — human takes seat 0, bots fill seats 1-5."""
    import asyncio

    await websocket.accept()
    human_seat = 0

    # Reset everything for a fresh single player game
    # Per-connection game state. These are LOCALS of this handler (not module
    # globals) so two people playing single-player at the same time each get
    # their own isolated board. Sharing one global game was what let a second
    # player's bots move the first player's turn -> "Not your turn!".
    players = [Player(f"Player_{i}", i, i % 2) for i in range(6)]
    match   = None
    game    = None
    tracker = None
    tribute_state = None

    # Fake connections dict — just the human
    local_connections = {human_seat: websocket}

    async def send(msg):
        try:
            await websocket.send_text(json.dumps(msg))
        except Exception:
            pass

    async def broadcast_local(msg):
        await send(msg)

    async def broadcast_state_local():
        if game is None: return
        state = {
            "type": "game_state",
            "current_turn": game.current_turn,
            "wild_rank": game.wild_rank,
            "round_number": match.round_number if match else 1,
            "team_scores": {
                "0": match.RANK_SEQUENCE[match.team_scores[0]] if match else 2,
                "1": match.RANK_SEQUENCE[match.team_scores[1]] if match else 2,
            },
            "table_hand": [c.to_dict() for c in game.table_hand],
            "highest_play_player": game.highest_play_player.name if game.highest_play_player else None,
            "players": [
                {
                    "name": p.name,
                    "position": p.position,
                    "team": p.team,
                    "hand_count": len(p.hand),
                    "hand": [c.to_dict() for c in p.hand] if p.position == human_seat else [],
                }
                for p in players
            ],
            "rankings": [p.name for p in tracker.rankings] if tracker else [],
            "your_seat": human_seat,
        }
        await send(state)

    async def play_bot_turns(my_gen=None):
        """Play all consecutive bot turns then stop. Called after each human action.
        my_gen MUST be captured by the caller at the moment the task is created
        (asyncio.create_task schedules but doesn't run immediately — capturing
        round_generation[0] as this function's first line would read whatever
        generation is current when the task actually starts, which can be
        AFTER a new round has already begun, defeating the whole guard)."""
        import asyncio
        if my_gen is None:
            my_gen = round_generation[0]  # fallback for any call site not yet updated
        # Re-entrancy guard: if a driver is already stepping the bots, a second
        # scheduled task must NOT run — two concurrent loops interleave across the
        # awaits below and double-step the turn, which skips the human's seat and
        # produces the "Not your turn!" desync. The running loop already handles
        # every consecutive bot turn until it reaches the human, so redundant
        # tasks can just return.
        if bot_running[0]:
            return
        bot_running[0] = True
        try:
          while game is not None and gamestarted[0]:
            if round_generation[0] != my_gen:
                return  # a new round has started since this task began — stop, it's stale
            if tribute_state is not None:
                return  # a tribute is pending — bots must not act until it's fully resolved
            if len(tracker.rankings) >= 5:
                asyncio.create_task(handle_round_end_local())
                return
            if game.current_turn == human_seat:
                return  # human's turn, stop

            seat = game.current_turn
            bot_player = players[seat]

            if not bot_player.hand:
                game.next_turn()
                continue

            await asyncio.sleep(BOT_MOVE_DELAY)

            if not gamestarted[0]: return
            if round_generation[0] != my_gen:
                return  # round changed while sleeping — this task is stale, abort
            if tribute_state is not None:
                return  # a tribute became pending while sleeping — stop
            if len(tracker.rankings) >= 5:
                asyncio.create_task(handle_round_end_local())
                return
            if game.current_turn == human_seat:
                return

            seat = game.current_turn
            bot_player = players[seat]

            try:
                chosen = bot_choose_play(bot_player, game, tracker, players)
            except Exception as e:
                # A bot decision must never freeze the turn. Fall back to a pass
                # so play continues and the human still gets their turn.
                print(f"⚠️ bot_choose_play error for seat {seat}: {e}")
                chosen = None
            if chosen:
                success, _ = process_player_action(game, bot_player, chosen, tracker)
                if success:
                    await broadcast_local({"type": "action_result", "success": True, "message": "Bot played."})
                    await broadcast_state_local()
                    if len(tracker.rankings) >= 5:
                        asyncio.create_task(handle_round_end_local())
                        return
                else:
                    process_player_action(game, bot_player, None, tracker)
                    await broadcast_local({"type": "passed", "seat": bot_player.position})
                    await broadcast_state_local()
            else:
                process_player_action(game, bot_player, None, tracker)
                await broadcast_local({"type": "passed", "seat": bot_player.position})
                await broadcast_local({"type": "action_result", "success": True, "message": "Bot passed."})
                await broadcast_state_local()
        finally:
            bot_running[0] = False

    gamestarted = [False]
    bot_running = [False]   # guard: only ONE play_bot_turns driver runs at a time
    ui_ready = asyncio.Event()   # set when the client's tribute overlay clears
    round_generation = [0]  # bumped every time a new round is dealt; stale bot tasks check this and bail out

    round_ending = [False]  # guard against double round-end

    async def handle_round_end_local():
        import asyncio, sys
        if round_ending[0]:
            print("⚠️ handle_round_end_local called twice, ignoring")
            return
        round_ending[0] = True
        print("🏁 handle_round_end_local called!")
        sys.stdout.flush()
        # Stop bots via flag
        gamestarted[0] = False
        # Build full 6-player rankings — finished players first, then remaining by card count
        finished = list(tracker.rankings)
        remaining = [p for p in players if p not in finished]
        remaining.sort(key=lambda p: len(p.hand))
        full_rankings = finished + remaining
        match_over = match.advance_round(full_rankings)
        await broadcast_local({
            "type": "round_end",
            "rankings": [p.name for p in full_rankings],
            "winning_team": full_rankings[0].team,
            "team_scores": {
                "0": match.RANK_SEQUENCE[match.team_scores[0]],
                "1": match.RANK_SEQUENCE[match.team_scores[1]],
            },
            "new_high_card": match.current_high_card,
            "match_over": match_over,
        })
        if match_over:
            await broadcast_local({"type": "match_over", "winner_team": match.winner_team, "message": f"Team {match.winner_team} wins!"})
            return

        print(">>> AFTER SLEEP, BEFORE START_SINGLE_ROUND <<")
        try:
            # Deal new round FIRST so players have cards during tribute
            await start_single_round(suppress_bots=True)
            print(f"✅ start_single_round done. Player hands: {[len(p.hand) for p in players]}")
        except Exception as e:
            import traceback
            print(f"❌ start_single_round FAILED: {e}")
            traceback.print_exc()
            return

        # Now check for tribute
        pairs = match.calculate_tribute_pairs(full_rankings)

        # DEBUG: force a genuine DOUBLE tribute every round (same pair shape
        # as a real 1st+2nd+3rd sweep), regardless of what the natural rules
        # produced — this guarantees the double-tribute path is exercised
        # instead of sometimes falling through to a natural single pair.
        pairs = [
            {"giver": full_rankings[5], "receiver": full_rankings[0]},
            {"giver": full_rankings[4], "receiver": full_rankings[1]},
        ]
        print("🔧 DEBUG single: Forcing DOUBLE tribute (always)")

        all_givers = [players[pr["giver"].position] for pr in pairs]
        big_jokers = sum(1 for g in all_givers for c in g.hand if c.is_joker and c.rank == 16)
        print(f"🎁 Single tribute - givers: {[g.name for g in all_givers]}, big jokers: {big_jokers}")
        import sys; sys.stdout.flush()
        print(">>> REACHING TRY BLOCK NOW <<<")
        sys.stdout.flush()
        try:
            # Auto-give highest card from all givers immediately
            print(f"🃏 Hand sizes before tribute:")
            for p in players:
                print(f"   {p.name}: {len(p.hand)} cards")
            tribute_cards = {}
            for pr in pairs:
                giver    = players[pr["giver"].position]
                receiver = players[pr["receiver"].position]
                highest  = match.get_highest_card(giver, match.current_high_card)
                if highest:
                    giver.hand = [c for c in giver.hand if c.id != highest.id]
                    receiver.hand.append(highest)
                    tribute_cards[pr["giver"].position] = highest.to_dict()
                    print(f"🎁 {giver.name} gave {highest} to {receiver.name}. Receiver has {len(receiver.hand)} cards")
        except Exception as e:
            print(f"❌ TRIBUTE ERROR: {e}")
            import traceback; traceback.print_exc()
            return

        human_is_receiver = any(pr["receiver"].position == human_seat for pr in pairs)

        # Set up tribute_state for EVERY tribute, win or lose — the animation
        # should play for everyone so it's clear who traded with whom. The only
        # difference when the human lost (or was a giver) is that there's no
        # card for them to pick, so every pair is pre-resolved below and the
        # client shows the same walkthrough minus the "select a card" prompt.
        nonlocal tribute_state
        tribute_state = {
            "pairs": [
                {
                    "giver_seat":    pr["giver"].position,
                    "receiver_seat": pr["receiver"].position,
                    "tribute_card":  tribute_cards.get(pr["giver"].position),
                    "return_card":   None,
                    "resolved":      False,
                    "given":         True,
                }
                for pr in pairs
            ]
        }

        # Auto-resolve every pair whose receiver is a bot (the human-receiver
        # pair, if any, is left unresolved for the player to complete).
        for pe in tribute_state["pairs"]:
            if pe["receiver_seat"] == human_seat:
                continue
            bot_receiver = players[pe["receiver_seat"]]
            bot_giver    = players[pe["giver_seat"]]
            valid = [c for c in bot_receiver.hand
                     if not c.is_joker and c.rank != match.current_high_card and c.rank <= 10]
            if valid:
                ret = min(valid, key=lambda c: c.rank)
                bot_receiver.hand = [c for c in bot_receiver.hand if c.id != ret.id]
                bot_giver.hand.append(ret)
                pe["return_card"] = ret.to_dict()
            pe["resolved"] = True

        await broadcast_local({
            "type": "tribute_begin",
            "pairs": [{"giver_seat": p["giver_seat"], "receiver_seat": p["receiver_seat"],
                       "tribute_card": p["tribute_card"], "return_card": p.get("return_card"),
                       "resolved": p["resolved"]} for p in tribute_state["pairs"]],
            "message": "Select a card (10 or lower) to return!" if human_is_receiver
                       else "Tribute in progress...",
        })
        await broadcast_state_local()

        # If the human wasn't a receiver, nothing is left to resolve — the
        # animation is purely informational. Clear tribute_state now (so play
        # isn't blocked), tell the client the tribute is done (its final
        # winner_card phase waits for this before showing "Round X begins!"),
        # and let its walkthrough drive ui_ready.
        if not human_is_receiver:
            tribute_state = None
            await broadcast_local({"type": "tribute_complete", "message": "Tribute done!"})
            asyncio.create_task(_delayed_bot_turns(round_generation[0], round_begin_delay_seconds(len(pairs))))
        return

    async def broadcast_tribute_state_local():
        if tribute_state is None: return
        pairs_view = [{"giver_seat": p["giver_seat"], "receiver_seat": p["receiver_seat"],
                       "resolved": p["resolved"], "given": p.get("given", True),
                       "tribute_card": p.get("tribute_card"), "return_card": p.get("return_card")}
                      for p in tribute_state["pairs"]]
        await send({"type": "tribute_state", "pairs": pairs_view})
        await broadcast_state_local()

    async def _delayed_bot_turns(my_gen=None, delay_seconds=None):
        if my_gen is None:
            my_gen = round_generation[0]
        if delay_seconds is None:
            delay_seconds = round_begin_delay_seconds(1)  # fallback
        # Wait for the client to report its tribute overlay has cleared, and
        # only fall back to the timeout if that never arrives. Waiting the
        # full timeout unconditionally left the table frozen for ~20s after
        # every round.
        ui_ready.clear()
        try:
            await asyncio.wait_for(ui_ready.wait(), timeout=delay_seconds)
        except asyncio.TimeoutError:
            pass
        if round_generation[0] != my_gen:
            return  # round already moved on (shouldn't happen, but be safe)
        if game and gamestarted[0] and game.current_turn != human_seat:
            await play_bot_turns(my_gen)

    async def check_tribute_complete_local():
        nonlocal tribute_state
        if tribute_state and all(p["resolved"] for p in tribute_state["pairs"]):
            num_pairs = len(tribute_state["pairs"])
            tribute_state = None
            await send({"type": "tribute_complete", "message": "Tribute done! Game begins!"})
            await broadcast_state_local()
            # Let the client's full sequential tribute walkthrough play out
            # before bots start moving — sized to how many pairs there were.
            asyncio.create_task(_delayed_bot_turns(round_generation[0], round_begin_delay_seconds(num_pairs)))

    async def start_single_round(suppress_bots=False):
        nonlocal game, tracker, tribute_state
        round_generation[0] += 1  # invalidate any still-running bot task from the previous round
        round_ending[0] = False
        tribute_state = None
        match.start_new_round()
        game = match.game
        tracker = FinishTracker()
        gamestarted[0] = True
        await broadcast_local({
            "type": "round_start",
            "round_number": match.round_number,
            "wild_rank": match.current_high_card,
            "first_round": match.round_number == 1,
        })
        await broadcast_state_local()
        if not suppress_bots and game.current_turn != human_seat:
            asyncio.create_task(play_bot_turns(round_generation[0]))

    # Send seated message and start game
    await send({"type": "seated", "seat": human_seat})
    match = MatchSession(players)
    await start_single_round()

    # Human message loop
    try:
        while True:
            raw  = await websocket.receive_text()
            msg  = json.loads(raw)
            action = msg.get("action")

            # Handle tribute actions
            if action == "tribute_return":
                if tribute_state is None:
                    await send({"type": "error", "message": "No tribute pending."})
                    continue
                rec_entry = next((p for p in tribute_state["pairs"] if p["receiver_seat"] == human_seat and not p["resolved"]), None)
                if rec_entry:
                    giver    = players[rec_entry["giver_seat"]]
                    receiver = players[human_seat]
                    card_id  = msg.get("card_id")
                    ret_card = next((c for c in receiver.hand if c.id == card_id), None)
                    if not ret_card:
                        await send({"type": "error", "message": "Card not found."})
                        continue
                    if not match.is_valid_tribute_return(ret_card, match.current_high_card):
                        await send({"type": "error", "message": "Must return a card ranked 10 or lower, not the wild card."})
                        continue
                    receiver.hand = [c for c in receiver.hand if c.id != ret_card.id]
                    giver.hand.append(ret_card)
                    rec_entry["resolved"] = True
                    rec_entry["return_card"] = ret_card.to_dict()
                    await send({"type": "tribute_result", "success": True, "message": "You returned a card."})
                    await broadcast_tribute_state_local()
                    await check_tribute_complete_local()
                continue

            if action == "ui_ready":
                # Client's post-round overlay has finished; bots may move.
                ui_ready.set()
                continue

            if game is None:
                await send({"type": "error", "message": "Game not started."})
                continue
            if tribute_state is not None:
                await send({"type": "error", "message": "Resolve tribute before playing."})
                continue
            if game.current_turn != human_seat:
                print(f"❌ Not human's turn: current={game.current_turn}, human={human_seat}, action={action}")
                await send({"type": "error", "message": "Not your turn!"})
                continue

            current_player = players[human_seat]

            if action == "pass":
                success, message = process_player_action(game, current_player, None, tracker)
                if not success:
                    await send({"type": "error", "message": message})
                    continue
                await send({"type": "action_result", "success": success, "message": message})
                await broadcast_local({"type": "passed", "seat": human_seat})
                await broadcast_state_local()
                if tracker and len(tracker.rankings) >= 5:
                    asyncio.create_task(handle_round_end_local())
                elif game.current_turn != human_seat:
                    asyncio.create_task(play_bot_turns(round_generation[0]))

            elif action == "play":
                card_ids = set(msg.get("card_ids", []))
                chosen   = [c for c in current_player.hand if c.id in card_ids]
                if len(chosen) != len(card_ids):
                    await send({"type": "error", "message": "Cards not found in hand."})
                    continue
                success, message = process_player_action(game, current_player, chosen, tracker)
                await send({"type": "action_result", "success": success, "message": message})
                if success:
                    await broadcast_state_local()
                    if tracker and len(tracker.rankings) >= 5:
                        asyncio.create_task(handle_round_end_local())
                    elif game.current_turn != human_seat:
                        asyncio.create_task(play_bot_turns(round_generation[0]))
                else:
                    await send({"type": "error", "message": message})

    except WebSocketDisconnect:
        print("Single player disconnected.")
        gamestarted[0] = False


@app.websocket("/ws/auto")
async def websocket_auto(websocket: WebSocket):
    """Automatically assigns the next available seat."""
    taken = set(connections.keys())
    seat = next((s for s in range(6) if s not in taken), None)
    if seat is None:
        await websocket.accept()
        await websocket.send_text(json.dumps({"type": "error", "message": "Game is full."}))
        await websocket.close()
        return
    await websocket_endpoint(websocket, seat)


@app.websocket("/ws/{seat}")
async def websocket_endpoint(websocket: WebSocket, seat: int):
    global players, match, game, tracker, tribute_state, round_lock_until

    if seat < 0 or seat > 5:
        await websocket.close(code=4000)
        return

    await websocket.accept()
    connections[seat] = websocket
    print(f"✅ Player connected at seat {seat}. ({len(connections)}/6 seated)")

    await send_to(seat, {"type": "seated", "seat": seat})
    await broadcast({"type": "lobby", "seated": len(connections)})

    if len(connections) == 6:
        print("🎮 All 6 players connected — starting match!")
        # Always reset for a fresh game
        match = None
        game = None
        tracker = None
        tribute_state = None
        bot_seats.clear()          # stop any bot drivers left over from a previous match
        player_names = [f"Player_{i}" for i in range(6)]
        players = [Player(player_names[i], i, i % 2) for i in range(6)]
        await start_match()

    try:
        while True:
            raw = await websocket.receive_text()
            msg = json.loads(raw)
            action = msg.get("action")

            if action in ("tribute_return",):
                await handle_tribute_action(seat, msg)
                continue

            if action == "ui_ready":
                # Purely a UI notification ("my post-round overlay finished"),
                # not a game action — it must skip the turn/tribute guards
                # below, which would otherwise reject it with "Not your turn!"
                round_lock_until = 0.0
                continue

            if game is None:
                await send_to(seat, {"type": "error", "message": "Game hasn't started yet."})
                continue

            if tribute_state is not None:
                await send_to(seat, {"type": "error", "message": "Resolve tribute before playing."})
                continue

            if game.current_turn != seat:
                await send_to(seat, {
                    "type": "error",
                    "message": f"Not your turn! It's Player_{game.current_turn}'s turn."
                })
                continue

            current_player = players[seat]

            if action == "pass":
                success, message = process_player_action(
                    game, current_player, chosen_cards=None, tracker=tracker
                )
                if not success:
                    await send_to(seat, {"type": "error", "message": message})
                    continue
                await broadcast({"type": "action_result", "success": success, "message": message})
                await broadcast({"type": "passed", "seat": seat})
                await broadcast_game_state()

            elif action == "play":
                card_ids = set(msg.get("card_ids", []))

                if not card_ids:
                    await send_to(seat, {"type": "error", "message": "No cards selected."})
                    continue

                chosen = [c for c in current_player.hand if c.id in card_ids]

                if len(chosen) != len(card_ids):
                    await send_to(seat, {
                        "type": "error",
                        "message": "Some selected cards weren't found in your hand."
                    })
                    continue

                # DEBUG
                from guan_dan import get_hand_type_and_power as ghtp
                hand_type, hand_power = ghtp(chosen, game.wild_rank)
                print(f"🃏 Seat {seat} plays: {[str(c)+('(wild)' if c.is_wild else '') for c in chosen]}")
                print(f"   wild_rank={game.wild_rank}, hand_type={hand_type}, power={hand_power}")
                print(f"   table_hand={[str(c) for c in game.table_hand]}")

                success, message = process_player_action(
                    game, current_player, chosen_cards=chosen, tracker=tracker
                )

                await broadcast({"type": "action_result", "success": success, "message": message})

                if success:
                    await broadcast_game_state()
                    if len(tracker.rankings) == 5:
                        await handle_round_end()
                else:
                    await send_to(seat, {"type": "error", "message": message})

            else:
                await send_to(seat, {"type": "error", "message": f"Unknown action: {action}"})

    except WebSocketDisconnect:
        print(f"❌ Player at seat {seat} disconnected.")
        del connections[seat]
        await broadcast({
            "type": "player_disconnected",
            "seat": seat,
            "message": f"Player_{seat} disconnected. A bot has taken their seat."
        })
        # Hand the seat to a bot for the rest of the match. run_bot persists
        # across rounds (gated on bot_seats), so we only spawn one driver per
        # seat even if a later round is still in progress.
        if game is not None and seat not in bot_seats:
            import asyncio
            bot_seats.add(seat)
            asyncio.create_task(run_bot(seat))