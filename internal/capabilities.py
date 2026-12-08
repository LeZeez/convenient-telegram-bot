import os
from pathlib import Path
import requests
from dotenv import load_dotenv
from pydantic_ai.capabilities import WebSearch, WebFetch, LocalWorkspace
from pydantic_ai_harness import FileSystem, Shell, BubblewrappedWorkspace
from internal.config import Config, STARTUP_CONFIG, WORKSPACE
load_dotenv()
SEARXNG_URL = os.getenv("SEARXNG_URL")
EXA_API_KEY = os.getenv("EXA_API_KEY")
YOU_API_KEY = os.getenv("YOU_API_KEY")

# importing these gives error if not installed
if EXA_API_KEY:
    from pydantic_ai_harness import ExaSearch
if YOU_API_KEY:
    from pydantic_ai_harness import YouSearch

# where Linux keeps programs and libraries, not every system has all of them
SYSTEM_DIRS = ["/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32", "/etc"]

def system_mounts() -> list[str]:
    """Show the system's programs and libraries to the sandbox, in your machine's own layout."""
    args = []
    for path in SYSTEM_DIRS:
        if Path(path).is_symlink():          # e.g. /bin -> usr/bin on newer distros
            args += ["--symlink", os.readlink(path), path]
        elif Path(path).is_dir():            # a real folder on older distros
            args += ["--ro-bind", path, path]
        # missing (e.g. no /lib32): skip it
    return args

def get_caps(config: Config):
    """The capabilities switched on in config.yaml's tools: section."""
    tools = config.tools
    capabilities = []

    # WORKSPACE: where shell commands and file tools run, so either one needs it
    if tools.shell or tools.filesystem:
        capabilities.append(
            BubblewrappedWorkspace(
                LocalWorkspace(WORKSPACE),                 # commands start in workspace/
                bwrap_args=[
                    "--tmpfs", "/",                        # start from nothing
                    *system_mounts(),                      # programs, libraries, /etc (etc and /etc so funny haha)
                    "--proc", "/proc",
                    "--dev", "/dev",
                    "--tmpfs", "/tmp",
                    "--bind", str(WORKSPACE), str(WORKSPACE),
                ],
            )
        )

    # SHELL
    if tools.shell:
        capabilities.append(Shell(denied_commands=STARTUP_CONFIG.shell.denied_commands))

    # SEARCH
    if tools.web_search:
        if SEARXNG_URL:
            capabilities.append(WebSearch(local=search_searxng))
        elif EXA_API_KEY:
            capabilities.append(WebSearch(local=ExaSearch(api_key=EXA_API_KEY).get_toolset()))
        elif YOU_API_KEY:
            capabilities.append(WebSearch(local=YouSearch(api_key=YOU_API_KEY).get_toolset()))
        else:
            capabilities.append(WebSearch(local="duckduckgo"))

    # FETCH
    if tools.web_fetch:
        capabilities.append(WebFetch(local=True))

    # FILESYSTEM
    if tools.filesystem:
        capabilities.append(
            FileSystem(
                root_dir=WORKSPACE,
                tools=["read_file", "write_file", "edit_file", "list_directory", "create_directory"],
                content_hashes=False,
                ))

    return capabilities


def search_searxng(query: str, limit: int = 10) -> dict:
    """Web-search the internet using SearXNG"""
    try:
        resp = requests.get(
            f"{SEARXNG_URL.rstrip('/')}/search",
            params={"q": query, "format": "json"},
            headers={"Accept": "application/json"},
            timeout=STARTUP_CONFIG.timeouts.web_search,
        )
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:
        return {"error": f"Search failed: {e}"}

    results = [
        {"title": r.get("title"), "url": r.get("url"), "content": r.get("content")}
        for r in data.get("results", [])[:limit]
    ]
    return {"query": query, "answers": data.get("answers", []), "results": results}
