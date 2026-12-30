"""Regression tests for the variant rules and room state transitions."""

import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import chess

import game
from earth_engine import MATE, opening_lines, search
from earthshift import Position, children, legal_children
from server import (ROOM_IDLE_MS, Handler, RequestError, Store, check_room_access, illegal_move, import_game_line,
                    keep_time, now_ms, play, position, token_hash, translated_view,
                    undo_to)


def moves(fen, *, rules=3):
    return {move.key: (move, board) for move, board in children(Position.from_fen(fen, rules=rules))}


class EarthshiftRulesTests(unittest.TestCase):
    def test_level_one_can_offer_a_free_queen_while_level_three_keeps_it_safe(self):
        pos = Position.from_fen('4k3/8/8/8/4Q3/4p3/4r3/7K w - - 0 1')
        options = {move.key: child for move, child in children(pos)}

        def queen_is_hanging(level):
            child = options[game.beginner_move(pos, level, 'fixture')]
            return any(reply.capture is not None and child.pieces[reply.capture] == 'Q'
                       for reply, _ in legal_children(child, tactical=True))

        self.assertTrue(queen_is_hanging(1))
        self.assertFalse(queen_is_hanging(3))

    def test_search_lines_never_use_pseudo_legal_moves_from_a_pin(self):
        pos = Position.from_fen('k7/8/8/8/8/4r3/4R3/4K3 w - - 0 1')
        self.assertIn('e2f2', {move.key for move in pos.pseudo_moves()})
        self.assertNotIn('e2f2', {move.key for move, _ in children(pos)})
        depth, lines = search(pos, seconds=2, max_depth=4, lines=3)
        self.assertEqual(depth, 4)
        for _, line in lines:
            current = pos
            for move in line:
                current = dict(children(current))[move]

    def test_book_replays_a_legal_line_for_the_current_rules(self):
        model = {'opening_book': {'': [5, [[30, ['e2e4', 'e7e5']]]]}}
        with patch('earth_engine.load_model', return_value=model):
            depth, lines = opening_lines(Position.from_fen(), (), 1)
            self.assertEqual(depth, 5)
            self.assertEqual([move.key for move in lines[0][1]], ['e2e4', 'e7e5'])
            self.assertIsNone(opening_lines(Position.from_fen(rules=2), (), 1))

    def test_analysis_checks_recaptures_at_the_depth_limit(self):
        pos = Position.from_fen('4k3/8/8/8/4Q3/4p3/4r3/7K w - - 0 1')
        depth, lines = search(pos, seconds=2, max_depth=1, lines=3)
        self.assertEqual(depth, 1)
        self.assertIn('e4e3', {move.key for move, _ in children(pos)})
        self.assertNotIn('e4e3', {pv[0].key for _, pv in lines})

    def test_analysis_finds_a_mate_in_two_through_a_portal(self):
        pos = Position.from_fen('8/k7/1p6/8/1K6/4R3/5Q2/8 w - - 0 1')
        depth, lines = search(pos, seconds=2, max_depth=3, lines=3)
        score, line = lines[0]
        self.assertEqual(depth, 3)
        self.assertEqual(score, MATE - 3)
        self.assertEqual(line[0].key, 'e3e7~d7')
        for move in line:
            pos = dict(children(pos))[move]
        self.assertTrue(pos.in_check())
        self.assertFalse(children(pos))

    def test_examples_from_black_half(self):
        options = moves('4k3/8/8/p2r4/8/8/8/4K3 b - - 0 1')
        self.assertEqual(options['a5a4~h4'][1].pieces[chess.H4], 'p')
        self.assertEqual(options['d5d4~e4'][1].pieces[chess.E4], 'r')
        direct = moves('4k3/8/8/4r3/8/8/8/4K3 b - - 0 1')
        self.assertIn('e5a4', direct)

    def test_bishop_crosses_gap_and_real_pieces_block(self):
        self.assertIn('b5b1', moves('4k3/8/8/1b6/8/8/8/4K3 b - - 0 1'))
        self.assertNotIn('b5b1', moves('4k3/8/8/1b6/8/8/P7/4K3 b - - 0 1'))

    def test_bishop_can_land_two_files_into_the_gap_on_either_half(self):
        options = moves('4k3/8/8/8/8/8/8/B3K3 w - - 0 1')
        self.assertIn('a1c3', options)
        self.assertEqual(options['a1c3~f3'][1].pieces[chess.F3], 'B')
        self.assertIn('a1b4~g4', options)  # Passing a portal preserves the physical ray.
        self.assertNotIn('a1c3~f3', moves('4k3/8/8/8/8/5P2/8/B3K3 w - - 0 1'))
        black = moves('4k2b/8/8/8/8/8/8/4K3 b - - 0 1')
        self.assertEqual(black['h8f6~c6'][1].pieces[chess.C6], 'b')

    def test_portal_can_return_a_piece_to_its_starting_square(self):
        fen = '4k3/8/8/8/8/8/8/4R2K w - - 0 1'
        original = Position.from_fen(fen)
        move, result = moves(fen)['e1d1~e1']
        self.assertEqual(move.source, move.target)
        self.assertIsNone(move.capture)
        self.assertEqual(result.pieces, original.pieces)
        self.assertEqual(result.halfmoves, 1)
        self.assertEqual(result.turn, chess.BLACK)
        self.assertNotIn('e1d1~e1', moves('4k3/8/8/8/8/8/8/2P1R2K w - - 0 1'))
        self.assertNotIn('e1d1~e1', moves(fen, rules=1))

    def test_pawn_on_mirrored_path_blocks_rook_capture_beyond_it(self):
        fen = 'r3k3/8/8/8/8/8/7P/4K2N b - - 0 1'
        options = moves(fen)
        self.assertNotIn('a8a1~h1', options)
        self.assertEqual(options['a8a2~h2'][0].capture, chess.H2)
        self.assertIn('a8a1~h1', moves(fen, rules=2))
        clear = moves('r3k3/8/8/8/8/8/8/4K2N b - - 0 1')
        self.assertEqual(clear['a8a1~h1'][0].capture, chess.H1)

    def test_pawn_capture_uses_mirrored_exit(self):
        white = moves('4k3/8/8/3p4/3P4/8/8/4K3 w - - 0 1')
        move, child = white['d4e5~d5']
        self.assertEqual(move.capture, chess.D5)
        self.assertEqual(child.pieces[chess.D5], 'P')
        self.assertNotIn('d4e5~d5', moves('4k3/8/8/8/3P4/8/8/4K3 w - - 0 1'))

    def test_legacy_room_replays_its_original_portal_moves(self):
        board, _ = game.replay('earthshift', ('d2d4', 'a7a5', 'd4e5~a5'), 1)
        self.assertEqual(board.pieces[chess.A5], 'P')
        current, _ = game.replay('earthshift', ('d2d4', 'd7d5', 'd4e5~d5'), 2)
        self.assertEqual(current.pieces[chess.D5], 'P')

    def test_portal_attack_counts_as_check(self):
        pos = Position.from_fen('8/8/8/3k4/3P4/8/8/4K3 b - - 0 1')
        self.assertTrue(pos.in_check())

    def test_promotion_castling_and_en_passant(self):
        promotion = moves('4k3/P7/8/8/8/8/8/4K3 w - - 0 1')
        self.assertEqual({key[-1] for key in promotion if key.startswith('a7a8')}, set('qrbn'))
        castled = moves('4k3/8/8/8/8/8/8/R3K2R w KQ - 0 1')
        self.assertEqual(castled['e1g1'][1].pieces[chess.F1], 'R')
        self.assertEqual(castled['e1c1'][1].pieces[chess.D1], 'R')
        ep = moves('4k3/8/8/8/8/8/Pp6/4K3 b - a1 0 1')
        self.assertNotIn('b2a1q', ep)
        ep = moves('4k3/8/8/8/pP6/8/8/4K3 b - b3 0 1')
        self.assertEqual(ep['a4b3'][1].pieces[chess.B4], '')

    def test_capture_history_counts_en_passant_on_an_empty_destination(self):
        prefix = ('h2h3', 'e7e5', 'h3h4', 'e5a4', 'b2b4')
        _, _, before = game.replay_details('earthshift', prefix)
        board, _, after = game.replay_details('earthshift', (*prefix, 'a4b3'))
        self.assertEqual(after, {'P': 1})
        self.assertEqual(before, {})
        self.assertEqual(board.pieces[chess.B3], 'p')
        self.assertFalse(board.pieces[chess.B4])

    def test_capture_history_does_not_count_the_promoted_pawn_as_captured(self):
        history = ('a2a4', 'h7h5', 'a4a5', 'h5h4', 'a5a6', 'h4h3', 'a6b7', 'h3g2', 'b7a8q')
        board, _, captures = game.replay_details('standard', history)
        self.assertEqual(captures, {'p': 1, 'P': 1, 'r': 1})
        self.assertEqual(board.piece_at(chess.A8).symbol(), 'Q')

    def test_outer_edges_do_not_wrap_around(self):
        black = moves('n3k3/8/8/8/8/8/8/4K3 b - - 0 1')
        self.assertEqual({key for key in black if key.startswith('a8')}, {'a8b6', 'a8c7'})
        white = moves('4k3/8/8/8/8/8/8/4K2N w - - 0 1')
        self.assertEqual({key for key in white if key.startswith('h1')}, {'h1f2', 'h1g3'})


class RoomTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = self.directory.name + '/rooms.sqlite3'
        self.store = Store(self.path)
        self.addCleanup(self.directory.cleanup)
        self.addCleanup(self.store.db.close)
        self.start = now_ms()

    def create(self, mode, variant='standard', clock='3+2', side='white'):
        return self.store.create(dict(mode=mode, variant=variant, clock=clock, side=side), self.start)

    def test_imported_portal_game_can_be_reviewed_without_the_original_room(self):
        imported = import_game_line('earthshift:1 d2d4 a7a5 d4e5~a5\n')
        room, token = self.store.create({'mode': 'analysis', 'variant': 'earthshift', 'clock': '5+0'},
                                        self.start, imported)
        current = translated_view(room, token, self.start)
        earlier = translated_view(room, token, self.start, ply=2)
        self.assertEqual(current['rulesVersion'], 1)
        self.assertEqual(current['pieces']['a5'], 'P')
        self.assertEqual(earlier['pieces']['a5'], 'p')
        self.assertEqual(current['moves'][-1]['portal'], 'e5')
        self.assertEqual(current['clockType'], 'none')
        self.assertTrue(current['private'])
        self.assertTrue(current['canAnalyze'])

    def test_invalid_game_lines_identify_illegal_moves_and_reject_other_modes(self):
        for line in ('earthshift:4 d2d4', 'earthshift:3 d2d4\na7a5', 'earthshift:3 d2d5'):
            with self.subTest(line=line), self.assertRaises(RequestError):
                import_game_line(line)
        with self.assertRaises(RequestError):
            self.store.create({'mode': 'online', 'variant': 'earthshift', 'clock': 'none'}, self.start,
                              import_game_line('earthshift:3 d2d4'))

    def test_idle_room_expiry_ignores_lobby_reads_and_removes_the_row(self):
        room, _ = self.create('local', variant='earthshift', clock='none')
        self.assertIn(room['id'], [entry['id'] for entry in self.store.directory(self.start + ROOM_IDLE_MS)])
        expired = self.start + ROOM_IDLE_MS + 1
        self.assertEqual(self.store.directory(expired), [])
        with self.assertRaises(RequestError) as error:
            self.store.load(room['id'], expired)
        self.assertEqual(error.exception.status, 404)
        self.store.prune_idle(expired)
        self.assertIsNone(self.store.db.execute('SELECT 1 FROM rooms WHERE id=?', (room['id'],)).fetchone())

    def test_room_presence_extends_expiry_without_changing_game_revision(self):
        room, _ = self.create('local', variant='earthshift', clock='none')
        heartbeat = self.start + ROOM_IDLE_MS - 1000
        self.store.touch(room['id'], heartbeat)
        self.store.prune_idle(self.start + ROOM_IDLE_MS + 1)
        record = self.store.load(room['id'], heartbeat + ROOM_IDLE_MS)
        self.assertEqual(record['revision'], room['revision'])
        with self.assertRaises(RequestError):
            self.store.load(room['id'], heartbeat + ROOM_IDLE_MS + 1)

    def test_existing_rooms_get_a_grace_period_without_rewriting_history(self):
        idle, _ = self.create('local', variant='earthshift', clock='none')
        open_room, _ = self.create('local', variant='earthshift', clock='none')
        with self.store.db:
            self.store.db.execute('UPDATE rooms SET last_seen=0')
            self.store.db.execute('DELETE FROM room_expiry')
        upgrade = self.start + 2 * ROOM_IDLE_MS
        with patch('server.now_ms', return_value=upgrade):
            store = Store(self.path)
        try:
            self.assertEqual(store.load(idle['id'], upgrade)['moves'], idle['moves'])
            self.assertEqual(store.db.execute('SELECT count(*) FROM rooms WHERE last_seen=0').fetchone()[0], 2)
            store.touch(open_room['id'], upgrade + 100)
            store.prune_idle(upgrade + ROOM_IDLE_MS + 1)
            self.assertIsNone(store.db.execute('SELECT id FROM rooms WHERE id=?', (idle['id'],)).fetchone())
            self.assertEqual(store.load(open_room['id'], upgrade + ROOM_IDLE_MS + 1)['id'], open_room['id'])
        finally:
            store.db.close()

    def test_online_waits_for_join_and_spectators_cannot_move(self):
        room, token = self.create('online')
        white = translated_view(room, token, self.start)
        guest = translated_view(room, '', self.start)
        self.assertFalse(white['running'])
        self.assertFalse(white['canMove'])
        self.assertFalse(white['canAnalyze'])
        self.assertTrue(guest['canJoin'])
        self.assertFalse(guest['legal'])

    def test_imported_captures_follow_the_position_under_review_and_rewind(self):
        line = 'earthshift:3 d2d4 d7d5 d4e5~d5 c7c6 h2h3 c6d5'
        imported = import_game_line(line)
        room, token = self.store.create({'mode': 'analysis', 'variant': 'earthshift', 'clock': 'none'},
                                        self.start, imported)
        self.assertEqual(translated_view(room, token, self.start, ply=2)['captures'], {})
        self.assertEqual(translated_view(room, token, self.start, ply=3)['captures'], {'p': 1})
        self.assertEqual(translated_view(room, token, self.start)['captures'], {'p': 1, 'P': 1})
        undo_to(room, 5, self.start + 100)
        self.assertEqual(translated_view(room, token, self.start + 100)['captures'], {'p': 1})

    def test_old_queued_moves_do_not_play_after_upgrade(self):
        room, token = self.create('online', variant='earthshift', clock='none')
        room['seats'] = {'white': token_hash(token), 'black': token_hash('guest')}
        room['premove'] = {'side': 'black', 'move': {'key': 'e7e5'}}
        self.store.save(room, self.start)

        loaded = self.store.load(room['id'], self.start + 1)
        self.assertNotIn('premove', loaded)
        self.play_key(loaded, 'e2e4', self.start + 2)
        self.assertEqual([move['key'] for move in loaded['moves']], ['e2e4'])
        self.assertNotIn('premoveOptions', translated_view(loaded, token, self.start + 2))
        with self.assertRaises(RequestError):
            undo_to(loaded, 0, self.start + 3)

    def test_local_rewind_restores_clocks_attempts_and_allows_a_new_branch(self):
        room, token = self.create('local', variant='earthshift')
        self.play_key(room, 'e2e4', self.start + 1000)
        illegal_move(room, 'black', self.start + 1200)
        self.play_key(room, 'e7e5', self.start + 2500)
        self.play_key(room, 'g1f3', self.start + 3500)
        self.assertTrue(translated_view(room, token, self.start + 3700, ply=1)['canUndo'])
        self.assertFalse(translated_view(room, '', self.start + 3700, ply=1)['canUndo'])
        undo_to(room, 1, self.start + 4000)
        self.assertEqual(room['clock'], {'white': 181000, 'black': 180000})
        self.assertEqual(room['illegalMoves'], {'white': 0, 'black': 0})
        self.assertEqual(room['started'], self.start + 4000)
        self.assertEqual(list(room['takebackState']), ['1'])
        self.play_key(room, 'c7c5', self.start + 5000)
        self.assertEqual([move['key'] for move in room['moves']], ['e2e4', 'c7c5'])

    def test_computer_rewind_reopens_a_legacy_game_and_drops_the_old_result(self):
        room, token = self.create('computer', variant='earthshift')
        self.play_key(room, 'e2e4', self.start + 1000)
        self.play_key(room, 'e7e5', self.start + 2000)
        del room['takebackState']
        room['result'] = {'winner': 'white', 'reason': 'Time expired'}
        room['started'] = None
        self.assertTrue(translated_view(room, token, self.start + 3000)['canUndo'])
        undo_to(room, 1, self.start + 3500)
        self.assertIsNone(room['result'])
        self.assertEqual(len(room['moves']), 1)
        self.assertEqual(room['clock'], {'white': 181000, 'black': 179000})
        self.assertEqual(room['started'], self.start + 3500)

    def test_undo_while_the_computer_thinks_discards_its_old_reply(self):
        with patch('server.secrets.choice', side_effect=lambda values: values[0]):
            room, token = self.store.create(dict(mode='computer', variant='earthshift', clock='none',
                                                 computerLevel=10), self.start)
        self.play_key(room, 'e2e4', self.start + 100)
        self.store.save(room, self.start + 100)
        handler = object.__new__(Handler)
        handler.server = SimpleNamespace(store=self.store)
        handler.send_json = lambda status, payload: (status, payload)

        def think(*_):
            status, payload = handler.mutation(room['id'], 'undo', {'revision': room['revision'], 'ply': 0}, token)
            self.assertEqual(status, 200)
            self.assertEqual(payload['room']['moves'], [])
            return {'engine': 'Earthshift native', 'lines': [{'score': {'cp': 0}, 'moves': [{'key': 'e7e5'}]}]}

        with patch('server.now_ms', return_value=self.start + 1000), patch('server.cached_analysis', side_effect=think):
            with self.assertRaises(RequestError) as error:
                handler.engine(room['id'], 'computer', {'revision': room['revision']}, token)
        self.assertEqual(error.exception.status, 409)
        self.assertEqual(self.store.load(room['id'], self.start + 1000)['moves'], [])

    def play_key(self, room, key, timestamp):
        board, _ = position(room)
        move = next(move for move, child in children(board) if move.key == key)
        play(room, board, move, timestamp)

    def test_two_people_on_one_device_and_clock_persistence(self):
        room, token = self.create('local')
        board, _ = position(room)
        play(room, board, chess.Move.from_uci('e2e4'), self.start + 1000)
        self.store.save(room, self.start + 1000)
        with_store = Store(self.path)
        self.addCleanup(with_store.db.close)
        saved = with_store.load(room['id'], self.start + 2000)
        view = translated_view(saved, token, self.start + 2000)
        self.assertTrue(view['canMove'])
        self.assertEqual(view['turn'], 'black')
        self.assertEqual(view['clock'], {'white': 181_000, 'black': 179_000})
        self.assertTrue(keep_time(saved, self.start + 181_001))
        self.assertEqual(saved['result'], {'winner': 'white', 'reason': 'Time expired'})

    def test_computer_can_play_white_while_reviewing_history(self):
        with patch('server.secrets.choice', side_effect=lambda values: values[-1]):
            room, token = self.create('computer')
        self.assertTrue(translated_view(room, token, self.start)['computerTurn'])
        board, _ = position(room)
        play(room, board, chess.Move.from_uci('e2e4'), self.start + 200)
        board, _ = position(room)
        play(room, board, chess.Move.from_uci('e7e5'), self.start + 400)
        past = translated_view(room, token, self.start + 500, ply=1)
        self.assertTrue(past['computerTurn'])
        self.assertFalse(past['canMove'])

    def test_blaze_selection_and_budget(self):
        board, _ = game.replay('earthshift', (), 3)
        with patch.object(game.native_engine, 'ENGINE', object()) as legacy, \
                patch.object(game.native_engine, 'BLAZE', object()) as blaze, \
                patch.object(game.native_engine, 'search', return_value=(1, [])) as searcher:
            for level in (None, 10, 11, 12, 13, 14, 15):
                game.analysis(board, computer_level=level)
                args = searcher.call_args.kwargs
                if level and level > 10:
                    self.assertIs(args['engine'], blaze)
                    self.assertAlmostEqual(args['seconds'] * 2, game.COMPUTER_LEVELS[level - 6][0])
                    self.assertEqual((args['max_depth'], args['lines']), (level + 5, 1))
                else:
                    self.assertIs(args['engine'], legacy)

    def test_blaze_requires_earthshift_and_native_library(self):
        settings = dict(mode='computer', variant='standard', clock='none', computerLevel=11)
        with self.assertRaises(RequestError):
            self.store.create(settings, self.start)
        with patch.object(game.native_engine, 'BLAZE', None), self.assertRaises(RequestError):
            self.store.create(dict(settings, variant='earthshift'), self.start)

    @patch.object(game.native_engine, 'ENGINE', object())
    @patch.object(game.native_engine, 'BLAZE', object())
    def test_computer_levels_are_validated_persisted_and_defaulted(self):
        settings = dict(mode='computer', variant='earthshift', clock='none')
        for level in (1, 10, 11, 12, 13, 14, 15):
            room, token = self.store.create(dict(settings, computerLevel=level), self.start)
            saved = self.store.load(room['id'], self.start)
            self.assertEqual(translated_view(saved, token, self.start)['computerLevel'], level)
        for invalid in (0, 16, False, '10', 2.5, None):
            with self.assertRaises(RequestError):
                self.store.create(dict(settings, computerLevel=invalid), self.start)
        del saved['computerLevel']
        self.assertEqual(translated_view(saved, token, self.start)['computerLevel'], game.DEFAULT_COMPUTER_LEVEL)

    def test_room_settings_apply_to_both_players_and_survive_reopening(self):
        room, token = self.store.create(
            dict(mode='local', variant='earthshift', clock='3+2', showLegalMoves=False, illegalMoveLimit=2),
            self.start)
        self.assertIn('1 of 2', illegal_move(room, 'white', self.start + 100))
        self.assertIn('1 of 2', illegal_move(room, 'black', self.start + 200))
        self.assertIsNone(room['result'])
        self.store.save(room, self.start + 200)
        saved = self.store.load(room['id'], self.start + 300)
        view = translated_view(saved, token, self.start + 300)
        self.assertFalse(view['showLegalMoves'])
        self.assertEqual(view['illegalMoves'], {'white': 1, 'black': 1})
        self.assertEqual(view['illegalMoveLimit'], 2)
        self.assertIn('2 of 2', illegal_move(saved, 'white', self.start + 400))
        self.assertIsNone(saved['result'])
        self.assertIn('limit has been exceeded', illegal_move(saved, 'white', self.start + 500))
        self.assertEqual(saved['result'], {'winner': 'black', 'reason': 'Illegal move limit'})
        self.assertEqual(saved['clock']['white'], 179_500)
        self.assertIsNone(saved['started'])

    def test_unlimited_illegal_moves_use_negative_one_and_preserve_saved_rooms(self):
        room, token = self.create('local', variant='earthshift')
        self.assertEqual(room['allowedIllegalMoves'], -1)
        del room['allowedIllegalMoves']
        for previous in (-1, 0):
            room['illegalMoveLimit'] = previous
            self.assertEqual(illegal_move(room, 'white', self.start), 'Illegal move.')
            self.assertEqual(translated_view(room, token, self.start)['illegalMoveLimit'], -1)
            self.assertIsNone(room['result'])

    def test_custom_clock_applies_increment_and_zero_allowance_loses_first_attempt(self):
        room, token = self.store.create(
            dict(mode='local', variant='earthshift', clock='custom',
                 initialSeconds=75, incrementSeconds=4, illegalMoveLimit=0), self.start)
        board, _ = position(room)
        move = next(move for move in game.move_list(board) if move.key == 'e2e4')
        play(room, board, move, self.start + 1200)
        view = translated_view(room, token, self.start + 1400)
        self.assertEqual(view['clockSettings'], {'initialSeconds': 75, 'incrementSeconds': 4})
        self.assertEqual(view['clock'], {'white': 77_800, 'black': 74_800})
        self.assertEqual(view['illegalMoveLimit'], 0)
        self.assertIn('limit has been exceeded', illegal_move(room, 'black', self.start + 1400))
        self.assertEqual(room['result'], {'winner': 'white', 'reason': 'Illegal move limit'})
        self.assertEqual(room['clock'], {'white': 77_800, 'black': 74_800})
        self.assertIsNone(room['started'])

    def test_saved_positive_limit_keeps_its_previous_forfeit_point(self):
        room, token = self.create('local', variant='earthshift')
        del room['allowedIllegalMoves']
        room['illegalMoveLimit'] = 1
        self.assertEqual(translated_view(room, token, self.start)['illegalMoveLimit'], 0)
        illegal_move(room, 'white', self.start)
        self.assertEqual(room['result']['winner'], 'black')

    def test_named_rooms_show_the_same_name_in_the_directory_and_game(self):
        settings = dict(mode='online', variant='earthshift', clock='none')
        for name in ('a', 'd4', '0' * 2300):
            room, token = self.store.create(dict(settings, name=name), self.start)
            saved = self.store.load(room['id'], self.start)
            self.assertEqual(translated_view(saved, token, self.start)['name'], name)
            self.assertIn(name, [row['name'] for row in self.store.directory(self.start)])
        for name in ('', 'Upper', 'a b', 'é', 'bad\nline', None, 123):
            with self.assertRaises(RequestError):
                self.store.create(dict(settings, name=name), self.start)

    def test_automatic_names_avoid_collisions_and_invalid_legacy_names_are_migrated(self):
        room, token = self.store.create(dict(mode='online', variant='earthshift', clock='none', name='aaaa'), self.start)
        with patch('server.secrets.choice', side_effect=['white', *'aaaa', *'9b2c']):
            created, _ = self.create('online', 'earthshift')
        self.assertEqual(created['name'], '9b2c')
        room['name'] = 'Legacy room!'
        self.store.save(room, self.start)
        reopened = Store(self.path)
        self.addCleanup(reopened.db.close)
        saved = reopened.load(room['id'], self.start)
        self.assertRegex(saved['name'], r'^[a-z0-9]{4}$')
        self.assertEqual(saved['legacyName'], 'Legacy room!')
        self.assertEqual(translated_view(saved, token, self.start)['id'], room['id'])

    def test_online_creator_can_be_black_and_private_invite_waits_for_white(self):
        with patch('server.secrets.choice', side_effect=lambda values: values[-1]):
            room, token = self.store.create(dict(mode='online', variant='earthshift', clock='none', private=True), self.start)
        check_room_access(room, '')
        view = translated_view(room, token, self.start)
        self.assertEqual((view['viewer'], view['waitingFor']), ('black', 'white'))
        self.assertFalse(view['canMove'])
        room['seats']['white'] = 'occupied'
        with self.assertRaises(RequestError):
            check_room_access(room, '')
        check_room_access(room, token)

    def test_directory_lists_joinable_and_active_public_rooms_only(self):
        with patch('server.secrets.choice', side_effect=lambda values: values[0]):
            open_room, _ = self.create('online', 'earthshift')
        self.store.create(
            dict(mode='online', variant='earthshift', clock='none', listed=False), self.start)
        self.store.create(dict(mode='local', variant='earthshift', clock='none', private=True), self.start)
        found = self.store.directory(self.start)
        self.assertEqual([room['id'] for room in found], [open_room['id']])
        self.assertTrue(found[0]['joinable'])
        self.assertNotIn('seats', found[0])

        open_room['seats']['black'] = 'occupied'
        open_room['started'] = self.start + 100
        self.store.save(open_room, self.start + 100)
        self.assertFalse(self.store.directory(self.start + 200)[0]['joinable'])
        self.assertEqual(self.store.directory(self.start + 180_100), [])
        open_room['result'] = {'winner': 'white', 'reason': 'Resignation'}
        self.store.save(open_room, self.start + 500)
        self.assertEqual(self.store.directory(self.start + 500), [])

    def test_crazyhouse_capture_and_drop(self):
        board, _ = game.replay('crazyhouse', ('e2e4', 'd7d5', 'e4d5', 'g8f6'))
        self.assertEqual(game.board_view(board)[1]['white']['p'], 1)
        self.assertIn('P@e4', [game.describe(move)['key'] for move in game.move_list(board)])
        dropped, _ = game.replay('crazyhouse', ('e2e4', 'd7d5', 'e4d5', 'g8f6', 'P@e4'))
        self.assertEqual(game.board_view(dropped)[1]['white']['p'], 0)

    def test_antichess_forces_capture(self):
        board, _ = game.replay('antichess', ('e2e4', 'd7d5'))
        self.assertEqual([move.uci() for move in game.move_list(board)], ['e4d5'])

    def test_standard_checkmate(self):
        room, _ = self.create('local')
        for move in ('f2f3', 'e7e5', 'g2g4', 'd8h4'):
            board, _ = position(room)
            play(room, board, chess.Move.from_uci(move), self.start)
        self.assertEqual(room['result'], {'winner': 'black', 'reason': 'Checkmate'})
        self.assertIsNone(room['started'])


if __name__ == '__main__':
    unittest.main()
