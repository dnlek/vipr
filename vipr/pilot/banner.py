"""Start-up banner for `vipr pilot` (mirrors design/logo/vipr-lockup.png)."""

from __future__ import annotations

import os
import sys

ART = r"""
 ▀█▄  ▀█▄             ▄▄▄▄▄
   ▀█▄  ▀█▄        ▄█▀▀ {e} ▀▀█▄
     ▀█▄  ▀█▄    ▄█▀ ▄▄▄▄▄▄▄█▀      _
       ▀█▄  ▀█▄▄█▀ ▄█▀       _   __(_)___  _____
         ▀█▄  ▀▀ ▄█▀        | | / / / __ \/ ___/
           ▀█▄ ▄█▀          | |/ / / /_/ / /
             ▀█▀            |___/_/ .___/_/
                                 /_/
"""
RED, WHITE, RESET = "\x1b[38;2;232;48;42m", "\x1b[38;2;242;242;238m", "\x1b[0m"


def banner(color: bool) -> str:
    if not color:
        return ART.format(e="◆")
    return WHITE + ART.format(e=RED + "◆" + WHITE) + RESET


def show(out=None) -> None:
    """Print only to a terminal: the loop child writes to live.log, which stays clean."""
    out = out or sys.stdout
    if out.isatty():
        print(banner(color="NO_COLOR" not in os.environ), file=out, flush=True)
