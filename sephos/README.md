# .RAV IDE for SephOS

The SephOS version of .RAV IDE, written entirely in Tulpa on
[tulpa-ui](https://github.com/HermiTech-L3C/tulpa-ui). It runs on the Tulpa kernel's
window system with no Python, Qt or Linux desktop underneath. Open it from the second icon on
the SephOS dock.

![.RAV IDE on SephOS: Welcome](../docs/screenshots/sephos-welcome.png)

![.RAV IDE on SephOS: Morty open, with the Tulpa AI panel](../docs/screenshots/sephos-editor-ai.png)

## What it has

| | |
|---|---|
| **Welcome** | The .RAV IDE mark, the Tulpa version, the projects in `~/Documents` as cards (one-line rows on a small window), recent files and the main keys. |
| **Menus and palette** | File, Edit, View, Run, Simulator, Tulpa AI and Help, every entry with its key. `Ctrl+Shift+P` searches and runs any command, the same list as the menus. |
| **Tool bar** | The run target, Run and Stop, Test, Verify, Prove, Check, Native, Firmware, Bundle and Diagram. |
| **Editor** | Tulpa Edit's editor: tabs, undo and redo, find and replace, Tulpa highlighting (and a dozen other languages), bracket pairing; breadcrumbs with the symbol under the cursor. |
| **Side bar** | Explorer with an Outline of the file (constants, functions, structs, machines and their states, tests), Search in files, Run targets, Machines. `Ctrl+Shift+O` goes to a symbol. |
| **Run targets** | The project's own from `ravide.json` (or `hermisim.json`), and every kind the original has: run, co-sim, test, check, verify, prove, bundle, graph, native, build, firmware, firmware VM, new project, deploy, link graph and bridge. Output streams into the console, with a filter. |
| **Proofs** | `tulpa prove --json` fills the Proofs panel; refuted contracts become problems that open at their line. |
| **Problems** | Check, Prove, Verify and Test results, each opening at its line. |
| **Tulpa terminal** | A live `tulpa repl`; `Ctrl+Enter` in the editor sends the selection to it. |
| **Tulpa AI** | A chat on the right (`Ctrl+Alt+B`) that talks to the Tulpa AI service, streams the answer in and can attach the open file or the selection. Code blocks have Copy and Insert. Your API key is set with the gear and kept in `~/.config/ravide/tulpa-ai.json`, readable by you only. |
| **Waveforms and diagrams** | A `.vcd` opens as waveforms with zoom and bus values; `tulpa graph` draws each state machine as a graph of its states and transitions. |
| **Inspect** | A compiled program taken apart by Augur, Tulpa's reverse engineering engine (`std/augur`): its functions, each as pseudocode that cites the address of every line (click a line for its bytes), its disassembly and strings. A Tulpa bundle shows the exact `.rav` files inside it; a SephOS kernel image shows the kernel audit (Multiboot2, W^X, post-quantum keys, decode coverage) and opens each function's `.rav` line. Click a binary in the Explorer, or Run > Inspect Binary… (`Ctrl+Alt+I`); Run > Inspect Last Build opens the last bundle. **Ask Tulpa AI** sends the function's pseudocode to the Tulpa AI panel. Needs a Tulpa with `std/augur`. |
| **Layout** | Drag the splitters; the side bar, bottom panel and Tulpa AI panel and their sizes come back next time. View > Reset Layout puts them back. |

Native builds need clang, which SephOS doesn't have yet, so Native and Build say so instead of failing.
**Run (simulator)** runs on [Tulpa-vane](https://github.com/HermiTech-L3C/Tulpa-vane), HermiTech's
own physics and rendering engine: the IDE starts `vane serve` on the project's model (`"model"` in
ravide.json, or a configuration's own `"model"`) and points the program's `cosim::connect()` at it.
It looks for vane in `$VANE`, `/usr/bin/vane` (the SephOS apps disk puts it there), beside `tulpa`,
then in a Tulpa-vane checkout next to this repository.

**3D View** (Simulator > 3D View, `Ctrl+Alt+3`) shows what Tulpa-vane draws: the live simulation
during a simulator run (it opens by itself), or a still of the project's model, or of the open
model `.xml`, otherwise. Drag to orbit, use the wheel to zoom, and Reset view to go back.

**Model Builder** (Simulator > Model Builder, `Ctrl+Alt+M`) puts a robot or scene together part by
part: the world, bodies (shape, size, colour, mass, which body each sits on), joints, actuators,
sensors and cameras, with a live 3D preview from Tulpa-vane beside the form and the model file on
the XML page. **Save model** writes `NAME.xml` and its parts as `NAME.builder.json`, so opening the
model and the builder again brings the parts back; **Simulate** saves it and shows it in the 3D
View. Its **Tulpa AI** page is the one place Tulpa AI designs models: describe the robot, and the
design arrives as parts here for you to check, change and save (Undo design puts the old parts
back). Tulpa-vane itself never calls Tulpa AI.

![The Model Builder on SephOS](../docs/screenshots/sephos-model-builder.png)

Still to come on SephOS: the
language server, packages, telemetry and network views, and Tulpa AI agent modes.

## Keys

`Ctrl+Shift+P` commands · `Ctrl+P` go to file · `Ctrl+Shift+O` go to symbol ·
`Ctrl+Shift+E` Explorer · `Ctrl+Shift+F` Search · `Ctrl+Shift+R` Run · `Ctrl+Shift+M` Machines ·
`Ctrl+B` side bar · `Ctrl+J` bottom panel · ``Ctrl+` `` terminal · `Ctrl+Shift+U` problems ·
`Ctrl+Alt+B` Tulpa AI · `Ctrl+Shift+L` ask Tulpa AI about the selection ·
`F5` run the selected target · `Ctrl+F5` run this file · `Ctrl+Shift+T` test · `F7` check ·
`Ctrl+Alt+P` prove · `Ctrl+Alt+I` inspect a binary · `Shift+F5` stop. Every other key is Tulpa Edit's.

## Running it elsewhere

```sh
tulpa pkg install            # tulpa-ui and tulpa-ui-desktop
tulpa main.rav [PROJECT-FOLDER | FILE[:LINE[:COL]]]
tulpa test tests/
```

With no arguments it opens `~/Documents`. The SephOS apps disk puts it at `/usr/lib/ravide`
(`tools/build-apps-disk.rav` in the Tulpa research kernel).

`src/edit` is Tulpa Edit's editor core. `tulpa tools/sync-edit.rav ../../tulpa-ui` brings it up to
date; it changes only the app name in the window title and adds the `ravcmd` overlay kind the
pickers use.
