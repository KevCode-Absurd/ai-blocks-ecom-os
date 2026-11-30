import sys

if sys.argv[1:2] == ["build"]:
    from core.desktop.build import main
    raise SystemExit(main(sys.argv[2:]))

from core.desktop.app import main

raise SystemExit(main())
