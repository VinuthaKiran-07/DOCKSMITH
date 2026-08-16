"""
Docksmith build engine.
"""

from pathlib import Path


class Builder:
    def __init__(self, context: Path, name: str, tag: str, no_cache: bool = False):
        self.context = context
        self.name = name
        self.tag = tag
        self.no_cache = no_cache

    def build(self) -> dict:
        from docksmith.parser import parse_docksmithfile
        from docksmith.image import ImageBuilder

        docksmithfile = self.context / "Docksmithfile"
        with open(docksmithfile, "r") as f:
            instructions = parse_docksmithfile(f.read())

        image_builder = ImageBuilder(
            context=self.context,
            name=self.name,
            tag=self.tag,
            no_cache=self.no_cache,
        )

        return image_builder.build(instructions)
