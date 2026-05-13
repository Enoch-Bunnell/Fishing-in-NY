"""Allow `python -m fishny` as an alternative to the installed `fishny` script."""

from .cli import main

raise SystemExit(main())
