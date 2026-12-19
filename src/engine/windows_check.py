"""Dependency/FFmpeg check used by the Windows launcher (no network requests)."""
import argparse
from pathlib import Path
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--quick", action="store_true")
    args = parser.parse_args()
    if sys.version_info < (3, 10):
        raise SystemExit("Python 3.10 or newer is required.")
    import server
    server.app.build_middleware_stack()
    if not Path(server.FFMPEG_PATH).is_file():
        raise SystemExit("The bundled FFmpeg executable is missing. Re-run setup.")
    if not args.quick:
        subprocess.run([server.FFMPEG_PATH, "-version"], check=True,
                       stdout=subprocess.DEVNULL)
        print("Engine imports, middleware and bundled FFmpeg: OK")


if __name__ == "__main__":
    main()
