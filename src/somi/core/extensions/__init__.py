"""Built-in plugin helpers, manifest schema, catalog discovery, and scaffolding."""

from somi.contracts.plugin import (
    CapabilityContribution,
    DemoContribution,
    PluginManifest,
    RobotContribution,
    SceneContribution,
)
from somi.core.extensions.catalog import (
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
from somi.core.extensions.lifecycle import ManagedCapability
from somi.core.extensions.scaffold import scaffold_plugin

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
    "install_plugin",
    "remove_plugin",
    "scaffold_plugin",
    "user_plugins_dir",
    "validate_plugin_dir",
]
