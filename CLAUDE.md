# Maintain or integrate Earthshift

Start with [README.md](README.md) and the [hosting and integration guide](docs/INTEGRATION.md). Carry the entire service to the destination. The engine, room API, clocks, spectators, undo, and import all require the Python backend.

## Source map

- `server.py` serves assets and the room API. It owns room creation, seat tokens, privacy, polls, timekeeping, undo, SQLite persistence, and game-line import.
- `site/index.html`, `site/earthshift.js`, and `site/earthshift.css` implement the lobby, board, spectators, controls, analysis, game results, and responsive layout.
- `earthshift.py` implements legal rule versions and portal geometry. `game.py` adapts the game rules to the room service, manages evaluation, and selects computer difficulty.
- `native/` and `native_engine.py` implement and bind the C++ search for the current rules. `earth_engine.py`, `earth_model.json`, and `train_earth.py` provide the trained evaluation, Python fallback, and training code. [Native engine notes](native/README.md)
- `Dockerfile` builds the native library and installs the runtime engines. `compose.yml` runs the service with a persistent database volume.

Serve the UI and API together at the public origin. Set `EARTHSHIFT_BASE_PATH` if mounting within a larger site, and preserve the prefix at the proxy. Use the existing relative URL helpers so links keep working across domains and ports. Never commit room data or browser seat tokens.

The lobby reads `GET /api/rooms` and creates games with `POST /api/rooms`. Room pages poll `GET /api/rooms/<id>`; mutations use endpoints under that same room URL. The server validates every move and rejects stale revisions. Analysis and computer moves run server-side and use the exact rules version stored with the room. Keep that contract when adapting the frontend.

Run `python -m unittest discover`, `docker compose config --quiet`, and `docker compose up -d --build --wait`. Then run the acceptance checks in the hosting guide. Preserve old rule versions and existing game lines when changing portal geometry or engine behavior.
