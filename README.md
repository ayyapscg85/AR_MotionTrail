# AR_MotionTrail

A fast, interactive motion trail for Autodesk Maya. It draws Maya's native motion trail, but keeps it live while you animate, and lets you shift the tracked point with a simple locator, which is handy for reading rotation arcs.

<!-- Add a screenshot or GIF here: docs/preview.gif -->

## Features

- Live trails for one or many objects, updated as you move, rotate, key or edit curves
- Evaluates in small batches, so Maya stays responsive while the trail fills in
- **Offset Locator**: a translate-only locator that rides on the tracked object, so you can trail any point relative to it
- Trails are unselectable and locked, so drag-selecting your rig never picks them up
- Per-object trail colour, draw styles (Alternating Stripes, Solid Line, Past / Future), fade presets
- Key ticks and frame numbers, each switched on and off independently
- Custom start and end frame range
- View the trail relative to a camera
- Turns on **Show > Motion Trails** in your active viewport, and turns it off again when the window closes
- Keeps your selection, current tool and viewport focus while you work

## Requirements

- Autodesk Maya 2022 or later (Python 3)
- Developed and tested on Maya 2022. Later versions should work but have not been tested

## Installation

### Drag and drop (recommended)

1. Download the latest release zip and unzip it.
2. Open the shelf tab where you want the button.
3. Drag `AR_MotionTrail_install.py` into a Maya viewport.

The installer copies `AR_MotionTrail.py` into your Maya scripts folder, creates a shelf icon, adds an **AR_MotionTrail** shelf button and launches the tool.

### Manual

1. Copy `AR_MotionTrail.py` into your Maya `scripts` folder.
2. In the Script Editor (Python tab), run:

```python
import AR_MotionTrail
AR_MotionTrail.launch()
```

## Usage

1. Select one or more objects (controls, joints, locators).
2. Launch **AR_MotionTrail**. If something is selected, the trail starts straight away.
3. Scrub, move, rotate or key. With **Auto-Update** on, the trail follows your changes.

Closing the window removes the trails from the scene.

### Window reference

**Tracking & Evaluation**

| Control | What it does |
| --- | --- |
| Trail ON | Turns trails on or off |
| Only Selected | Tracks just the current selection |
| + Add / - Remove | Adds to, or removes from, the tracked objects |
| Clear All | Removes every trail |
| Auto-Update | Rebuilds the trail when animation changes |
| Force Refresh | Rebuilds now (when Auto-Update is off) |
| Custom Range | Uses your own start and end frames instead of the playback range |

**Trail Style & Markers** (collapsed by default)

| Control | What it does |
| --- | --- |
| Draw Style | Alternating Stripes, Solid Line, or Past / Future |
| Selected Color / Auto | Sets or resets the colour of the selected tracked objects |
| Fade | Frames shown either side of the current frame (`all`, a preset, or custom 0-100) |
| Frame Nums | Shows frame numbers along the trail |
| Key Ticks, Size, Tick Col | Shows markers at keyframes, and sets their size and colour |
| Offset Locator | Shows the offset locator (see below) |
| Reset Offset | Puts the locator back at the object's pivot |

**Camera Space & Outliner** (collapsed by default)

| Control | What it does |
| --- | --- |
| Space | Draws the trail relative to `world` or a chosen camera |
| Show in Outliner | Shows the trail nodes in the Outliner |

### Offset Locator

Rotating a control does not move its pivot, so the trail stays flat. To see the rotation, tick **Offset Locator**. A locator appears at the object's pivot. Move it, and the trail follows that point instead. The locator is translate-only and moves with the object.

Tip: to trail a point on a mesh, track the nearest driving control or joint and move the locator onto that spot. This is much faster than tracking a mesh vertex, because Maya does not have to evaluate the deformed mesh for every frame.

## Performance notes

- Most of the cost is Maya evaluating your rig at each frame. A shorter **Custom Range** helps on heavy scenes.
- Tracking mesh vertices (this uses Maya's Rivet) is slow on rig meshes. Prefer the Offset Locator.
- The Script Editor prints how long each update took.

## Known limitations

- On an animated object, a move or rotate **without a key** only changes the trail at the current frame. Turn on Auto Key or press **S** to reshape the arc.
- Vertex tracking can drop an existing vertex trail when you use **+ Add** or **Only Selected** while a trail is already on.
- Only keys on the tracked object itself are shown as ticks.
- Not tested on Maya versions other than 2022.

## Uninstall

1. Delete the **AR_MotionTrail** shelf button.
2. Delete `AR_MotionTrail.py` from your Maya `scripts` folder, and `AR_MotionTrail.png` from your Maya `prefs/icons` folder.

## Contributing

Issues and pull requests are welcome. When reporting a bug, please include your Maya version, what you had selected, and any Script Editor error.

## License

MIT. See [LICENSE](LICENSE).
