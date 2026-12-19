'use strict';

const room = location.pathname.match(/^\/room\/([A-Za-z0-9_-]{16})$/);
if (room && location.hostname.startsWith('chess.')) {
  const target = new URL(location.pathname, 'https://earthshift.' + location.hostname.slice(6));
  try {
    const key = 'aniwe-chess:' + room[1];
    let seat;
    try {
      seat = localStorage.getItem(key);
    } catch {
      seat = sessionStorage.getItem(key);
    }
    if (/^[A-Za-z0-9_-]{32}$/.test(seat || '')) target.hash = 'seat=' + seat;
  } finally {
    location.replace(target.href);
  }
}
