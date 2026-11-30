"""Command line: `python -m teddy_audio_bridge run -c config.yaml`."""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys

from aiohttp import web

from .config import Config, ConfigError, load_config
from .player import Player
from .sources import SHARED_SOURCES, start_source

log = logging.getLogger("teddy_audio_bridge")


def build_players(cfg: Config) -> dict[str, Player]:
    return {p.id: Player(p.id, p.name, max_buffer_ms=cfg.max_buffer_ms) for p in cfg.players}


async def run(cfg: Config) -> None:
    # SIGTERM (docker stop) cancels everything, so sources stop their shairport-sync/go-librespot
    main_task = asyncio.current_task()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, main_task.cancel)
    from .controller import Controller
    from .http_out import make_app
    from .teddycloud import BoxStateTracker, TeddyCloudApi, run_state_client

    players = build_players(cfg)
    tracker = BoxStateTracker()
    controller = Controller(players, cfg.figure_to_player(), tracker)
    api = TeddyCloudApi(cfg.teddycloud.url, cfg.teddycloud.username, cfg.teddycloud.password)

    tasks = [
        asyncio.create_task(start_source(players[p.id], src), name=f"source-{p.id}")
        for p in cfg.players
        for src in p.sources
        if src["type"] not in SHARED_SOURCES
    ]
    used = {src["type"] for p in cfg.players for src in p.sources}
    if "airplay" in used:
        from .sources.airplay import run_airplay

        tasks.append(asyncio.create_task(run_airplay(cfg, players), name="airplay"))
    if "spotify" in used:
        from .sources.spotify import run_spotify

        tasks.append(asyncio.create_task(run_spotify(cfg, players), name="spotify"))
    if "sendspin" in used:
        from .sources.sendspin import run_sendspin  # needs Python 3.12 and aiosendspin

        tasks.append(asyncio.create_task(run_sendspin(cfg, players), name="sendspin"))
    tasks.append(asyncio.create_task(run_state_client(cfg, tracker, api), name="state-client"))

    runner = web.AppRunner(make_app(players, controller.status))
    await runner.setup()
    await web.TCPSite(runner, cfg.listen.host, cfg.listen.port).start()
    log.info("listening on %s:%d, %d players", cfg.listen.host, cfg.listen.port, len(players))
    try:
        await asyncio.gather(*tasks)
    finally:
        # end open streams first: the server's cleanup waits for their handlers
        for player in players.values():
            player.close_readers()
        await runner.cleanup()
        await api.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="teddy_audio_bridge")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_run = sub.add_parser("run", help="run the bridge")
    p_run.add_argument("-c", "--config", required=True)
    p_prov = sub.add_parser("provision", help="point the configured figures at their player streams")
    p_prov.add_argument("-c", "--config", required=True)
    p_prov.add_argument("--dry-run", action="store_true", help="only print what would be set")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        cfg = load_config(args.config)
    except (ConfigError, OSError) as e:
        print(f"config error: {e}", file=sys.stderr)
        return 2

    if args.cmd == "run":
        try:
            asyncio.run(run(cfg))
        except (KeyboardInterrupt, asyncio.CancelledError):
            log.info("stopped")
    elif args.cmd == "provision":
        return asyncio.run(run_provision(cfg, args.dry_run))
    return 0


async def run_provision(cfg: Config, dry_run: bool) -> int:
    from .provision import provision
    from .teddycloud import TeddyCloudApi

    api = TeddyCloudApi(cfg.teddycloud.url, cfg.teddycloud.username, cfg.teddycloud.password)
    try:
        for line in await provision(cfg, api, dry_run):
            print(line)
    except Exception as e:
        print(f"provisioning failed: {e}", file=sys.stderr)
        return 1
    finally:
        await api.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
