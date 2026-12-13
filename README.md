# Rig Spreadsheet 0.11.1: User Manual

Created by Vanchu Prince. For Blender 5.0 and later. License: GPL-3.0-or-later.

> **Warning: experimental.** Do not use this add-on in serious or production projects. Try it on a copy of your .blend file and keep a backup.

## Install and open

1. Remove any older version. In Preferences > Get Extensions, choose Install from Disk and pick the zip.
2. Restart Blender.
3. In the 3D Viewport press N, open the **RigSheet** tab and click **Open Rig Spreadsheet**.

## Layout

Left: the **Current** value. Middle: groups and channel names (Loc, Rot, Scale and custom) with the **M** (mute) box. Right: one column per frame. Frame numbers run along the top.

## Mouse

| Action | Result |
|---|---|
| Drag sideways on a cell or Current value | Plays the animation: right is forward, left is backward |
| Drag on the frame numbers | Scrubs to that frame |
| Ctrl + drag sideways | Changes values (all selected cells or rows together) |
| Hold Shift during a Ctrl + drag | Fine adjustment |
| Click a cell | Selects it and goes to that frame; a yellow cell keeps the selection |
| Shift + click / drag on frame numbers | Selects whole columns |
| Shift + click / Shift + drag on cells | Adds or removes cells / adds a block |
| Click / Shift + click / Shift + drag on row names | Selects one row / picks rows / selects a range |
| Double-click a frame cell | Edit; the first number typed replaces the value |
| Click a group row | Collapse or expand |
| Shift + click a group row | Selects its rows |
| Click M | Mute or unmute that row |
| Right-click | Opens the menu |
| Wheel / Shift + wheel | Scroll rows / scroll frames |
| X (top right) or Close in the N panel | Closes the sheet |

## Editing several channels together

1. Shift + click the cells or row names.
2. Right-click a highlighted one > **Isolate row(s)**.
3. Type a value and press Enter. It goes to the yellow cells, or with none selected, to all isolated rows at the current frame. Ctrl + drag also changes them together.
4. Right-click > **Show all rows** to go back.

## Marks and highlights

| Mark | Meaning |
|---|---|
| Yellow cell | Selected |
| Blue outline | Object or bone selected in the viewport; brighter for the active one |
| Magenta dot | In-between or stacked keys in that cell |

## Hidden keys

Right-click a cell with a magenta dot > **Hidden keys**. Each key has **Edit** (OK / Cancel) and **Delete key** (Yes / No). Delete key removes the keyframe itself.

## Keyboard (mouse over the sheet)

| Key | Result |
|---|---|
| 0-9, . and - | Start typing a value for the selected cells |
| Enter | Edit the selected cell; while typing, apply and move down |
| Backspace while typing | Erase a character |
| Delete or Backspace (not typing) | Delete keys in selected cells, including ones scrolled out of view |
| Ctrl + C / Ctrl + V | Copy / paste cells |
| Esc | Cancel typing; otherwise close the sheet |
| Ctrl + Z | Blender undo |

## Right-click menu

| Item | Function |
|---|---|
| Show graph editor | Shows the selected curves |
| Change cell colour / row colour | Colour coding, or Reset |
| Mute / Unmute | Stops or restores a row’s animation |
| Isolate row(s) / Show all rows | Only chosen rows show and animate / restore all |
| Copy, Paste, Delete key(s) | Work on selected cells |
| Details and 3D position | Edit the value (OK / Cancel) and view the world position |

## N panel options

| Option | Function |
|---|---|
| Show all values | Fills every visible cell |
| Show all animated objects | Lists every visible animated object |
| Record history | Saves spreadsheet changes |
| Open History Window | All recorded actions, with scrolling |
| Scrub this channel only | Plain drag animates only that row (or the selected rows) |
| Selected bones only | Limits rows to selected bones |
| Isolate selected rows when scrubbing | Only selected rows move while playing |
| Drag mode | Set a common value, or offset each row |
| Drag step per pixel | How fast values change |
| Recent History | Latest 3 actions, up to 5 cells each |

## History

| Button | Function |
|---|---|
| Reset | Restores the previous value or a deleted hidden key (Yes / No) |
| Remove | Deletes the history line only (Yes / No) |
| Clear all | Deletes all history; animation stays (Yes / No) |
| Edit / Delete key | For hidden-key entries only |
| Object header (window) | Click to filter by object |

## Known limits

Changes made outside the spreadsheet are not recorded. Reset of normal cells restores values, not curve handles. History is kept by object and channel name, so renaming or switching actions can affect Reset.


<img width="1919" height="1027" alt="spreadsheetScreenshot 2026-12-13 205150" src="https://github.com/user-attachments/assets/a98ec968-12b4-4c46-957b-e7df9553b5e2" />
