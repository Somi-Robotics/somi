import typer

from somi import __version__

app = typer.Typer(help="Somi Robotics CLI", no_args_is_help=True)


@app.callback()
def main() -> None:
    """Somi Robotics CLI."""


@app.command()
def version() -> None:
    """Print Somi version."""
    typer.echo(f"somi {__version__}")


if __name__ == "__main__":
    app()
