# Setup

This is the GitHub **profile README** repo: it only shows up if the repo is named exactly
`BhavithParna` and is **public**. Only `README.md` and `assets/` appear on the profile.

## The look

The whole profile is one animated image, `assets/profile.svg`: three pixel-art subjects (a
brain, a quadcopter drone, a brick astronaut) that blow each other apart and rebuild. Every
pixel is a particle with simulated physics; between subjects the swarm passes through a
spiral galaxy, a rubble pile and a DNA helix. 18.9 s seamless loop, about 3,400 particles.

It is rendered by `tools/gen.py` (3D models and the pixel-art renderer live in
`tools/sprites.py`). Re-render after editing (needs `numpy` and `Pillow`):

```bash
cd tools && python3 gen.py && mv profile.svg ../assets/profile.svg
```

## Rules for editing the SVG

- No `<script>`, no filters, no fonts, no external files: GitHub shows it through an `<img>`.
- Motion is SMIL (`<animateMotion>` paths precomputed in Python) plus sprite frames.
- The file is about 2.7 MB. Keep it under 3 MB; fewer particles is the lever.
- Viewers with "reduce motion" switched on get a still brain.
