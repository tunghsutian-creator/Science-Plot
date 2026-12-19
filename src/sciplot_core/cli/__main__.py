import signal

from sciplot_core.cli import main

# Allow the ordinary cancellation path to unwind temporary work and reap Qt.
signal.signal(signal.SIGTERM, signal.default_int_handler)

raise SystemExit(main())
