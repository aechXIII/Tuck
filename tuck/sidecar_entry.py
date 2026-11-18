"""Frozen entry point for ``tuck-sidecar.exe``.

``tuck.sidecar.__main__`` uses package-relative imports, which fail when
PyInstaller runs it as a top-level script. This wrapper imports it as a proper
submodule so ``__package__`` is set correctly.
"""

from __future__ import annotations

import sys

from tuck.sidecar.__main__ import main

if __name__ == "__main__":
    # Motionade's worker is this executable started again with its job file
    if len(sys.argv) == 3 and sys.argv[1] == "--motionade-worker":
        from tuck.motionade.worker import main as motionade_worker

        motionade_worker()
    raise SystemExit(main())
