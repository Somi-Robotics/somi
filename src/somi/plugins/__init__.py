"""Built-in plugin helpers, manifest schema, catalog discovery, and scaffolding."""

from typing import TYPE_CHECKING, Any

from somi.plugins.catalog import (
    BUILTIN_PLUGINS_DIR,
    PluginCatalog,
    RegisteredCapability,
    RegisteredDemo,
    RegisteredPlugin,
    RegisteredRobot,
    RegisteredScene,
    install_plugin,
    remove_plugin,
    user_plugins_dir,
    validate_plugin_dir,
)
from somi.plugins.lifecycle import ManagedCapability
from somi.plugins.manifest import (
    CapabilityContribution,
    DemoContribution,
    PluginManifest,
    RobotContribution,
    SceneContribution,
)
from somi.plugins.scaffold import scaffold_plugin

if TYPE_CHECKING:
    from somi.plugins.vision import detect_tabletop_objects_from_rgbd


def __getattr__(name: str) -> Any:
    if name == "detect_tabletop_objects_from_rgbd":
        from somi.plugins.vision import detect_tabletop_objects_from_rgbd

        return detect_tabletop_objects_from_rgbd
    raise AttributeError(name)


__all__ = [
    "BUILTIN_PLUGINS_DIR",
    "CapabilityContribution",
    "DemoContribution",
    "ManagedCapability",
    "PluginCatalog",
    "PluginManifest",
    "RegisteredCapability",
    "RegisteredDemo",
    "RegisteredPlugin",
    "RegisteredRobot",
    "RegisteredScene",
    "RobotContribution",
    "SceneContribution",
    "detect_tabletop_objects_from_rgbd",
    "install_plugin",
    "remove_plugin",
    "scaffold_plugin",
    "user_plugins_dir",
    "validate_plugin_dir",
]
