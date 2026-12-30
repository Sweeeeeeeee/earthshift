# Earthshift

Earthshift is chess on two offset board halves. A move onto an empty space outside either half passes through a portal to the mirrored square on the same rank. Pieces follow their ordinary movement, and occupied squares block sliding paths. The room keeps its rules version so recorded games can be replayed.

Play online, on one device, or against fifteen computer levels. Public rooms can be browsed and watched. Private rooms support invited play. Rooms include player names, custom clocks, legal-move settings, illegal-move limits, captured material, and game results. Same-device and computer games support takebacks. Analysis shows evaluations, best moves, and variations. Import and export use a single line of Earthshift moves.

## Run locally

Requires Docker and the Docker Compose plugin.

```sh
git clone https://github.com/Sweeeeeeeee/earthshift.git
cd earthshift
docker compose up -d --build
curl -fsS http://127.0.0.1:8080/health
```

Open [the local game](http://127.0.0.1:8080/). The image includes Python, the trained Earthshift evaluator, the native C++ search, Stockfish, and Fairy-Stockfish. The frontend is served by Python and needs no Node build. The `rooms` Docker volume persists SQLite across container updates.

For a VM, a public domain, or a mount such as `https://example.com/games/earthshift/`, use the [hosting and integration guide](docs/INTEGRATION.md). For maintenance, see [CLAUDE.md](CLAUDE.md).

## Run the tests without Docker

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install --require-hashes -r requirements.txt
python -m unittest discover
```

The Python tests cover the rules, clocks, room lifecycle, game-line replay, and takebacks. To exercise native search and both system engines, use the Docker deployment.

Dependency details are in [NOTICE.md](NOTICE.md).
