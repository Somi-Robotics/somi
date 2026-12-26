"""Built-in plugin helpers, manifest schema, catalog discovery, and scaffolding."""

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
from somi.plugins.vision import detect_tabletop_objects_from_rgbd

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
