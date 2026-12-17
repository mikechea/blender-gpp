# Blender runs as the headless bpy module

The Blender server imports `bpy` from pip in a Python 3.13 venv (bpy 5.3) instead of driving a running Blender app over a socket add-on. This drops a process boundary and runs anywhere Python does, at the cost of no live viewport. The Blender app is installed only as a viewer for exported files. This pins the venv to whatever Python version the `bpy` wheel requires.
