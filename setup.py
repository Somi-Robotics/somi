"""Ship the same declarative resources from source distributions and wheels."""

from pathlib import Path

from setuptools import setup
from setuptools.command.build_py import build_py


class BuildWithResources(build_py):
    def run(self):
        super().run()
        if self.editable_mode:
            return
        target = Path(self.build_lib) / "somi" / "_resources"
        for name in self.get_finalized_command("egg_info").filelist.files:
            path = Path(name)
            if path.parts[0] not in {"plugins", "somi_space_template", "sim"}:
                continue
            if "vendor" in path.parts or path.suffix not in {
                ".py",
                ".yaml",
                ".md",
                ".xml",
                ".json",
                "",
            }:
                continue
            if path.suffix == "" and path.name != ".gitkeep":
                continue
            self.mkpath(str((target / path).parent))
            self.copy_file(str(path), str(target / path))


setup(cmdclass={"build_py": BuildWithResources})
