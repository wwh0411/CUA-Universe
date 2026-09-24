# CLI Tool Inventory

## Included implementation packages

| Application | Source in this repository | Original recovery source |
|---|---|---|
| Audacity | cli_tools/audacity | OSWorld/cache/cli-anything-audacity-live.tar.gz |
| Blender | cli_tools/blender/blender_native.py | task_weave/synthesis/cli_tools/blender_native.py |
| GIMP | cli_tools/gimp | OSWorld/cache/cli-anything-gimp.tar.gz |
| Godot | cli_tools/godot | OSWorld/cache/cli-anything-godot.tar.gz |
| Kdenlive | cli_tools/kdenlive | OSWorld/cache/cli-anything-kdenlive.tar.gz |
| LibreOffice Writer/Calc/Impress | cli_tools/libreoffice | OSWorld/cache/cli-anything-libreoffice.tar.gz |
| OBS Studio | cli_tools/obs-studio | OSWorld/cache/cli-anything-obs-studio.tar.gz |
| QGIS | cli_tools/qgis | OSWorld/cache/cli-anything-qgis.tar.gz |
| Zotero | cli_tools/zotero | OSWorld/cache/cli-anything-zotero.tar.gz |

## Definition/native-command-only applications

The tool registry also contains definitions for Browser/Chrome, draw.io, Thunderbird, VLC, and VS Code. These applications use native commands, application APIs, or external runtime integrations and do not currently have a recovered standalone CLI-Anything package in the working tree.

## Release checks still required

Before publishing each implementation package:

1. verify its license and upstream attribution;
2. remove machine-specific paths and credentials;
3. confirm installation in a clean environment;
4. run its smoke tests against the matching application image;
5. verify that its definitions match the commands injected into execute_cli.
