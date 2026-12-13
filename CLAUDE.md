# Art Matrix plugins

Plugins for a Pimoroni Art Matrix (128×128 LED panel, RP2350B, 8 MB PSRAM, MicroPython) at `http://artmatrix.local`, behind an opal acrylic diffuser.

## How plugins get onto the board

- Push to `main`. The `repo_sync` plugin on the board checks this repo every 120 s, downloads new or changed files (by git blob sha) and restarts the board. Its settings page shows the last check and has a "Check now" button.
- A plugin is any top-level folder with an `__init__.py`. Folder names: lowercase, digits, `_`. `__pycache__` and dot-folders are skipped (and `.gitignore` excludes `__pycache__`).
- New plugins arrive switched off; the owner turns them on at artmatrix.local. Removing a folder here does not delete it from the board.
- `repo_sync` stays switched on but removes itself from the slideshow through firmware internals (`__main__.loaded`, `__main__.pick_rotation()`). A firmware update could break that.
- Sync state on the board: `/repo-sync.json`. Polls use unauthenticated GitHub API calls (60/hour per home IP), so keep the interval at 90 s or more.
- `plugin_uploader` (Wi-Fi upload page) was removed on purpose. Don't bring it back.

## Plugin API

- Firmware docs: https://github.com/pimoroni/artmatrix/tree/main/docs (plugins.md, builtins.md, modules.md). Drawing API: https://badgewa.re/docs/api/image.md
- Files: `__init__.py`, `package.json` (name, description ≤60 chars, author, category, requires_internet), optional `config.html` + `plugin_config(...)` for settings, optional `thumbnail.png`.
- Top level runs once on import; `update()` is called every frame and draws into `screen` (never keep `screen` in a variable). Don't call `display.update()`.
- The firmware doesn't cap the frame rate: a frame takes as long as `update()`.

## Performance rules (measured on the board)

- A garbage collection sweeps the whole heap and freezes the display for ~70 ms. The firmware sets `gc.threshold(1 MB)`. Aim for 0 bytes allocated per frame; collect only during a fade to black.
- Assigning a colour to `screen.pen` allocates a brush (32 B) every time. Make brushes once at import (`screen.pen = color.rgb(...); b = screen.pen`) and assign those.
- Floats don't allocate on this build. Lists, tuples, dicts, closures, generators, f-strings and `color.rgb()` do.
- Use `array("f", [0.0] * n)` for state, plain loops, and `@micropython.native` for hot math. Give physics a per-frame time budget (`time.ticks_us`) rather than a step count.
- Antialiasing off: the diffuser blurs edges anyway.
- Shapes drawn with antialiasing off snap to whole pixels, and that shows through the diffuser as jumpy motion. For things that move slowly, draw into `memoryview(screen)` from a `@micropython.viper` function at 1/16 px with soft edges (see `chaotic_triple.draw_stars`, or Pimoroni's `cells`). Pixels are `0xff000000 | b << 16 | g << 8 | r`.
- Make the `memoryview(screen)` once and only remake it if `screen` changes: it allocates.
- Overlapping glows add (clamped at 255): light adds, and so does the diffuser.
- `chaotic_triple` is the reference: 0 B a frame, live timings on its settings page. Its physics takes one force pass per step, which also gives the step size.

## Working on the board directly (USB)

- Connect the PROGRAM USB-C port and use Thonny with "MicroPython (RP2040) • COM6". Connecting interrupts the firmware; `machine.reset()` afterwards, then switch Thonny back to local Python.
- After the interrupt, the firmware's globals are in the REPL (`loaded`, `modules`, `config`, `save_config()`, plugin modules in `sys.modules['/lib/plugins/<name>']`).
- In Thonny's shell, paste a command without a trailing newline and then press Enter as a real key.
- Write files with an explicit `close()`. An unclosed file stays empty until GC.
- Values set on `builtins` at runtime are found by bare name, not by `getattr(builtins, ...)`.
- Don't print `/config.py`: it holds the Wi-Fi password.
- Benchmark: time 100+ `update()` calls with `time.ticks_us`, and compare `gc.mem_alloc()` before and after.

## Claude's tools

- Claude's built-in browser asks for approval on every load of artmatrix.local, and loads failed. Use GitHub (preferred) or Thonny over USB instead.
