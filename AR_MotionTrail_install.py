"""Drag this file into a Maya viewport to install AR_MotionTrail.
Keep it in the same folder as AR_MotionTrail.py.
"""
import os
import shutil
import struct
import sys
import zlib

import maya.cmds as cmds
import maya.mel as mel

TOOL = "AR_MotionTrail"


def _write_icon(path):
    """32x32 PNG: dark tile, cyan arc, three yellow keys."""
    size = 32
    pixels = [[(36, 40, 48, 255)] * size for _ in range(size)]

    def dot(x, y, radius, color):
        for oy in range(-radius, radius + 1):
            for ox in range(-radius, radius + 1):
                if abs(ox) + abs(oy) <= radius:
                    pixels[y + oy][x + ox] = color

    arc = []
    for step in range(80):
        t = step / 79.0
        arc.append((int(round(5 + t * 22)), int(round(24 - 64 * t * (1 - t) * 0.9))))
    for x, y in arc:
        dot(x, y, 1, (40, 215, 255, 255))
    for i in (0, 40, 79):
        dot(arc[i][0], arc[i][1], 3, (255, 235, 50, 255))

    raw = b"".join(b"\x00" + bytes(v for px in row for v in px) for row in pixels)

    def chunk(tag, data):
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", crc)

    header = struct.pack("!IIBBBBB", size, size, 8, 6, 0, 0, 0)
    with open(path, "wb") as handle:
        handle.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
                     + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def onMayaDroppedPythonFile(*_):
    source = os.path.join(os.path.dirname(os.path.abspath(__file__)), TOOL + ".py")
    if not os.path.isfile(source):
        cmds.confirmDialog(
            title=TOOL, button=["OK"],
            message="Unzip the package first, and keep AR_MotionTrail.py next to this installer.",
        )
        return

    scripts_dir = os.path.normpath(cmds.internalVar(userScriptDir=True))
    icons_dir = os.path.normpath(cmds.internalVar(userBitmapsDir=True))
    for folder in (scripts_dir, icons_dir):
        os.makedirs(folder, exist_ok=True)

    target = os.path.join(scripts_dir, TOOL + ".py")
    if os.path.normcase(source) != os.path.normcase(target):
        shutil.copyfile(source, target)

    icon = os.path.join(icons_dir, TOOL + ".png")
    if not os.path.isfile(icon):
        _write_icon(icon)

    shelf = cmds.tabLayout(mel.eval("$tmp=$gShelfTopLevel"), query=True, selectTab=True)
    for button in cmds.shelfLayout(shelf, query=True, childArray=True) or []:
        if cmds.shelfButton(button, exists=True):
            if cmds.shelfButton(button, query=True, label=True) in (TOOL, "FastTrail"):
                cmds.deleteUI(button)

    command = (
        "import sys\n"
        f"if {scripts_dir!r} not in sys.path:\n"
        f"    sys.path.insert(0, {scripts_dir!r})\n"
        f"import {TOOL}\n"
        f"{TOOL}.launch()"
    )
    cmds.shelfButton(
        parent=shelf, label=TOOL, annotation=TOOL,
        image1=icon.replace("\\", "/"), command=command, sourceType="python",
    )

    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import importlib
    module = importlib.import_module(TOOL)
    importlib.reload(module).launch()
