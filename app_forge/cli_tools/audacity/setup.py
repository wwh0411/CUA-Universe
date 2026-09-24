#!/usr/bin/env python3
"""setup.py for cli-anything-audacity-live.

A thin CLI that drives a LIVE Audacity GUI through its mod-script-pipe
scripting interface. Requires Audacity running with mod-script-pipe enabled.
"""

from setuptools import setup, find_packages

setup(
    name="cli-anything-audacity-live",
    version="1.0.0",
    description="CLI that drives a live Audacity GUI via mod-script-pipe (real-time, zero sync lag)",
    packages=find_packages(include=["cli_anything_audacity_live", "cli_anything_audacity_live.*"]),
    python_requires=">=3.8",
    install_requires=[
        "click>=8.0.0",
    ],
    entry_points={
        "console_scripts": [
            "cli-anything-audacity-live=cli_anything_audacity_live.cli:main",
        ],
    },
    zip_safe=False,
)
