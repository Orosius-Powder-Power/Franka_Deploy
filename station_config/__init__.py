"""Shared FR3 installation. Import camera or robot without opening a device."""
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
WORKSPACE_ROOT = PROJECT_ROOT.parent

# The workbench uses the control host's existing sibling checkouts. Make them
# available even when a provider is loaded before the hardware driver.
for _source in (WORKSPACE_ROOT / 'franka-control-center/src', WORKSPACE_ROOT / 'franka_infra/src'):
    if _source.is_dir() and str(_source) not in sys.path:
        sys.path.insert(0, str(_source))
