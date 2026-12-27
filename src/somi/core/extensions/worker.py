"""One-shot Linux worker for trusted stateless capabilities. No host service handles."""

import json
import sys
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any, NoReturn


def unavailable(*args: object, **kwargs: object) -> NoReturn:
    raise PermissionError("No host permissions in stateless worker")


def main() -> None:
    import resource

    for key, limit in [
        (resource.RLIMIT_CPU, 3),
        (resource.RLIMIT_AS, 1024**3),
        (resource.RLIMIT_FSIZE, 1024**2),
        (resource.RLIMIT_NOFILE, 64),
        (resource.RLIMIT_CORE, 0),
    ]:
        _, hard = resource.getrlimit(key)
        ceiling = limit if hard == resource.RLIM_INFINITY else min(limit, hard)
        resource.setrlimit(key, (ceiling, ceiling))
    with redirect_stdout(sys.stderr):
        request = json.load(sys.stdin)
        if sys.argv[1:] == ["isolated"]:
            import runpy
            from types import SimpleNamespace

            resource.setrlimit(resource.RLIMIT_NPROC, (0, 0))
            factory = runpy.run_path("/plugin.py")[request["entrypoint"].split(":")[1]]
            context: Any = SimpleNamespace(
                observe=unavailable, read_audit=unavailable, propose=unavailable
            )
        else:
            sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
            from somi.core.extensions.loader import load_entrypoint
            from somi.core.extensions.permissions import CapabilityContext

            factory = load_entrypoint(
                Path(request["root"]), request["plugin"], request["entrypoint"]
            )
            context = CapabilityContext(unavailable, unavailable, unavailable)
        handlers = factory(context=context)
        if (
            not isinstance(handlers, dict)
            or sorted(handlers) != request["tools"]
            or not all(map(callable, handlers.values()))
        ):
            raise ValueError("Expected stateless capability handlers")
        result = handlers[request["name"]](request["args"])
        if not isinstance(result, dict):
            raise ValueError("Expected object result")
        encoded = json.dumps(result, allow_nan=False)
    print(encoded)


if __name__ == "__main__":
    main()
