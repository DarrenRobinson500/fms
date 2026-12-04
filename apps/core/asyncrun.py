"""Running an asyncio service from a management command until Ctrl+C or SIGTERM (supervisord's stop)."""
import asyncio
import signal
import sys


def selector_policy():
    if sys.platform == 'win32':
        # aiomqtt (paho) needs the selector event loop; Windows defaults to the proactor loop.
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


def run_service(main):
    """main(stop) is a coroutine function that returns once stop is set."""
    selector_policy()

    async def wrapper():
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop.set)
            except (NotImplementedError, RuntimeError):  # Windows: Ctrl+C arrives as KeyboardInterrupt
                pass
        await main(stop)

    try:
        asyncio.run(wrapper())
    except KeyboardInterrupt:
        pass
