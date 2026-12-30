"""A throwaway hub for run.sh: the real identity route behind the real plain and encrypted doors. Prints
`<plain port> <routing key> <port of a second encrypted door with a different certificate>`, then serves until killed."""
import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "hub"))

from aiohttp import web                                                     # noqa: E402
from printerpilot_hub import hub, lan_tls, paths, relay_identity            # noqa: E402
from printerpilot_hub.server import CTX, lan_identity                       # noqa: E402


async def listen(app: web.Application) -> tuple[web.AppRunner, int]:
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    return runner, site._server.sockets[0].getsockname()[1]


async def main() -> None:
    ident = relay_identity.load_or_create()
    ctx = SimpleNamespace(lan_tls=None)
    app = web.Application()
    app[CTX] = ctx
    app.router.add_get("/v1/lan/identity", lan_identity)
    runner, plain = await listen(app)
    ctx.lan_tls = await lan_tls.open_door(runner, "127.0.0.1", plain, hub.port_is_free)
    paths.lan_certificate_path().unlink()                                    # the next one is somebody else's
    other = await lan_tls.open_door(runner, "127.0.0.1", plain + 20, hub.port_is_free)
    print(plain, ident.routing_pubkey_b64, other.port, flush=True)
    await asyncio.Event().wait()


asyncio.run(main())
