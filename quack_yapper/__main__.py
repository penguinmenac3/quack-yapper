from __future__ import annotations

import argparse
import asyncio
import sys


def main() -> None:
    from quack_yapper.cuda_runtime import configure_cuda_libraries

    configure_cuda_libraries()
    if len(sys.argv) > 1 and sys.argv[1] == "setup":
        parser = argparse.ArgumentParser(
            prog="quack-yapper setup",
            formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        )
        parser.add_argument(
            "--sample-seconds",
            type=float,
            default=30.0,
            help="microphone sample duration",
        )
        parser.add_argument(
            "--max-realtime-factor",
            type=float,
            default=0.8,
            help="largest acceptable transcription time divided by audio duration",
        )
        args = parser.parse_args(sys.argv[2:])
        try:
            from quack_yapper.setup_command import SetupError, run_setup

            asyncio.run(
                run_setup(
                    args.sample_seconds,
                    args.max_realtime_factor,
                    output=lambda message: print(message, flush=True),
                )
            )
        except KeyboardInterrupt:
            parser.exit(1, "Setup cancelled.\n")
        except (SetupError, ValueError) as exc:
            parser.exit(1, f"Setup failed: {exc}\n")
        except Exception:
            parser.exit(1, "Setup failed unexpectedly.\n")
        return

    from quack_yapper import app

    app.main()


if __name__ == "__main__":
    main()
