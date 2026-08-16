"""
Docksmith CLI implementation using Click.
"""

import click
import sys
from pathlib import Path

from docksmith import __version__
from docksmith.state import (
    ensure_state_dirs,
    list_images,
    remove_image,
    image_exists,
    load_image_manifest,
)


@click.group()
@click.version_option(version=__version__)
def cli():
    """Docksmith - A simplified Docker-like build and runtime system."""
    ensure_state_dirs()


@cli.command()
@click.argument("context", type=click.Path(exists=True))
@click.option("-t", "--tag", required=True, help="Image name and tag (name:tag)")
@click.option("--no-cache", is_flag=True, help="Skip cache lookups and writes")
def build(context: str, tag: str, no_cache: bool):
    """Build an image from a Docksmithfile."""
    context_path = Path(context).resolve()
    docksmithfile = context_path / "Docksmithfile"

    if not docksmithfile.exists():
        click.echo(f"Error: Docksmithfile not found in {context}", err=True)
        sys.exit(1)

    if ":" not in tag:
        tag = f"{tag}:latest"

    name, tag_val = tag.rsplit(":", 1)

    from docksmith.builder import Builder

    try:
        builder = Builder(context_path, name, tag_val, no_cache=no_cache)
        builder.build()
    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)


@cli.command("images")
def list_images_cmd():
    """List all images in the local store."""
    images = list_images()

    if not images:
        click.echo("No images found.")
        return

    header = f"{'NAME':<20} {'TAG':<15} {'ID':<15} {'CREATED':<25}"
    click.echo(header)
    click.echo("-" * 75)

    for img in images:
        name = img.get("name", "unknown")
        tag = img.get("tag", "latest")
        digest = img.get("digest", "")
        image_id = digest.replace("sha256:", "")[:12] if digest else "N/A"
        created = img.get("created", "N/A")
        click.echo(f"{name:<20} {tag:<15} {image_id:<15} {created:<25}")


@cli.command("rmi")
@click.argument("image", required=True)
def rmi_cmd(image: str):
    """Remove an image from the local store."""
    if ":" not in image:
        image = f"{image}:latest"

    name, tag = image.rsplit(":", 1)

    if not image_exists(name, tag):
        click.echo(f"Error: Image {name}:{tag} not found", err=True)
        sys.exit(1)

    if remove_image(name, tag):
        click.echo(f"Removed {name}:{tag}")
    else:
        click.echo(f"Error: Failed to remove {name}:{tag}", err=True)
        sys.exit(1)


@cli.command("run")
@click.argument("image", required=True)
@click.argument("cmd", required=False)
@click.option("-e", "--env", multiple=True, help="Environment variables (KEY=VALUE)")
def run_cmd(image: str, cmd: str, env: tuple):
    """Run a container from an image."""
    if ":" not in image:
        image = f"{image}:latest"

    name, tag = image.rsplit(":", 1)

    if not image_exists(name, tag):
        click.echo(f"Error: Image {name}:{tag} not found", err=True)
        sys.exit(1)

    manifest = load_image_manifest(name, tag)

    env_overrides = {}
    for e in env:
        if "=" in e:
            key, val = e.split("=", 1)
            env_overrides[key] = val

    from docksmith.runtime import Container

    try:
        container = Container(manifest)
        exit_code = container.run(cmd, env_overrides)
        sys.exit(exit_code)
    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)


def main():
    cli()


if __name__ == "__main__":
    main()
