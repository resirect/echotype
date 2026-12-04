"""The settings classes mix our methods into GTK widgets: a method named like a
GTK one (pick, show, ...) hides GTK's or is hidden by it, and only breaks when
clicked. Catch that here."""
import pytest

gi = pytest.importorskip('gi')
try:
    gi.require_version('Gtk', '4.0')
    gi.require_version('Adw', '1')
    from gi.repository import Adw  # noqa: E402
except (ValueError, ImportError):
    pytest.skip('GTK 4 / libadwaita not installed', allow_module_level=True)

from echotype.ui.controls import Controls  # noqa: E402
from echotype.ui.preferences import SettingsView  # noqa: E402
from echotype.ui.quick import QuickPanel  # noqa: E402


def own_methods(cls):
    return [name for name in vars(cls) if not name.startswith('__')]


@pytest.mark.parametrize('cls, base', [(Controls, Adw.Bin), (Controls, Adw.BreakpointBin),
                                       (QuickPanel, Adw.Bin), (SettingsView, Adw.BreakpointBin)])
def test_no_gtk_names(cls, base):
    assert [name for name in own_methods(cls) if hasattr(base, name)] == []
