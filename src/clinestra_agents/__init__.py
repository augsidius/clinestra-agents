"""AI agents for Clinestra: levels, skills, tools, approvals and your own model keys, on top of the ``clinestra`` SDK.

    from clinestra import Harness
    from clinestra_agents import create_app
    app = create_app(Harness(), auth=my_auth)      # or attach(app, harness, auth) on an app you already have
"""
from ._version import __version__
from .app import attach, create_app

__all__ = ["__version__", "attach", "create_app"]
