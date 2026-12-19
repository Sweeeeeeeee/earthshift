# Dependencies

The source repository contains the Earthshift application and its engine source. The Docker build downloads runtime dependencies from their package distributions.

- [python-chess](https://python-chess.readthedocs.io/en/latest/#license) is GPL-3.0-or-later.
- [Stockfish](https://github.com/official-stockfish/Stockfish/blob/master/Copying.txt) and [Fairy-Stockfish](https://github.com/fairy-stockfish/Fairy-Stockfish/blob/master/Copying.txt) are used as separate engine processes for retained chess variants. Their Debian packages carry their license and copyright notices.
- Current Earthshift positions use the bundled rules-aware native search and evaluator. Stockfish evaluations were used during initial training, followed by Earthshift self-play. The game and analysis engine work without training or external inference at deployment.
