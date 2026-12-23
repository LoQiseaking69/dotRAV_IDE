# .RAV IDE for SephOS

The SephOS version of .RAV IDE, written entirely in Tulpa on
[tulpa-ui](https://github.com/HermiTech-L3C/tulpa-ui). It runs on the Tulpa kernel's
window system with no Python, Qt or Linux desktop underneath. Open it from the second icon on
the SephOS dock.

![.RAV IDE on SephOS](../docs/screenshots/sephos-ravide.png)

## What it has

| | |
|---|---|
| **Editor** | Tulpa Edit's editor: tabs, undo and redo, find and replace, the command palette, Tulpa highlighting (and a dozen other languages), bracket pairing. |
| **Activity bar** | Explorer, Search, Run and Machines, with the terminal and problems at the bottom. Click the active icon to fold the side bar. |
| **Project search** | Find in files across the project, with match case and an include glob such as `*.rav`. |
| **Run configurations** | The project's own from `ravide.json` (or `hermisim.json`), plus Run, Test, Check, Prove, Verify, Bundle and Graph for the open file. Output streams into the panel. |
| **Problems** | Check, Prove, Verify and Test results become a list of problems, and each opens at its line. |
| **Tulpa terminal** | A live `tulpa repl`. `$ check main.rav` runs a tulpa command, `! cmd` runs a program, and the arrow keys walk the history. |
| **Waveform viewer** | A `.vcd` file opens as waveforms, with zoom, fit, a cursor and bus values in hex. |
| **State machines** | `tulpa graph` of the open file drawn as diagrams, one lane per machine. |

Not yet on SephOS: the MuJoCo co-simulator (a co-sim configuration runs the program on its own), the
language server, Tulpa AI and the firmware VM.

## Keys

`Ctrl+Shift+E` Explorer · `Ctrl+Shift+F` Search · `Ctrl+Shift+R` Run · `Ctrl+Shift+M` Machines ·
`Ctrl+B` side bar · `Ctrl+J` bottom panel · ``Ctrl+` `` terminal · `Ctrl+Shift+U` problems ·
`F5` run the selected configuration · `Ctrl+F5` run this file · `Ctrl+Shift+T` test · `F7` check ·
`Ctrl+Alt+P` prove · `Shift+F5` stop. Every other key is Tulpa Edit's.

## Running it elsewhere

```sh
tulpa pkg install            # tulpa-ui and tulpa-ui-desktop
tulpa main.rav [PROJECT-FOLDER | FILE[:LINE[:COL]]]
tulpa test tests/ide_test.rav
```

With no arguments it opens `~/Documents`. The SephOS apps disk puts it at `/usr/lib/ravide`
(`tools/build-apps-disk.rav` in the Tulpa research kernel).

`src/edit` is Tulpa Edit's editor core. `tulpa tools/sync-edit.rav ../../tulpa-ui` brings it up to
date; the only change it makes is the app name in the window title.
