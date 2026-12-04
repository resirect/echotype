import sys

if '--terminal' in sys.argv[1:] or '-t' in sys.argv[1:]:
    # No GTK for the terminal mode: it also runs without a display.
    from .tui import main
else:
    from .app import main

sys.exit(main())
