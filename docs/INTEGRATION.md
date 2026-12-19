# Host Earthshift on a VM or an existing site

Run one Earthshift container behind your HTTPS reverse proxy. It serves the HTML, CSS, JavaScript, game API, and engine from the same origin. Players enter optional display names and receive browser-local seat credentials. Earthshift does not require the surrounding website's identity service.

## Choose a public URL

For a dedicated domain or subdomain, set DNS to the VM and leave `EARTHSHIFT_BASE_PATH` empty. This Caddyfile uses a subdomain and a host proxy. [Caddy reverse proxy documentation](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy)

```caddyfile
chess.example.com {
    reverse_proxy 127.0.0.1:8080
}
```

To add the game at `https://example.com/games/earthshift/`, put the following in a local `.env` file.

```dotenv
EARTHSHIFT_BASE_PATH=/games/earthshift
```

Add the two locations to the existing HTTPS virtual host. Preserve the entire request path. This example's `proxy_pass` deliberately has no URI component. [Nginx proxy_pass documentation](https://nginx.org/en/docs/http/ngx_http_proxy_module.html#proxy_pass)

```nginx
location = /games/earthshift {
    return 308 /games/earthshift/;
}
location ^~ /games/earthshift/ {
    proxy_pass http://127.0.0.1:8080;
    proxy_set_header Host $host;
}
```

Link to the game from the host site's navigation. Configure the proxy to forward the game root, rooms, assets, and API routes. Earthshift builds the invite URL from the player's actual browser origin and the configured base path. For example, a room created at `https://example.com/games/earthshift/` shares a link at `https://example.com/games/earthshift/room/<id>`. Put this route ahead of catch-all routes for the host site's frontend. Serve the HTML as a page. Earthshift's responses prevent iframe embedding.

## Configure and operate

| Setting | Default | Purpose |
| --- | --- | --- |
| `EARTHSHIFT_BASE_PATH` | Empty | URL mount at the site root or a prefix such as `/games/earthshift`. |
| `EARTHSHIFT_BIND` | `127.0.0.1` | Host address for the published container port. Keep loopback when the proxy runs on the same VM. |
| `EARTHSHIFT_PORT` | `8080` | Host port. The container always listens on `8080`. |
| `EARTHSHIFT_LOGIN_URL` | Empty | Optional host login link, such as `/login` or `https://example.com/login`. |
| `EARTHSHIFT_PORTAL_ACCOUNT` | `0` | Enable the existing Aniwe-style account widget when the host already supplies its same-origin `/_auth/` endpoints. It takes precedence over the simple login link. |

On a site with its own accounts, use the login link for navigation. If access requires authentication, enforce it at the host proxy across the entire Earthshift path. The proxy must forward the game's own `Authorization: Bearer …` header to Earthshift because it identifies each room seat.

Deploy with `docker compose up -d --build --wait`. Check the local upstream at `http://127.0.0.1:8080/health` and the public URL at `/health` under the configured mount. The browser uses periodic HTTP requests and needs no WebSocket upgrade. Engine queries can take several seconds, so allow at least 60 seconds for an upstream response. Run a single application replica per SQLite database.

For updates, keep the same Compose project and `rooms` volume. Use `docker compose logs -f earthshift` to investigate startup. SQLite lives at `/data/rooms.sqlite3`. For a backup or VM move, use SQLite's backup operation or stop the writer before copying the database and any SQLite WAL files. A host bind mount must be writable by the image's `nobody` user. Avoid deleting the volume when replacing or restarting the service.

Room links identify a room in the current database. Copying an old link to a new deployment only works if its database contains that room. Browser seat credentials are scoped to the old origin and do not follow a domain change. For moving a game without the database, copy its game line and paste it into a new Analysis room. An example import is `earthshift:3 d2d4 d7d5 d4e5~d5`. It restores the moves and board position. Room names, clocks, player credentials, and spectators stay with the original room. Idle rooms expire after five minutes without a connected browser.

## Deployment acceptance checks

1. Open the public lobby and create a public online room. Copy the invite and open it in a second browser profile. Confirm the URL stays on the new hostname and includes its mount path.
2. Enter both names, join, make moves, and confirm clocks and turn order agree in both profiles. Open a public room as a spectator and check the private-room setting.
3. Start a same-device game and rewind a move. Start a computer game, select a difficulty, and confirm the engine replies.
4. Import the sample game line in Analysis. Enable analysis and confirm it returns an evaluation, a best move, and a variation. Disable analysis again.
5. Check drag and drop, game-over notices, and the optional login control at a narrow viewport. Reload a room URL directly to confirm it routes to Earthshift.
