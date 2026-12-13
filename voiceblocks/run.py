"""Single-instance entry point for Windows, macOS and Linux."""
import asyncio
import os
from pathlib import Path

from voiceblocks.bot import main

root = Path(__file__).resolve().parent.parent
os.umask(0o077)
state = Path(os.environ.get("STATE_DIR", root))
state.mkdir(parents=True, exist_ok=True)
with (state / "bot.lock").open("a+b") as lock:
    try:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (OSError, BlockingIOError):
        raise SystemExit("Bot is already running") from None
    (state / "bot.pid").write_text(str(os.getpid()) + "\n", encoding="ascii")
    asyncio.run(main())
