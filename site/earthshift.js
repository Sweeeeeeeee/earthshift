'use strict';

const $ = id => document.getElementById(id);
const FILES = 'abcdefgh';
const PIECES = 'pnbrqk';
const PIECE_NAMES = {p: 'pawn', n: 'knight', b: 'bishop', r: 'rook', q: 'queen', k: 'king'};
const MATERIAL_VALUE = {p: 1, n: 3, b: 3, r: 5, q: 9, k: 0};
const MODES = {
  online: ['Online', 'Create room'],
  local: ['Same device', 'Start game'],
  computer: ['Computer', 'Play computer'],
  analysis: ['Analysis', 'Open analysis board'],
};
const CLOCKS = {'3+2': '3 min + 2 sec', '5+0': '5 min', '10+5': '10 min + 5 sec', '15+10': '15 min + 10 sec', none: 'Untimed'};
const INITIAL = {};
for (let file = 0; file < 8; file++) {
  INITIAL[FILES[file] + '8'] = 'rnbqkbnr'[file];
  INITIAL[FILES[file] + '7'] = 'p';
  INITIAL[FILES[file] + '2'] = 'P';
  INITIAL[FILES[file] + '1'] = 'RNBQKBNR'[file];
}

const createForm = $('create');
const board = $('board');
const basePath = document.documentElement.dataset.earthshiftBase;
const roomPath = id => basePath + '/room/' + id;
const route = location.pathname.slice(basePath.length).match(/^\/room\/([A-Za-z0-9_-]{16})$/);
let roomId = route?.[1] || null;
let token = roomId ? storageGet('aniwe-chess:' + roomId) : '';
if (roomId && location.hash.startsWith('#seat=')) {
  const seat = location.hash.slice(6);
  history.replaceState(history.state, '', location.pathname + location.search);
  if (!token && /^[A-Za-z0-9_-]{32}$/.test(seat)) {
    token = seat;
    storageSet('aniwe-chess:' + roomId, token);
  }
}
let state = null;
let roomUnavailable = false;
let viewPly = null;
let orientation = 'white';
let initializedRoom = false;
let selected = null;
let drop = null;
let pendingMove = false;
let polling = false;
let loadSequence = 0;
let loadsInFlight = 0;
let engineRequest = null;
let computerRequest = null;
let computerAfter = 0;
let engineAfter = 0;
let engineResult = null;
let engineKey = '';
let receivedAt = performance.now();
let lastPresence = -Infinity;
let geometryKey = '';
let recordKey = '';
let pocketKeys = {white: '', black: ''};
let dragSquare = null;
let directoryPending = false;
let directorySnapshot;
let roomPrivacyChosen = false;

function storageGet(key) {
  try {
    return localStorage.getItem(key) || '';
  } catch {
    return sessionStorage.getItem(key) || '';
  }
}

function storageSet(key, value) {
  try {
    localStorage.setItem(key, value);
  } catch {
    sessionStorage.setItem(key, value);
  }
}

function errorMessage(message = '') {
  $('error').textContent = message;
  $('error').hidden = !message;
}

async function api(path, body) {
  const headers = token ? {Authorization: 'Bearer ' + token} : {};
  const engineCall = path.endsWith('/analysis') || path.endsWith('/computer');
  const request = {headers, signal: AbortSignal.timeout(engineCall ? 45000 : 9000), cache: 'no-store'};
  if (body !== undefined) {
    request.method = 'POST';
    headers['Content-Type'] = 'application/json';
    request.body = JSON.stringify(body);
  }
  const response = await fetch(basePath + path, request);
  if (response.status === 204) return null;
  const payload = await response.json();
  if (!response.ok) {
    const error = new Error(payload.error || 'The request failed.');
    error.status = response.status;
    error.room = payload.room;
    throw error;
  }
  return payload;
}

function endpoint(action = '') {
  return '/api/rooms/' + roomId + (action ? '/' + action : '');
}

function accept(payload) {
  if (payload.token) {
    token = payload.token;
    storageSet('aniwe-chess:' + payload.room.id, token);
  }
  const updated = payload.room;
  if (state && (updated.revision < state.revision ||
      (updated.revision === state.revision && updated.serverTime < state.serverTime))) return;
  const gameJustEnded = !!(state && state.id === updated.id && !state.result && updated.result && viewPly === null);
  const previous = state;
  const nextMove = previous?.id === updated.id && viewPly === null
    && previous.ply === previous.moves.length && updated.ply === previous.ply + 1
    && updated.ply === updated.moves.length ? updated.moves[updated.ply - 1] : null;
  if (!initializedRoom) {
    initializedRoom = true;
    orientation = updated.boardSide;
    $('analysis-switch').checked = updated.mode === 'analysis';
  }
  if (state?.positionRevision !== updated.positionRevision || state?.ply !== updated.ply) {
    selected = null;
    drop = null;
  }
  state = updated;
  roomUnavailable = false;
  receivedAt = performance.now();
  renderRoom(gameJustEnded);
  if (nextMove) animateBoardMove(nextMove, previous.pieces);
}

async function loadRoom(onlyChanges = false) {
  const sequence = ++loadSequence;
  loadsInFlight++;
  try {
    const query = new URLSearchParams();
    const presence = !onlyChanges || performance.now() - lastPresence >= 15_000;
    if (presence) query.set('presence', '1');
    if (viewPly !== null) query.set('ply', viewPly);
    if (onlyChanges && state && performance.now() - receivedAt < 25_000) {
      query.set('since', state.revision);
    }
    const payload = await api(endpoint() + (query.size ? '?' + query : ''));
    if (sequence !== loadSequence) return;
    if (presence) lastPresence = performance.now();
    if (payload) accept(payload);
    if ($('error').dataset.connection) {
      errorMessage();
      delete $('error').dataset.connection;
    }
  } catch (error) {
    if (sequence !== loadSequence) return;
    if (error.status === 404 && viewPly !== null && error.message === 'This move has not been played.') {
      viewPly = null;
      await loadRoom();
      return;
    }
    if (error.status === 404) {
      state = null;
      roomUnavailable = true;
      if ($('game-over-dialog').open) $('game-over-dialog').close();
      for (const id of ['playing', 'board-footer', 'room-panel', 'analysis-panel', 'subtitle']) $(id).hidden = true;
      $('page-title').textContent = 'Room unavailable';
      $('page-title').removeAttribute('title');
      document.title = 'Room unavailable · Earthshift';
    }
    errorMessage(error.message || 'The room is temporarily unavailable.');
    $('error').dataset.connection = 'true';
  } finally {
    loadsInFlight--;
  }
}

async function mutate(action, body, moveAction = false) {
  if (pendingMove) return;
  pendingMove = true;
  errorMessage();
  $('move-alert').hidden = true;
  try {
    const payload = await api(endpoint(action), body);
    if (action === 'join') {
      orientation = payload.room.boardSide;
      viewPly = null;
    }
    if (action === 'undo') viewPly = null;
    ++loadSequence;
    accept(payload);
  } catch (error) {
    if (error.status === 422 && error.room) {
      ++loadSequence;
      accept({room: error.room});
      $('move-alert').textContent = error.message;
      $('move-alert').hidden = false;
    } else {
      if (error.status === 409 || moveAction) await loadRoom();
      errorMessage(error.message);
    }
  } finally {
    pendingMove = false;
    maybeComputer();
  }
}

function updateSetup() {
  const mode = new FormData(createForm).get('mode');
  $('computer-fields').hidden = mode !== 'computer';
  $('game-import').hidden = mode !== 'analysis';
  createForm.elements.gameLine.disabled = mode !== 'analysis';
  $('player-name-field').hidden = mode === 'analysis';
  createForm.elements.playerName.disabled = mode === 'analysis';
  $('player-name-label').textContent = mode === 'local' ? 'White player name (optional)' : 'Your name (optional)';
  $('black-name-field').hidden = mode !== 'local';
  createForm.elements.blackName.disabled = mode !== 'local';
  if (!roomPrivacyChosen) createForm.elements.private.checked = mode === 'analysis';
  $('clock-field').hidden = mode === 'analysis';
  const timed = mode !== 'analysis' && !createForm.elements.untimed.checked;
  $('clock-fields').hidden = !timed;
  createForm.elements.initialMinutes.disabled = !timed;
  createForm.elements.incrementSeconds.disabled = !timed;
  $('create-button').textContent = MODES[mode][1];
}

createForm.elements.private.addEventListener('change', () => { roomPrivacyChosen = true; });
createForm.addEventListener('change', updateSetup);
createForm.addEventListener('submit', async event => {
  event.preventDefault();
  const fields = new FormData(createForm);
  const timed = fields.get('mode') !== 'analysis' && !fields.has('untimed');
  const data = {
    mode: fields.get('mode'),
    clock: timed ? 'custom' : 'none',
    private: fields.has('private'),
    showLegalMoves: fields.has('showLegalMoves'),
    illegalMoveLimit: Number(fields.get('illegalMoveLimit')),
  };
  if (fields.get('name')) data.name = fields.get('name');
  for (const key of ['playerName', 'blackName']) {
    if (fields.get(key)?.trim()) data[key] = fields.get(key).trim();
  }
  if (fields.get('gameLine')?.trim()) data.gameLine = fields.get('gameLine').trim();
  if (data.mode === 'computer') data.computerLevel = Number(fields.get('computerLevel'));
  if (timed) {
    data.initialSeconds = Math.round(Number(fields.get('initialMinutes')) * 60);
    data.incrementSeconds = Number(fields.get('incrementSeconds'));
  }
  const submit = $('create-button');
  submit.disabled = true;
  errorMessage();
  try {
    const payload = await api('/api/rooms', data);
    roomId = payload.room.id;
    history.pushState({}, '', roomPath(roomId));
    $('setup').hidden = true;
    accept(payload);
    startPolling();
  } catch (error) {
    errorMessage(error.message);
  } finally {
    submit.disabled = false;
  }
});

$('join-form').addEventListener('submit', event => {
  event.preventDefault();
  const value = $('room-input').value.trim();
  const match = value.match(/(?:^|\/room\/)([A-Za-z0-9_-]{16})(?:[/?#].*)?$/);
  if (!match) {
    errorMessage('Enter a room link or its 16-character code.');
    return;
  }
  location.assign(roomPath(match[1]));
});

function element(tag, classes, value) {
  const node = document.createElement(tag);
  if (classes) node.className = classes;
  if (value !== undefined) node.textContent = value;
  return node;
}

function pieceIcon(piece) {
  const icon = element('span', 'piece');
  icon.style.setProperty('--piece-x', (PIECES.indexOf(piece.toLowerCase()) * 20) + '%');
  icon.style.setProperty('--piece-y', piece === piece.toUpperCase() ? '0%' : '100%');
  icon.setAttribute('aria-hidden', 'true');
  return icon;
}

function colorOf(piece) {
  return piece === piece.toUpperCase() ? 'white' : 'black';
}

function addEarthshiftBorders(cell, file, rank) {
  function edge(side, flipped, intensity) {
    cell.classList.add('edge-' + (orientation === 'white' ? side : flipped) + '-' + intensity);
  }
  if (rank === 8) edge('top', 'bottom', 'closed');
  if (rank === 1) edge('bottom', 'top', 'closed');
  if (file === 0) edge('left', 'right', rank >= 5 ? 'closed' : 'open');
  if (file === 7) edge('right', 'left', rank >= 5 ? 'open' : 'closed');
  if (rank === 5 && file < 4) edge('bottom', 'top', 'open');
  if (rank === 4 && file >= 4) edge('top', 'bottom', 'open');
}

function buildBoard(earth, rules) {
  const key = earth + ':' + orientation + ':' + rules;
  if (geometryKey === key) return;
  geometryKey = key;
  board.classList.toggle('earth', earth);
  const width = earth ? 12 : 8;
  const cells = [];
  for (let rank = 8; rank >= 1; rank--) {
    const offset = earth && rank <= 4 ? 4 : 0;
    for (let x = 0; x < width; x++) {
      const file = x - offset;
      if (file >= 0 && file < 8) {
        const cell = element('button', 'square ' + ((file + rank) % 2 ? 'dark' : 'light'));
        cell.type = 'button';
        cell.dataset.square = FILES[file] + rank;
        if (earth) addEarthshiftBorders(cell, file, rank);
        const showFile = orientation === 'white' ? rank === 1 || (earth && rank === 5)
          : rank === 8 || (earth && rank === 4);
        const showRank = orientation === 'white' ? file === 0 : file === 7;
        if (showFile) cell.append(element('span', 'file', FILES[file]));
        if (showRank) cell.append(element('span', 'rank', rank));
        cell.tabIndex = -1;
        cells.push(cell);
      } else if (rules >= 2 || rank === 4 || rank === 5) {
        const entry = FILES[x < 4 ? x : x - 4] + rank;
        const cell = element('button', 'portal');
        cell.type = 'button';
        cell.dataset.portal = entry;
        cell.dataset.emptyLabel = 'Empty space, column ' + (x + 1) + ', rank ' + rank;
        cell.tabIndex = -1;
        cells.push(cell);
      } else {
        const gap = element('span', 'gap');
        gap.setAttribute('aria-hidden', 'true');
        cells.push(gap);
      }
    }
  }
  if (orientation === 'black') cells.reverse();
  cells.find(cell => cell.dataset.square).tabIndex = 0;
  board.replaceChildren(...cells);
}

function availableMoves() {
  if (viewPly !== null || !state?.canMove) return [];
  return state.legal.filter(move => drop ? move.drop === drop : selected && move.from === selected);
}

function animateBoardMove(move, previousPieces) {
  if (!move.from || matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  const square = name => board.querySelector('[data-square="' + name + '"]');
  const entry = move.portal && board.querySelector('[data-portal="' + move.portal + '"]');

  function slide(from, to, portal = null) {
    const piece = to?.querySelector('.piece');
    if (!from || !piece) return;
    const origin = from.getBoundingClientRect();
    const destination = to.getBoundingClientRect();
    const transform = point => 'translate(' + (point.left - destination.left) + 'px, '
      + (point.top - destination.top) + 'px)';
    const frames = portal ? [
      {transform: transform(origin), opacity: 1},
      {transform: transform(portal.getBoundingClientRect()), opacity: 0, offset: .7},
      {transform: 'none', opacity: 0, offset: .71},
      {transform: 'none', opacity: 1},
    ] : [{transform: transform(origin)}, {transform: 'none'}];
    piece.classList.add('moving');
    const animation = piece.animate(frames, {duration: portal ? 215 : 155, easing: 'ease-out'});
    const clear = () => piece.classList.remove('moving');
    animation.onfinish = animation.oncancel = clear;
  }

  slide(square(move.from), square(move.to), entry);
  const [fromFile, rank] = move.from;
  const [toFile, toRank] = move.to;
  if (!entry && rank === toRank && previousPieces[move.from]?.toLowerCase() === 'k'
      && Math.abs(FILES.indexOf(fromFile) - FILES.indexOf(toFile)) === 2) {
    const kingSide = toFile > fromFile;
    slide(square((kingSide ? 'h' : 'a') + rank), square((kingSide ? 'f' : 'd') + rank));
  }
}

function renderBoard() {
  const variant = state?.variant || 'earthshift';
  buildBoard(variant === 'earthshift', state?.rulesVersion || 3);
  const showHints = state?.showLegalMoves !== false;
  const playingSide = state?.canMove ? state.turn : null;
  const choosing = playingSide && viewPly === null && !!(selected || drop);
  const pieces = state?.pieces || INITIAL;
  const moves = availableMoves();
  const last = state?.moves[state.ply - 1];
  const best = showHints && $('analysis-switch').checked && engineResult?.lines?.[0]?.moves?.[0];
  for (const cell of board.children) {
    const {square, portal} = cell.dataset;
    if (portal) {
      const move = showHints && moves.find(move => move.portal === portal);
      cell.classList.toggle('legal', !!move);
      cell.classList.toggle('best', best?.portal === portal);
      cell.title = move ? 'Portal to ' + move.to : '';
      cell.setAttribute('aria-label', cell.title || cell.dataset.emptyLabel);
      cell.setAttribute('aria-disabled', String(!choosing));
      continue;
    }
    if (!square) continue;
    const piece = pieces[square];
    if (cell.dataset.piece !== (piece || '')) {
      cell.querySelector('.piece')?.remove();
      if (piece) cell.prepend(pieceIcon(piece));
      cell.dataset.piece = piece || '';
      cell.setAttribute('aria-label', square + (piece ? ', ' + colorOf(piece) + ' ' + PIECE_NAMES[piece.toLowerCase()] : ''));
    }
    const legal = moves.some(move => move.to === square);
    const ownPiece = piece && colorOf(piece) === playingSide && viewPly === null;
    cell.classList.toggle('capture-target', !!piece && colorOf(piece) !== playingSide);
    cell.classList.toggle('selected', selected === square);
    cell.classList.toggle('legal', showHints && legal);
    cell.classList.toggle('last', last?.from === square || last?.to === square);
    cell.classList.toggle('checked', !!state?.check && piece === (state.turn === 'white' ? 'K' : 'k'));
    cell.classList.toggle('best', best && (best.from === square || best.to === square));
    cell.setAttribute('aria-disabled', String(!choosing && !ownPiece));
    if (piece) cell.querySelector('.piece').draggable = !!ownPiece;
  }
}

board.addEventListener('click', event => {
  const cell = event.target.closest('button');
  if (cell) boardClick(cell);
});

board.addEventListener('focusin', event => {
  if (!event.target.matches('button')) return;
  for (const other of board.querySelectorAll('button[tabindex="0"]')) other.tabIndex = -1;
  event.target.tabIndex = 0;
});

board.addEventListener('keydown', event => {
  const delta = {ArrowUp: -1, ArrowDown: 1, ArrowLeft: -1, ArrowRight: 1};
  if (!(event.key in delta)) return;
  const cells = [...board.children];
  const width = board.classList.contains('earth') ? 12 : 8;
  const step = delta[event.key] * (['ArrowUp', 'ArrowDown'].includes(event.key) ? width : 1);
  let index = cells.indexOf(event.target) + step;
  while (cells[index]?.tagName === 'SPAN') index += step;
  cells[index]?.focus();
  event.preventDefault();
});

board.addEventListener('dragstart', event => {
  const piece = event.target;
  const square = piece.closest('[data-square]')?.dataset.square;
  if (!square || !piece.matches('.piece[draggable=true]')) return;
  dragSquare = square;
  selected = square;
  drop = null;
  const {width, height} = piece.getBoundingClientRect();
  event.dataTransfer.setDragImage(piece, width / 2, height / 2);
  event.dataTransfer.setData('text/plain', square);
  event.dataTransfer.effectAllowed = 'move';
  renderBoard();
});

board.addEventListener('dragover', event => {
  if (dragSquare && event.target.closest('button')) event.preventDefault();
});

board.addEventListener('drop', event => {
  const cell = event.target.closest('button');
  if (!dragSquare || !cell) return;
  event.preventDefault();
  if (cell.dataset.square !== dragSquare) boardClick(cell, true);
  dragSquare = null;
});

board.addEventListener('dragend', () => { dragSquare = null; });

function boardClick(cell, dragged = false) {
  if (!state?.canMove || pendingMove || viewPly !== null) return;
  const side = state.turn;
  const revision = state.revision;
  const {square, portal} = cell.dataset;
  const targets = availableMoves().filter(move => portal ? move.portal === portal : move.to === square);
  const direct = targets.filter(move => !move.portal);
  const matches = direct.length ? direct : targets;
  if (matches.length) {
    if (matches.some(move => move.promotion)) {
      const dialog = $('promotion-dialog');
      const options = $('promotion-options');
      const promotions = [...new Set(matches.map(move => move.promotion).filter(Boolean))];
      options.replaceChildren(...promotions.map(promotion => {
        const button = element('button');
        button.value = promotion;
        button.setAttribute('aria-label', 'Promote to ' + PIECE_NAMES[promotion]);
        button.append(pieceIcon(side === 'white' ? promotion.toUpperCase() : promotion));
        return button;
      }));
      dialog.returnValue = '';
      dialog.onclose = () => {
        const move = matches.find(option => option.promotion === dialog.returnValue);
        if (move) sendMove(move, revision);
      };
      dialog.showModal();
    } else {
      sendMove(matches[0], revision);
    }
    return;
  }
  const piece = state.pieces[square];
  const ownPiece = piece && colorOf(piece) === side;
  if ((selected || drop) && (portal || dragged || !ownPiece)) {
    const key = drop ? drop.toUpperCase() + (portal ? '?' : '@') + (portal || square)
      : selected + (portal ? '?' : '') + (portal || square);
    sendMove({key}, revision);
    return;
  }
  if (!square) return;
  selected = selected !== square && ownPiece ? square : null;
  drop = null;
  renderBoard();
  renderPlayers();
}

function sendMove(move, revision) {
  selected = null;
  drop = null;
  renderBoard();
  mutate('move', {move: move.key, revision}, true);
}

function renderMaterial(display, side, captures, balance) {
  const white = side === 'white';
  const lead = Math.max(0, white ? balance : -balance);
  const unmatched = [...PIECES].map(piece => {
    const upper = piece.toUpperCase();
    const difference = (captures[piece] || 0) - (captures[upper] || 0);
    return [white ? piece : upper, white ? difference : -difference];
  }).filter(([, count]) => count > 0);
  const key = JSON.stringify([unmatched, lead]);
  display.hidden = !unmatched.length && !lead;
  if (display.dataset.material === key) return;
  display.dataset.material = key;
  const icons = [], labels = [];
  for (const [piece, count] of unmatched) {
    const group = element('span', 'material-group');
    const kind = PIECE_NAMES[piece.toLowerCase()];
    labels.push(count + ' extra ' + kind + (count === 1 ? '' : 's') + ' captured');
    if (count > 8) group.append(pieceIcon(piece), String(count));
    else for (let n = 0; n < count; n++) group.append(pieceIcon(piece));
    icons.push(group);
  }
  if (lead) {
    labels.push('Material advantage ' + lead);
    icons.push(element('span', 'material-score', '+' + lead));
  }
  display.setAttribute('aria-label', labels.join('. '));
  display.replaceChildren(...icons);
}

function renderPlayers() {
  const showMaterial = !state.pockets && state.variant !== 'antichess';
  const material = showMaterial ? Object.values(state.pieces).reduce((total, piece) =>
    total + (colorOf(piece) === 'white' ? 1 : -1) * MATERIAL_VALUE[piece.toLowerCase()], 0) : 0;
  for (const [id, side] of [['bottom-player', orientation], ['top-player', orientation === 'white' ? 'black' : 'white']]) {
    const player = $(id);
    player.hidden = false;
    player.classList.toggle('white', side === 'white');
    player.classList.toggle('black', side === 'black');
    const label = state.playerNames?.[side] || (side === 'white' ? 'White' : 'Black');
    player.querySelector('strong').textContent = label + (state.computerSide === side
      ? ' · Computer (level ' + state.computerLevel + ')'
      : state.viewer === side ? ' · You' : '');
    renderMaterial(player.querySelector('.material'), side, showMaterial ? state.captures || {} : {}, material);
    const pocket = player.querySelector('.pocket');
    const available = !!state.pockets && side === state.turn && state.canMove && viewPly === null;
    const key = JSON.stringify([side, state.pockets?.[side], available, drop]);
    if (pocketKeys[id] === key) continue;
    pocketKeys[id] = key;
    pocket.replaceChildren();
    for (const [piece, count] of Object.entries(state.pockets?.[side] || {})) {
      if (!count) continue;
      const button = element('button', available && drop === piece ? 'selected' : '');
      button.type = 'button';
      button.disabled = !available;
      button.setAttribute('aria-label', label + ' pocket, ' + count + ' ' + PIECE_NAMES[piece]);
      button.append(pieceIcon(side === 'white' ? piece.toUpperCase() : piece), String(count));
      button.addEventListener('click', () => {
        selected = null;
        drop = drop === piece ? null : piece;
        renderBoard();
        renderPlayers();
        pocket.querySelector('[aria-label="' + button.getAttribute('aria-label') + '"]')?.focus();
      });
      pocket.append(button);
    }
  }
  renderClocks();
}

function renderClocks() {
  if (!state) return;
  const active = state.moves.length % 2 === 0 ? 'white' : 'black';
  for (const id of ['top-player', 'bottom-player']) {
    const player = $(id);
    const clock = player.querySelector('.clock');
    const side = player.classList.contains('white') ? 'white' : 'black';
    const running = state.running && active === side;
    const time = Math.max(0, state.clock[side] - (running ? performance.now() - receivedAt : 0));
    const seconds = Math.ceil(time / 1000);
    const formatted = Math.floor(seconds / 60) + ':' + String(seconds % 60).padStart(2, '0');
    const display = state.clockType === 'none' ? '—' : formatted;
    const label = side + ' remaining time ' + (state.clockType === 'none' ? 'untimed' : formatted);
    if (clock.textContent !== display) clock.textContent = display;
    if (clock.getAttribute('aria-label') !== label) clock.setAttribute('aria-label', label);
    clock.classList.toggle('active', running);
    clock.classList.toggle('low', running && time < 15000);
  }
}

function renderHistory() {
  const count = state.moves.length;
  const key = count + ':' + state.ply + ':' + (viewPly === null) + ':' + (state.moves.at(-1)?.key || '');
  $('move-total').textContent = count + (count === 1 ? ' half-move' : ' half-moves');
  $('previous').disabled = state.ply <= 0;
  $('next').disabled = state.ply >= count;
  $('live').disabled = viewPly === null;
  if (key === recordKey) return;
  recordKey = key;
  $('game-export').hidden = state.variant !== 'earthshift';
  $('game-line').value = ['earthshift:' + state.rulesVersion, ...state.moves.map(move => move.key)].join(' ');
  const historyList = $('history');
  const focused = historyList.contains(document.activeElement);
  const scroll = historyList.scrollTop;
  const rows = [];
  if (!count) rows.push(element('p', '', 'No moves yet'));
  for (let index = 0; index < count; index += 2) {
    const row = element('div', 'move-row');
    row.append(element('span', 'move-index', (index / 2 + 1) + '.'));
    for (let j = index; j <= index + 1 && j < count; j++) {
      const ply = j + 1;
      const button = element('button', '', state.moves[j].label);
      button.type = 'button';
      button.dataset.ply = ply;
      button.setAttribute('aria-current', String(state.ply === ply));
      button.addEventListener('click', () => showPly(ply));
      row.append(button);
    }
    rows.push(row);
  }
  historyList.replaceChildren(...rows);
  historyList.scrollTop = viewPly === null ? historyList.scrollHeight : scroll;
  if (focused) historyList.querySelector('[aria-current=true]')?.focus({preventScroll: true});
}

function showPly(ply) {
  if (!state) return;
  viewPly = ply === state.moves.length ? null : ply;
  selected = null;
  drop = null;
  engineResult = null;
  loadRoom();
}

$('previous').addEventListener('click', () => showPly(Math.max(0, state.ply - 1)));
$('next').addEventListener('click', () => showPly(Math.min(state.moves.length, state.ply + 1)));
$('live').addEventListener('click', () => showPly(state.moves.length));
$('flip').addEventListener('click', () => {
  orientation = orientation === 'white' ? 'black' : 'white';
  renderBoard();
  renderPlayers();
});
$('join').addEventListener('click', () => mutate('join', {playerName: $('join-name').value.trim()}));
$('room-privacy').addEventListener('change', async event => {
  const checkbox = event.target;
  checkbox.disabled = true;
  await mutate('privacy', {private: checkbox.checked});
  checkbox.checked = !!state?.private;
  checkbox.disabled = false;
});
$('undo').addEventListener('click', () => {
  if (!state?.canUndo) return;
  const count = state.moves.length;
  const computerReplied = state.mode === 'computer' && state.turn === state.viewer;
  const ply = viewPly ?? Math.max(0, count - (computerReplied ? 2 : 1));
  mutate('undo', {revision: state.revision, ply});
});
$('resign').addEventListener('click', () => {
  $('resign-dialog').returnValue = '';
  $('resign-dialog').showModal();
});
$('resign-dialog').addEventListener('close', () => {
  if ($('resign-dialog').returnValue === 'resign') mutate('resign', {revision: state.revision});
});
$('copy').addEventListener('click', async () => {
  try {
    await navigator.clipboard.writeText($('invite-url').value);
    $('copy').textContent = 'Copied';
    setTimeout(() => { $('copy').textContent = 'Copy link'; }, 1800);
  } catch {
    $('invite-url').focus();
    $('invite-url').select();
  }
});
$('copy-game').addEventListener('click', async () => {
  const field = $('game-line');
  const button = $('copy-game');
  try {
    await navigator.clipboard.writeText(field.value);
    button.textContent = 'Copied';
    setTimeout(() => { button.textContent = 'Copy game'; }, 1800);
  } catch {
    field.focus();
    field.select();
  }
});

function clockLabel(room) {
  if (room.clockType !== 'custom') return CLOCKS[room.clockType];
  const {initialSeconds, incrementSeconds} = room.clockSettings;
  const minutes = Math.floor(initialSeconds / 60);
  const seconds = initialSeconds % 60;
  const start = [minutes ? minutes + ' min' : '', seconds ? seconds + ' sec' : ''].filter(Boolean).join(' ');
  return start + (incrementSeconds ? ' + ' + incrementSeconds + ' sec' : '');
}

function renderGameResult(notify) {
  const result = state.result;
  const dialog = $('game-over-dialog');
  $('game-result').hidden = !result;
  if (!result) {
    if (dialog.open) dialog.close();
    return;
  }
  const winner = state.playerNames?.[result.winner] || (result.winner === 'white' ? 'White' : 'Black');
  const title = !result.winner ? 'Draw' : state.viewer === result.winner ? 'You won'
    : ['white', 'black'].includes(state.viewer) ? 'You lost' : winner + ' wins';
  $('game-result-title').textContent = title;
  $('game-result-reason').textContent = result.reason;
  if (notify) {
    for (const id of ['promotion-dialog', 'resign-dialog']) {
      if ($(id).open) $(id).close('');
    }
    $('game-over-title').textContent = title;
    $('game-over-reason').textContent = result.reason;
    if (!dialog.open) dialog.showModal();
  }
}

function renderRoom(notifyGameEnd = false) {
  const mode = MODES[state.mode][0];
  document.title = state.name + ' · Earthshift';
  $('page-title').textContent = state.name;
  $('page-title').title = state.name;
  $('workspace').classList.remove('lobby');
  $('game-heading').hidden = false;
  $('playing').hidden = false;
  $('subtitle').hidden = true;
  for (const id of ['new-game', 'board-footer', 'room-panel']) $(id).hidden = false;
  $('setup').hidden = true;
  $('room-title').textContent = mode;
  $('time-label').textContent = clockLabel(state);
  $('invite').hidden = state.private && !state.waitingFor || !state.listed && state.mode !== 'online';
  if (!$('invite').hidden) {
    const url = new URL(roomPath(roomId), location.origin).href;
    if ($('invite-url').value !== url) $('invite-url').value = url;
  }
  $('join').hidden = !state.canJoin;
  $('join-name-field').hidden = !state.canJoin;
  if (state.canJoin) $('join').textContent = 'Join as ' + (state.waitingFor === 'white' ? 'White' : 'Black');
  $('undo').hidden = !state.canUndo;
  $('undo').textContent = viewPly !== null ? 'Rewind here'
    : state.mode === 'computer' && state.turn === state.viewer ? 'Undo turn' : 'Undo move';
  $('resign').hidden = !state.viewer || !['online', 'computer'].includes(state.mode) || !state.ready || !!state.result;
  $('public-rooms').hidden = true;
  $('room-visibility').textContent = state.listed ? 'Public' : state.private ? 'Private' : 'Unlisted';
  $('room-privacy-label').hidden = !state.canSetPrivacy;
  $('room-privacy').checked = state.private;
  $('show-moves-setting').textContent = state.showLegalMoves ? 'Shown' : 'Hidden';
  $('illegal-limit-setting').textContent = state.illegalMoveLimit === -1 ? 'Unlimited' : state.illegalMoveLimit;
  $('illegal-attempts').textContent = 'White ' + state.illegalMoves.white + ' · Black ' + state.illegalMoves.black;
  $('analysis-panel').hidden = !state.canAnalyze || !state.viewer;
  const status = state.result ? 'Game over'
    : state.waitingFor ? 'Waiting for ' + (state.waitingFor === 'white' ? 'White' : 'Black')
    : state.computerTurn ? 'Computer is thinking…'
    : (state.turn === 'white' ? 'White' : 'Black') + ' to move' + (state.check ? ' · Check' : '');
  $('board-status').textContent = viewPly === null ? status
    : 'Reviewing position after ' + state.ply + ' half-moves';
  renderGameResult(notifyGameEnd);
  $('room-message').hidden = !!state.viewer || !!state.result || !state.ready;
  $('room-message').textContent = 'Spectating';
  const nextEngineKey = state.positionRevision + ':' + state.ply;
  if (nextEngineKey !== engineKey) {
    engineKey = nextEngineKey;
    engineResult = null;
    engineAfter = 0;
  }
  renderPlayers();
  renderBoard();
  renderHistory();
  if (!engineResult && !engineRequest) renderAnalysis('');
  maybeComputer();
  maybeAnalyze();
}

function evaluation(score) {
  if (!score) return '—';
  if ('mate' in score) return (score.mate >= 0 ? '+' : '−') + 'M' + Math.abs(score.mate);
  return (score.cp > 0 ? '+' : score.cp < 0 ? '−' : '') + (Math.abs(score.cp) / 100).toFixed(2);
}

function renderAnalysis(message) {
  const enabled = $('analysis-switch').checked && !$('analysis-panel').hidden;
  $('analysis-content').hidden = !enabled;
  if (!enabled) return;
  const lines = engineResult?.lines || [];
  const first = lines[0];
  $('engine-status').textContent = engineResult
    ? engineResult.engine + (engineResult.depth ? ' · Depth ' + engineResult.depth : '')
      + (first?.moves?.[0] ? ' · Best move ' + first.moves[0].label : '')
    : message;
  $('evaluation').hidden = !first;
  if (first) {
    $('eval-score').textContent = evaluation(first.score);
    $('eval-score').title = 'Evaluation from White’s perspective';
    const equivalent = 'mate' in first.score ? Math.sign(first.score.mate) * 2800 : first.score.cp;
    const white = 50 + 49 * Math.tanh(equivalent / 500);
    $('eval-fill').style.width = white + '%';
  }
  $('analysis-lines').replaceChildren(...lines.map(line => {
    const row = element('div', 'line');
    row.append(element('strong', '', evaluation(line.score)),
      element('span', '', line.moves.map(move => move.label).join('  ')));
    return row;
  }));
}

async function maybeAnalyze() {
  if (!state || !$('analysis-switch').checked || $('analysis-panel').hidden || engineResult ||
      state.computerTurn || engineRequest || performance.now() < engineAfter) return;
  const key = engineKey;
  engineRequest = key;
  renderAnalysis('Analyzing position…');
  try {
    const payload = await api(endpoint('analysis'), {ply: state.ply});
    if (engineKey === key && $('analysis-switch').checked) {
      engineResult = payload.analysis;
      renderAnalysis('');
      renderBoard();
    }
  } catch (error) {
    if (engineKey === key) {
      renderAnalysis(error.message);
      engineAfter = performance.now() + 1800;
    }
  } finally {
    engineRequest = null;
    if (engineKey !== key) maybeAnalyze();
  }
}

$('analysis-switch').addEventListener('change', () => {
  if (!$('analysis-switch').checked) {
    engineResult = null;
    renderAnalysis('');
    renderBoard();
  } else {
    engineAfter = 0;
    maybeAnalyze();
  }
});

async function maybeComputer() {
  if (!state?.computerTurn || pendingMove || computerRequest !== null ||
      performance.now() < computerAfter) return;
  const revision = state.revision;
  computerRequest = revision;
  try {
    const payload = await api(endpoint('computer'), {revision});
    if (viewPly === null) {
      ++loadSequence;
      accept(payload);
    } else {
      await loadRoom();
    }
    if ($('error').dataset.engine) {
      delete $('error').dataset.engine;
      errorMessage();
    }
  } catch (error) {
    if (error.status !== 409 && error.status !== 503) {
      $('error').dataset.engine = 'true';
      errorMessage(error.message);
    }
    computerAfter = performance.now() + 1100;
  } finally {
    computerRequest = null;
  }
}

async function loadDirectory() {
  if (roomId || directoryPending) return;
  directoryPending = true;
  const refresh = $('refresh-rooms');
  const status = $('public-rooms-status');
  refresh.disabled = true;
  try {
    const {rooms} = await api('/api/rooms');
    if (roomId) return;
    if (!rooms.length) status.textContent = 'No public rooms yet.';
    status.hidden = rooms.length > 0;
    const snapshot = JSON.stringify(rooms);
    if (directorySnapshot === snapshot) return;
    directorySnapshot = snapshot;
    const list = $('public-room-list');
    const focused = list.contains(document.activeElement) ? document.activeElement.getAttribute('href') : null;
    list.replaceChildren(...rooms.map(room => {
      const row = element('li', 'public-room');
      const details = element('div');
      const status = room.joinable ? 'Waiting for ' + (room.waitingFor === 'white' ? 'White' : 'Black') : 'In progress';
      const name = element('strong', '', room.name);
      name.title = room.name;
      details.append(name,
        element('span', 'hint', [MODES[room.mode][0], clockLabel(room), status].join(' · ')));
      const link = element('a', 'secondary', room.joinable ? 'Join' : 'Watch');
      link.href = roomPath(room.id);
      link.setAttribute('aria-label', (room.joinable ? 'Join ' : 'Watch ') + room.name);
      row.append(details, link);
      return row;
    }));
    if (focused) {
      ([...list.querySelectorAll('a')].find(link => link.getAttribute('href') === focused) || refresh)
        .focus({preventScroll: true});
    }
  } catch {
    if (!roomId) {
      status.textContent = 'Could not load public rooms.';
      status.hidden = false;
    }
  } finally {
    refresh.disabled = false;
    directoryPending = false;
  }
}

$('refresh-rooms').addEventListener('click', loadDirectory);

function startPolling() {
  if (polling) return;
  polling = true;
  setInterval(renderClocks, 250);
  let ticks = 0;
  setInterval(() => {
    ticks++;
    const watching = state && !state.viewer && (!state.result || ticks % 5 === 0);
    const running = state && !state.result && (state.mode === 'online' || state.running || state.computerTurn);
    const presenceDue = performance.now() - lastPresence >= 15_000;
    const activeView = !document.hidden && (watching || running);
    if (!loadsInFlight && !roomUnavailable && (!state || activeView || state.computerTurn || presenceDue)) loadRoom(true);
    if (!document.hidden) maybeAnalyze();
    maybeComputer();
  }, 1250);
  window.addEventListener('focus', () => { if (!loadsInFlight) loadRoom(); });
  window.addEventListener('popstate', () => location.reload());
}

updateSetup();
if (roomId) {
  for (const id of ['setup', 'public-rooms']) $(id).hidden = true;
  $('workspace').classList.remove('lobby');
  $('game-heading').hidden = false;
  $('new-game').hidden = false;
  $('subtitle').hidden = false;
  $('subtitle').textContent = 'Loading game…';
  loadRoom();
  startPolling();
} else {
  loadDirectory();
  setInterval(() => { if (!document.hidden) loadDirectory(); }, 18000);
}
