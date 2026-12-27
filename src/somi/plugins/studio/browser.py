"""Best-effort desktop launch, independent of the Studio server loop."""

import os
import platform
import shutil
import subprocess
import sys
import webbrowser


def open_browser(url: str) -> None:
    """Launch the server-generated loopback URL without echoing it in errors."""
    try:
        if sys.platform == "linux" and not os.environ.get("BROWSER"):
            if os.environ.get("WSL_DISTRO_NAME") or "microsoft" in platform.release().lower():
                commands = [("wslview",), ("rundll32.exe", "url.dll,FileProtocolHandler")]
            else:
                commands = [("xdg-open",)]
            for name, *args in commands:
                path = shutil.which(name)
                if not path:
                    continue
                try:
                    result = subprocess.run(
                        [path, *args, url],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=8,
                        check=False,
                    )
                except OSError:
                    continue
                if result.returncode == 0:
                    return
        elif webbrowser.open(url):
            return
    except (OSError, subprocess.TimeoutExpired, webbrowser.Error):
        pass
    print("未能确认浏览器已打开，请手动打开上方完整链接。", flush=True)
