# SPDX-FileCopyrightText: 2026 Vanchu Prince
# SPDX-License-Identifier: GPL-3.0-or-later
"""Rig Spreadsheet 0.11.1 - created by Vanchu Prince - spreadsheet view of animated rig controls (Blender 5.x extension).

Open: 3D Viewport > Sidebar (N) > RigSheet > Open Rig Spreadsheet.
Rows = animated channels of the active object (Object > Bone > Location/Rotation/Scale/Custom).
 * Click a row name to select it. Shift+click picks more rows, Shift+drag selects a range.
 * Plain drag on cells or the Current column plays: right = forward, left = backward.
 * Ctrl+drag changes values (all selected cells or rows together). Shift during the drag = fine.
 * Shift+click adds/removes cells, Shift+drag selects a block.
 * N panel: Show all animated objects, Animation History window (scroll, reset with Yes/No).
 * Type a number + Enter to key it. Ctrl+C / Ctrl+V / Delete. Double-click edits a cell.
 * Right-click: graph editor, cell/row colours, mute/unmute, isolate (several rows), copy/paste, details.
 * Mouse wheel scrolls rows, Shift+wheel scrolls frames. Esc or X closes. Ctrl+Z uses Blender undo.
Written for the slotted-action API of Blender 5.x. Not tested inside Blender.
"""
import re
import json
import math
import time
import bpy
import bpy.utils.previews
import gpu
import blf
from gpu_extras.batch import batch_for_shader
from bpy.app.handlers import persistent
from bpy.props import StringProperty, IntProperty, FloatProperty, BoolProperty, EnumProperty

ROW_H, CW, CVW, NMW, HEAD, VROWS = 24, 46, 72, 210, 44, 9
FX = CVW + NMW
BONE_RE = re.compile(r'^pose\.bones\["(.+?)"\]\.?(.*)$')
COLORS = {"Red": (.78, .25, .25, 1), "Orange": (.9, .58, .2, 1), "Yellow": (.88, .78, .25, 1),
          "Green": (.25, .65, .3, 1), "Teal": (.2, .65, .65, 1), "Blue": (.25, .42, .82, 1),
          "Purple": (.55, .32, .82, 1), "Pink": (.84, .32, .6, 1), "Grey": (.5, .5, .52, 1)}
AXC = [(.42, .2, .2, 1), (.2, .4, .22, 1), (.2, .27, .5, 1), (.34, .34, .38, 1)]
CUSTOM = (.36, .27, .2, 1)
BG = (.11, .11, .13, .96); HDR = (.2, .2, .24, 1); LBL = (.18, .18, .21, 1); GRP = (.42, .29, .08, 1)
CURC = (.04, .04, .05, 1); SELBG = (.88, .65, .15, 1); WHITE = (.93, .93, .95, 1); DARK = (.05, .05, .05, 1)
GREY = (.55, .55, .58, 1); CVC = (.16, .17, .23, 1)

STATE = {"on": False, "close": False, "area": None, "sel": set(), "top": 0, "left": 1, "collapsed": set(),
         "iso": set(), "iso_m": set(), "open": set(), "error": "", "scr_m": set(), "scrub": False, "cs": None, "blk": False,
         "edit": None, "drag": None, "sdrag": None, "pick": set(), "pdrag": None, "vdrag": None, "play": None, "ctx": None, "clip": None, "hover": -1, "handle": None, "last": 0}


# ---------------------------------------------------------------- data
def action_fcurves(ad):
    act, slot = ad.action, ad.action_slot
    out = []
    if act is None or slot is None:
        return out
    for layer in act.layers:
        for strip in layer.strips:
            if strip.type != 'KEYFRAME':
                continue
            try:
                bag = strip.channelbag(slot)
                bags = [bag] if bag else []
            except Exception:
                bags = [b for b in strip.channelbags if b.slot == slot]
            for b in bags:
                out += list(b.fcurves)
    return out


def key_of(fc):
    return (fc.data_path, fc.array_index)


def skey(k):
    return "%s|%d" % (k[1], k[2])


def curves(ob):
    ad = ob.animation_data if ob else None
    return action_fcurves(ad) if ad and ad.action else []


def find_fc(k):
    for fc in curves(bpy.data.objects.get(k[0])):
        if key_of(fc) == (k[1], k[2]):
            return fc
    return None


def parse(fc):
    m = BONE_RE.match(fc.data_path)
    bone = m.group(1) if m else None
    prop = m.group(2) if m else fc.data_path
    i = fc.array_index
    if prop.startswith("location"):
        grp, sh, axes = "Location", "Loc", "XYZ"
    elif prop.startswith("rotation_quaternion") or prop.startswith("rotation_axis_angle"):
        grp, sh, axes = "Rotation", "Rot", "WXYZ"
    elif prop.startswith("rotation"):
        grp, sh, axes = "Rotation", "Rot", "XYZ"
    elif prop.startswith("scale"):
        grp, sh, axes = "Scale", "Scl", "XYZ"
    else:
        name = prop.strip('[]"\'') if prop.startswith("[") else prop
        return bone, "Custom" if prop.startswith("[") else "Other", name + ("" if i < 1 else "[%d]" % i), None
    letter = axes[i] if 0 <= i < len(axes) else str(i)
    ax = (i - 1 if i > 0 else 3) if axes == "WXYZ" else (i if i < 3 else 3)
    return bone, grp, "%s %s" % (sh, letter), ax


def build_rows(context):
    scene = context.scene
    if scene.rigsheet_all_objects:
        obs = [o for o in context.view_layer.objects if o.visible_get() and curves(o)]
    else:
        ob = context.active_object
        obs = [ob] if ob and curves(ob) else []
    rows, fcmap = [], {}
    for ob in obs:
        fcs = curves(ob)
        fcmap.update({(ob.name,) + key_of(f): f for f in fcs})
        shown = fcs
        if scene.rigsheet_only_selected and not scene.rigsheet_all_objects and ob.type == 'ARMATURE':
            try:
                names = {b.name for b in ob.pose.bones if b.select}
                shown = [f for f in fcs if BONE_RE.match(f.data_path) and BONE_RE.match(f.data_path).group(1) in names]
            except Exception:
                pass
        tree = {}
        for fc in shown:
            bone, grp, label, ax = parse(fc)
            tree.setdefault(bone, {}).setdefault(grp, []).append((fc, label, ax))
        oid = "o:%s" % ob.name
        rows.append({"kind": "g", "id": oid, "anc": [], "depth": 0, "label": ob.name, "key": None})
        for bone, groups in tree.items():
            bid = "%s/b:%s" % (oid, bone)
            rows.append({"kind": "g", "id": bid, "anc": [oid], "depth": 1, "label": bone or "Object", "key": None})
            for grp, items in groups.items():
                gid = bid + "/" + grp
                rows.append({"kind": "g", "id": gid, "anc": [oid, bid], "depth": 2, "label": grp, "key": None})
                for fc, label, ax in items:
                    k = (ob.name,) + key_of(fc)
                    rows.append({"kind": "r", "id": "%s|%s|%d" % k, "anc": [oid, bid, gid], "depth": 3,
                                 "label": label, "key": k, "fc": fc, "ax": ax})
    for r in rows:
        if r["kind"] == "g":
            r["kids"] = [x["key"] for x in rows if x["kind"] == "r" and r["id"] in x["anc"]]
    vis = []
    for r in rows:
        if any(a in STATE["collapsed"] for a in r["anc"]):
            continue
        if STATE["iso"]:
            if r["kind"] == "r" and r["key"] not in STATE["iso"]:
                continue
            if r["kind"] == "g" and not (set(r["kids"]) & STATE["iso"]):
                continue
        vis.append(r)
    return vis, fcmap


def load_cols(ob):
    try:
        d = json.loads(ob.get("rigsheet_colors", "{}"))
    except Exception:
        d = {}
    d.setdefault("rows", {})
    d.setdefault("cells", {})
    return d


def save_cols(ob, d):
    ob["rigsheet_colors"] = json.dumps(d)


def get_key(fc, f):
    for kp in fc.keyframe_points:
        if abs(kp.co[0] - f) < 0.01:
            return kp
    return None


def set_key(fc, f, v):
    fc.keyframe_points.insert(f, v)
    fc.update()


def del_key(fc, f):
    kp = get_key(fc, f)
    if kp:
        fc.keyframe_points.remove(kp)
        fc.update()


def key_value(k, f):
    fc = find_fc(k)
    kp = get_key(fc, f) if fc else None
    return kp.co[1] if kp else None


def load_history(scene):
    try:
        return json.loads(scene.get("rigsheet_history", "[]"))
    except Exception:
        return []


def log_history(what, before):
    if not bpy.context.scene.rigsheet_record:
        return
    try:
        write_history(what, before)
        STATE["error"] = ""
    except Exception as ex:
        STATE["error"] = "History not saved: %s" % ex
        print("Rig Spreadsheet:", STATE["error"])


def write_history(what, before):
    """before: {((object, data_path, index), frame): old key value or None}"""
    changes = []
    for (k, f), old in before.items():
        new = key_value(k, f)
        if old != new:
            changes.append([k[0], k[1], k[2], f, old, new])
    if not changes:
        return
    scene = bpy.context.scene
    h = load_history(scene)
    h.append({"id": max([e["id"] for e in h], default=0) + 1, "what": what, "changes": changes})
    scene["rigsheet_history"] = json.dumps(h)


def block_cells(vis):
    order = [r["key"] for r in vis if r["kind"] == "r"]
    return sorted((c for c in STATE["pick"] if c[0] in order), key=lambda c: (order.index(c[0]), c[1]))


def select(vis, cells):
    STATE["pick"] = set(cells)
    order = [r["key"] for r in vis if r["kind"] == "r"]
    got = block_cells(vis)
    if not got:
        STATE["cs"] = None
        return
    rs, fs = [order.index(k) for k, _ in got], [f for _, f in got]
    STATE["cs"] = {"k0": order[min(rs)], "f0": min(fs), "k1": order[max(rs)], "f1": max(fs)}


def rect_cells(vis, a, b):
    order = [r["key"] for r in vis if r["kind"] == "r"]
    i, j = sorted((order.index(a[0]), order.index(b[0])))
    f0, f1 = sorted((a[1], b[1]))
    return {(k, f) for k in order[i:j + 1] for f in range(f0, f1 + 1)}


def do_copy(vis, fcm):
    cs = STATE["cs"]
    if not cs:
        return
    order = [r["key"] for r in vis if r["kind"] == "r"]
    a, b = sorted((order.index(cs["k0"]), order.index(cs["k1"])))
    f0, f1 = sorted((cs["f0"], cs["f1"]))
    STATE["clip"] = [[fcm[order[i]].evaluate(f) for f in range(f0, f1 + 1)] for i in range(a, b + 1)]


def do_paste(vis, fcm):
    cs, clip = STATE["cs"], STATE["clip"]
    if not cs or not clip:
        return
    order = [r["key"] for r in vis if r["kind"] == "r"]
    i0 = min(order.index(cs["k0"]), order.index(cs["k1"]))
    f0 = min(cs["f0"], cs["f1"])
    before = {}
    for dr, row in enumerate(clip):
        if i0 + dr >= len(order):
            break
        for df, v in enumerate(row):
            k = order[i0 + dr]
            before[(k, f0 + df)] = key_value(k, f0 + df)
            set_key(fcm[k], f0 + df, v)
    log_history("Paste", before)


def do_delete(vis, fcm):
    before = {(k, f): key_value(k, f) for k, f in block_cells(vis)}
    for k, f in before:
        del_key(fcm[k], f)
    log_history("Delete", before)


def set_mute(fcm, keys, on, bucket):
    for k in keys:
        fc = fcm.get(k) or find_fc(k)
        if fc is None:
            continue
        if on and not fc.mute:
            fc.mute = True
            STATE[bucket].add(k)
        elif not on and k in STATE[bucket]:
            fc.mute = False
            STATE[bucket].discard(k)


def tag_anim(keys):
    for name in {k[0] for k in keys}:
        ob = bpy.data.objects.get(name)
        if curves(ob):
            ob.animation_data.action.update_tag()
            ob.update_tag(refresh={'OBJECT', 'TIME'})


def isolate_for_play(fcm, key=None, header=False):
    if STATE["iso"]:
        others = [k for k in fcm if k not in STATE["iso"]]
        set_mute(fcm, others, True, "iso_m")
    elif bpy.context.scene.rigsheet_channel_scrub and (key or header):
        if header:                      # frame numbers always play everything
            return
        keep = STATE["sel"] if key in STATE["sel"] else {key}
        others = [k for k in fcm if k not in keep]
        set_mute(fcm, others, True, "scr_m")
    elif bpy.context.scene.rigsheet_isolate_scrub and STATE["sel"]:
        others = [k for k in fcm if k not in STATE["sel"]]
        set_mute(fcm, others, True, "scr_m")
    else:
        return
    tag_anim(others)


@persistent
def before_save(*_):
    for k in STATE["iso_m"] | STATE["scr_m"]:
        fc = find_fc(k)
        if fc:
            fc.mute = False


@persistent
def after_save(*_):
    for k in STATE["iso_m"] | STATE["scr_m"]:
        fc = find_fc(k)
        if fc:
            fc.mute = True


@persistent
def before_load(*_):
    close_history()
    shutdown()
    for name in ("iso", "iso_m", "scr_m", "open"):
        STATE[name].clear()


def show_graph(context, keys):
    for name in {k[0] for k in keys}:
        for fc in curves(bpy.data.objects.get(name)):
            on = (name,) + key_of(fc) in keys
            fc.hide = not on
            fc.select = on
            if on and fc.group:
                fc.group.show_expanded_graph = True
    win = context.window
    areas = win.screen.areas
    target = next((a for a in areas if a.type == 'GRAPH_EDITOR'), None)
    if target is None:
        target = next((a for a in areas if a.type == 'DOPESHEET_EDITOR'), None)
    if target is None:
        bpy.ops.wm.window_new()
        win = context.window_manager.windows[-1]
        target = win.screen.areas[0]
    if target.type != 'GRAPH_EDITOR':
        target.ui_type = 'FCURVES'

    def frame_curves():
        try:
            ds = target.spaces.active.dopesheet
            ds.show_only_selected = False
            ds.show_hidden = True
            region = window_region(target)
            with bpy.context.temp_override(window=win, area=target, region=region):
                bpy.ops.graph.view_all()
            target.tag_redraw()
        except Exception as e:
            print("Rig Spreadsheet graph editor:", e)
        return None

    bpy.app.timers.register(frame_curves, first_interval=0.1)


def world_pos(ob, data_path):
    m = BONE_RE.match(data_path)
    if m and ob.type == 'ARMATURE':
        pb = ob.pose.bones.get(m.group(1))
        if pb:
            return tuple((ob.matrix_world @ pb.matrix).translation)
    return tuple(ob.matrix_world.translation)


# ---------------------------------------------------------------- drawing
_shader = None


def rect(x, y, w, h, col):
    global _shader
    if _shader is None:
        _shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    _shader.uniform_float("color", col)
    batch_for_shader(_shader, 'TRI_FAN', {"pos": ((x, y), (x + w, y), (x + w, y + h), (x, y + h))}).draw(_shader)


def dot(x, y, r, col):
    global _shader
    if _shader is None:
        _shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    _shader.uniform_float("color", col)
    pts = [(x + r * math.cos(i * math.pi / 8), y + r * math.sin(i * math.pi / 8)) for i in range(16)]
    batch_for_shader(_shader, 'TRI_FAN', {"pos": pts}).draw(_shader)


def outline(x, y, w, h, col, t=2):
    rect(x, y, w, t, col); rect(x, y + h - t, w, t, col); rect(x, y, t, h, col); rect(x + w - t, y, t, h, col)


def text(x, y, s, size=11, col=WHITE):
    blf.size(0, size)
    blf.color(0, *col)
    blf.position(0, x, y, 0)
    blf.draw(0, s)


def lit(c, k):
    return (min(1, c[0] * k), min(1, c[1] * k), min(1, c[2] * k), c[3])


def sheet_h():
    return HEAD + ROW_H * VROWS


def sheet_right(area, region):
    """usable width of the sheet: stops where the N panel starts"""
    right = region.width
    for r in area.regions:
        if r.type == 'UI' and r.width > 1 and r.x > region.x + region.width / 2:
            right = min(right, r.x - region.x)
    return right


def shutdown():
    if STATE["handle"]:
        bpy.types.SpaceView3D.draw_handler_remove(STATE["handle"], 'WINDOW')
    STATE.update(on=False, close=False, handle=None, area=None, edit=None, drag=None, sdrag=None,
                 pdrag=None, vdrag=None, play=None, scrub=False, blk=False, coldrag=None)


# ---------------------------------------------------------------- hidden keys (in-between / stacked)
MAGENTA = (1.0, 0.0, 1.0, 1.0)
ICONS = {}


def cell_of(x):
    return int(math.floor(x + 0.5))


def hidden_map(fc):
    """{cell frame: [(time, nth key at that time, value)]} for keys the sheet cannot show"""
    cells, out = {}, {}
    for kp in fc.keyframe_points:
        cells.setdefault(cell_of(kp.co[0]), []).append((kp.co[0], kp.co[1]))
    for f, keys in cells.items():
        keys.sort(key=lambda k: k[0])
        seen, found = [], []
        for t, v in keys:
            nth = sum(1 for u in seen if abs(u - t) < 1e-3)
            seen.append(t)
            off = abs(t - f) > 0.01
            stacked = sum(1 for u, _ in keys if abs(u - t) < 1e-3) > 1
            if off or stacked:
                found.append((t, nth, v))
        if found:
            out[f] = found
    return out


def keys_at(fc, t):
    return [kp for kp in fc.keyframe_points if abs(kp.co[0] - t) < 1e-3]


def closest(fc, t, v):
    found = keys_at(fc, t)
    return min(found, key=lambda kp: abs(kp.co[1] - v)) if found else None


def snapshot(kp):
    return {"co": [kp.co[0], kp.co[1]], "hl": list(kp.handle_left), "hr": list(kp.handle_right),
            "tl": kp.handle_left_type, "tr": kp.handle_right_type, "ip": kp.interpolation}


def restore_key(fc, d):
    fc.keyframe_points.add(1)          # add(), not insert(): insert would replace a stacked key
    kp = fc.keyframe_points[-1]
    kp.co = d["co"]
    kp.interpolation = d["ip"]
    kp.handle_left_type, kp.handle_right_type = d["tl"], d["tr"]
    kp.handle_left, kp.handle_right = d["hl"], d["hr"]
    fc.update()


def move_value(fc, kp, v):
    delta = v - kp.co[1]
    kp.co[1] = v
    kp.handle_left[1] += delta
    kp.handle_right[1] += delta
    fc.update()


def log_hidden(what, k, t, old, new, snap):
    scene = bpy.context.scene
    if not scene.rigsheet_record:
        return
    h = load_history(scene)
    change = [k[0], k[1], k[2], t, old, new, {"kp": snap}]
    h.append({"id": max([e["id"] for e in h], default=0) + 1, "what": what, "changes": [change]})
    scene["rigsheet_history"] = json.dumps(h)


def is_hidden(c):
    return len(c) > 6


def current_value(c):
    k, t, new = (c[0], c[1], c[2]), c[3], c[5]
    if not is_hidden(c):
        return fmt(key_value(k, t))
    if new is None:
        return "deleted"
    fc = find_fc(k)
    kp = closest(fc, t, new) if fc else None
    return fmt(kp.co[1] if kp else None)


def frame_label(c):
    return "%.2f" % c[3] if is_hidden(c) else str(c[3])


def redraw_all():
    refresh()
    for area in (STATE["area"], HIST["area"]):
        if area:
            area.tag_redraw()


class HiddenKey:
    ob_name: StringProperty()
    data_path: StringProperty()
    index: IntProperty()
    time: FloatProperty(precision=4)
    nth: IntProperty()

    def find(self):
        k = (self.ob_name, self.data_path, self.index)
        fc = find_fc(k)
        found = keys_at(fc, self.time) if fc else []
        return k, fc, (found[self.nth] if self.nth < len(found) else None)


class RIGSHEET_OT_key_edit(HiddenKey, bpy.types.Operator):
    bl_idname = "rigsheet.key_edit"
    bl_label = "Edit hidden key"
    bl_options = {'UNDO'}
    value: FloatProperty(name="Value", precision=4)

    def invoke(self, context, event):
        _, _, kp = self.find()
        if kp is None:
            return {'CANCELLED'}
        self.value = kp.co[1]
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        col = self.layout.column()
        col.label(text="%s  frame %.2f" % (channel_name(self.data_path, self.index), self.time))
        col.prop(self, "value")

    def execute(self, context):
        k, fc, kp = self.find()
        if kp is None:
            return {'CANCELLED'}
        old, t = kp.co[1], kp.co[0]
        if abs(self.value - old) > 1e-6:
            move_value(fc, kp, self.value)
            new = closest(fc, t, self.value)
            log_hidden("Edit key", k, t, old, new.co[1], snapshot(new))
        redraw_all()
        return {'FINISHED'}


class RIGSHEET_OT_key_delete_ask(HiddenKey, bpy.types.Operator):
    bl_idname = "rigsheet.key_delete_ask"
    bl_label = "Delete key"

    def invoke(self, context, event):
        args = dict(ob_name=self.ob_name, data_path=self.data_path, index=self.index, time=self.time, nth=self.nth)

        def draw(menu, ctx):
            menu.layout.label(text="This removes the keyframe from your animation.")
            op = menu.layout.operator("rigsheet.key_delete", text="Yes")
            for name, v in args.items():
                setattr(op, name, v)
            menu.layout.operator("rigsheet.reset_no", text="No")

        context.window_manager.popup_menu(draw, title="Do you want to proceed?", icon='QUESTION')
        return {'FINISHED'}

    execute = lambda self, context: self.invoke(context, None)


class RIGSHEET_OT_key_delete(HiddenKey, bpy.types.Operator):
    bl_idname = "rigsheet.key_delete"
    bl_label = "Delete key"
    bl_options = {'UNDO'}

    def execute(self, context):
        k, fc, kp = self.find()
        if kp is None:
            return {'CANCELLED'}
        snap, t, old = snapshot(kp), kp.co[0], kp.co[1]
        fc.keyframe_points.remove(kp)
        fc.update()
        log_hidden("Delete key", k, t, old, None, snap)
        redraw_all()
        return {'FINISHED'}


def fill(op, c):
    """point a key operator at the key of a history change"""
    fc = find_fc((c[0], c[1], c[2]))
    found = keys_at(fc, c[3]) if fc and c[5] is not None else []
    if not found:
        return False
    op.ob_name, op.data_path, op.index, op.time = c[0], c[1], c[2], c[3]
    op.nth = min(range(len(found)), key=lambda i: abs(found[i].co[1] - c[5]))
    return True


class RIGSHEET_MT_hidden(bpy.types.Menu):
    bl_label = "Hidden keys"

    def draw(self, context):
        c = STATE["ctx"]
        fc = find_fc(c["target"])
        for t, nth, v in hidden_map(fc).get(c["frame"], []) if fc else []:
            row = self.layout.row()
            row.label(text="%.2f  ->  %.2f" % (t, v))
            for idname, label in (("rigsheet.key_edit", "Edit"), ("rigsheet.key_delete_ask", "Delete key")):
                row.operator_context = 'INVOKE_DEFAULT'
                op = row.operator(idname, text=label)
                op.ob_name, op.data_path, op.index = c["target"]
                op.time, op.nth = t, nth


class RIGSHEET_OT_remove_ask(bpy.types.Operator):
    bl_idname = "rigsheet.remove_ask"
    bl_label = "Remove from history"
    entry: IntProperty()
    change: IntProperty()

    def execute(self, context):
        eid, n = self.entry, self.change

        def draw(menu, ctx):
            menu.layout.label(text="Removes the history line only. Animation stays.")
            op = menu.layout.operator("rigsheet.remove_do", text="Yes")
            op.entry, op.change = eid, n
            menu.layout.operator("rigsheet.reset_no", text="No")

        context.window_manager.popup_menu(draw, title="Do you want to proceed?", icon='QUESTION')
        return {'FINISHED'}


class RIGSHEET_OT_remove_do(bpy.types.Operator):
    bl_idname = "rigsheet.remove_do"
    bl_label = "Remove from history"
    bl_options = {'UNDO'}
    entry: IntProperty()
    change: IntProperty()

    def execute(self, context):
        h = load_history(context.scene)
        e = next((x for x in h if x["id"] == self.entry), None)
        if e is None or self.change >= len(e["changes"]):
            return {'CANCELLED'}
        del e["changes"][self.change]
        if not e["changes"]:
            h.remove(e)
        context.scene["rigsheet_history"] = json.dumps(h)
        redraw_all()
        return {'FINISHED'}


BLUE, BLUE_DIM = (0.2, 0.65, 1.0, 1.0), (0.1, 0.35, 0.85, 1.0)


def viewport_selection(context):
    """{sheet group id: is_active} for selected objects and pose bones"""
    out, active = {}, context.active_object
    for ob in context.view_layer.objects:
        try:
            if not ob.select_get():
                continue
            oid = "o:%s" % ob.name
            out[oid] = ob == active
            if ob.type == 'ARMATURE' and ob.mode == 'POSE':
                act = context.active_pose_bone
                for pb in ob.pose.bones:
                    if pb.select:
                        out["%s/b:%s" % (oid, pb.name)] = bool(act) and act.name == pb.name and ob == active
        except (AttributeError, ReferenceError):
            pass
    return out


def follow_active(vis, picked):
    """scroll to the active bone (or object) once, when it changes"""
    act = sorted((i for i, on in picked.items() if on), key=len)
    target = act[-1] if act else None
    if target == STATE.get("active"):
        return
    STATE["active"] = target
    for i, r in enumerate(vis):
        if r["id"] == target and not STATE["top"] <= i < STATE["top"] + VROWS:
            STATE["top"] = max(0, min(i, len(vis) - VROWS))


def outline_selection(vis, picked, H):
    shown = vis[STATE["top"]:STATE["top"] + VROWS]
    for gid, is_active in sorted(picked.items(), key=lambda x: x[1]):   # active drawn last
        bone = "/b:" in gid
        span = [v for v, r in enumerate(shown) if r["id"] == gid or (bone and gid in r["anc"])]
        if span:
            top, bottom = H - HEAD - span[0] * ROW_H, H - HEAD - (span[-1] + 1) * ROW_H
            outline(1, bottom, FX - 2, top - bottom - 1, BLUE if is_active else BLUE_DIM, 2 if is_active else 1)


def draw_cb():
    ctx = bpy.context
    if not STATE["on"] or ctx.area != STATE["area"] or ctx.region.type != 'WINDOW':
        return
    W, H, scene = ctx.region.width, sheet_h(), ctx.scene
    vis, fcm = build_rows(ctx)
    cf, colcache = scene.frame_current, {}
    ncols = max(1, int((W - FX) / CW))
    if not STATE["scrub"] and not (STATE["left"] <= cf < STATE["left"] + ncols):
        STATE["left"] = max(1, cf - ncols // 2)
    left = STATE["left"]
    gpu.state.blend_set('ALPHA')
    rect(0, 0, W, H, BG)
    rect(0, H - 20, W, 20, HDR)
    info = "Isolated" if STATE["iso"] else ""
    text(8, H - 15, "Rig Spreadsheet 0.11.1  |  History: %d  |" % len(load_history(scene)) + "  right-click for options  |  type + Enter to edit  %s" % info, 11)
    text(sheet_right(ctx.area, ctx.region) - 18, H - 15, "X", 12)
    rect(0, H - HEAD, W, 24, HDR)
    text(8, H - HEAD + 8, "Current", 10, GREY)
    text(CVW + 8, H - HEAD + 8, "Rig", 10, GREY)
    for c in range(ncols):
        f, x = left + c, FX + c * CW
        if f == cf:
            rect(x, H - HEAD, CW - 1, 24, CURC)
        text(x + 6, H - HEAD + 8, str(f), 10)
    block = set(block_cells(vis))
    picked = viewport_selection(ctx)
    follow_active(vis, picked)
    for v in range(VROWS):
        i = STATE["top"] + v
        if i >= len(vis):
            break
        r, y = vis[i], H - HEAD - (v + 1) * ROW_H
        hov = STATE["hover"] == i
        if r["kind"] == "g":
            on = bool(set(r["kids"]) & STATE["sel"]) and set(r["kids"]) <= STATE["sel"]
            rect(0, y, W, ROW_H - 1, SELBG if on else lit(GRP, 1.2 if hov else 1))
            arrow = ">" if r["id"] in STATE["collapsed"] else "v"
            text(8 + r["depth"] * 12, y + 8, "%s %s" % (arrow, r["label"][:26]), 11, DARK if on else WHITE)
            continue
        fc, key = r["fc"], r["key"]
        if key[0] not in colcache:
            colcache[key[0]] = load_cols(bpy.data.objects[key[0]])
        cols = colcache[key[0]]
        rsel, muted = key in STATE["sel"], fc.mute
        base = CUSTOM if r["ax"] is None else AXC[r["ax"]]
        cname = cols["rows"].get(skey(key))
        base = COLORS.get(cname, base) if cname else base
        dim = 0.5 if muted else 1
        rect(0, y, CVW - 1, ROW_H - 1, lit(CVC, dim))
        text(8, y + 8, "%.2f" % fc.evaluate(cf), 10, GREY if muted else WHITE)
        rect(CVW, y, NMW - 1, ROW_H - 1, SELBG if rsel else lit(LBL, 1.25 if hov else 1))
        rect(CVW, y, 4, ROW_H - 1, base)
        text(CVW + 8 + (r["depth"] - 2) * 10, y + 8, r["label"][:22], 11, DARK if rsel else (GREY if muted else WHITE))
        rect(FX - 24, y + 4, 18, ROW_H - 9, SELBG if muted else HDR)
        text(FX - 20, y + 8, "M", 9, DARK if muted else GREY)
        keys = {cell_of(kp.co[0]) for kp in fc.keyframe_points}
        extra = hidden_map(fc)
        for c in range(ncols):
            f, x = left + c, FX + c * CW
            cc = cols["cells"].get("%s@%d" % (skey(key), f))
            if f == cf:
                col = SELBG if rsel else CURC
            elif cc in COLORS:
                col = COLORS[cc]
            else:
                col = base if f in keys else lit(base, .5)
            col = lit(col, dim * (1.2 if hov else 1))
            if (key, f) in block:
                col = SELBG
            rect(x, y, CW - 1, ROW_H - 1, col)
            if scene.rigsheet_show_all or f in keys or f == cf:
                text(x + 4, y + 8, "%.2f" % fc.evaluate(f), 10, DARK if ((f == cf and rsel) or (key, f) in block) else WHITE)
            if (key, f) in block:
                outline(x, y, CW - 1, ROW_H - 1, WHITE)
            if f in extra:
                dot(x + CW - 7, y + ROW_H - 7, 3.5, MAGENTA)
    outline_selection(vis, picked, H)
    if STATE["edit"] is not None and block:
        k, f = sorted(block, key=lambda t: (t[1],))[0]
        idx = [r["key"] for r in vis].index(k) - STATE["top"]
        if 0 <= idx < VROWS and left <= f < left + ncols:
            x, y = FX + (f - left) * CW, H - HEAD - (idx + 1) * ROW_H
            rect(x, y, CW + 20, ROW_H - 1, (.95, .95, .95, 1))
            text(x + 4, y + 8, STATE["edit"] + "|", 11, DARK)
    if not vis:
        text(FX, H - HEAD - 30, "No animation to show. Select an animated object or tick 'Show all animated objects'.", 12)
    gpu.state.blend_set('NONE')


# ---------------------------------------------------------------- operators
def window_region(area):
    for r in area.regions:
        if r.type == 'WINDOW':
            return r
    return None


def frame_at(mx):
    return max(1, STATE["left"] + int(max(0, mx - FX) // CW))


def row_at(my, vis):
    i = STATE["top"] + int((sheet_h() - HEAD - my) // ROW_H)
    return max(0, min(len(vis) - 1, i)) if vis else -1


def refresh():
    if HIST["area"]:
        HIST["area"].tag_redraw()
    scene = bpy.context.scene
    for ob in scene.objects:
        if curves(ob):
            ob.animation_data.action.update_tag()
            ob.update_tag(refresh={'OBJECT', 'TIME'})
    scene.frame_set(scene.frame_current)


def push(msg):
    refresh()
    try:
        bpy.ops.ed.undo_push(message=msg)
    except Exception:
        pass


class RIGSHEET_OT_open(bpy.types.Operator):
    bl_idname = "rigsheet.open"
    bl_label = "Open Rig Spreadsheet"

    def invoke(self, context, event):
        if STATE["on"] and not any(a == STATE["area"] for w in context.window_manager.windows for a in w.screen.areas):
            shutdown()
        if STATE["on"]:
            STATE["close"] = True
            return {'FINISHED'}
        if not context.area or context.area.type != 'VIEW_3D':
            self.report({'ERROR'}, "Open it from a 3D Viewport")
            return {'CANCELLED'}
        STATE.update(on=True, close=False, area=context.area, sel=set(), cs=None, top=0, edit=None, drag=None, sdrag=None, pick=set(), pdrag=None, vdrag=None, play=None,
                     scrub=False, blk=False, iso=set())
        STATE["handle"] = bpy.types.SpaceView3D.draw_handler_add(draw_cb, (), 'WINDOW', 'POST_PIXEL')
        context.window_manager.modal_handler_add(self)
        context.area.tag_redraw()
        return {'RUNNING_MODAL'}

    def cancel(self, context):
        before_save()
        shutdown()

    def finish(self, context):
        try:
            vis, fcm = build_rows(context)
            set_mute(fcm, list(STATE["iso_m"]), False, "iso_m")
            set_mute(fcm, list(STATE["scr_m"]), False, "scr_m")
        except Exception:
            pass
        if STATE["handle"]:
            bpy.types.SpaceView3D.draw_handler_remove(STATE["handle"], 'WINDOW')
        STATE.update(on=False, close=False, handle=None, iso=set(), edit=None, drag=None, sdrag=None, pdrag=None, vdrag=None, play=None, scrub=False, blk=False, coldrag=None)
        if STATE["area"]:
            STATE["area"].tag_redraw()
        return {'FINISHED'}

    def is_double(self, val, cell):
        """Blender often hides DOUBLE_CLICK from modal tools, so time the clicks too"""
        now = time.monotonic()
        last, when = STATE.get("click", (None, 0.0))
        double = val == 'DOUBLE_CLICK' or (cell == last and now - when < 0.4)
        STATE["click"] = (None, 0.0) if double else (cell, now)
        return double

    def commit_edit(self, context, vis, fcm):
        if STATE.get("fresh"):                    # nothing typed: leave the keys alone
            STATE.update(edit=None, fresh=False)
            STATE["area"].tag_redraw()
            return
        try:
            v = float(STATE["edit"])
            before = {(k, f): key_value(k, f) for k, f in block_cells(vis)}
            for k, f in before:
                set_key(fcm[k], f, v)
            log_history("Typed value", before)
            push("Rig sheet edit")
        except ValueError:
            pass
        STATE["edit"] = None
        STATE["area"].tag_redraw()

    def modal(self, context, event):
        if STATE["close"] or not STATE["on"] or STATE["area"] is None:
            return self.finish(context)
        region = window_region(STATE["area"])
        if region is None:
            return self.finish(context)
        mx, my = event.mouse_x - region.x, event.mouse_y - region.y
        H, t, val, scene, area = sheet_h(), event.type, event.value, context.scene, STATE["area"]
        busy = STATE["scrub"] or STATE["drag"] or STATE["sdrag"] or STATE["pdrag"] or STATE.get("coldrag") or STATE["vdrag"] or STATE["play"]
        over = 0 <= mx < region.width and 0 <= my < H
        if not busy and STATE["edit"] is None and any(
                r.type in {'UI', 'TOOLS', 'HEADER', 'TOOL_HEADER'} and r.width > 1
                and r.x <= event.mouse_x < r.x + r.width and r.y <= event.mouse_y < r.y + r.height
                for r in area.regions):
            return {'PASS_THROUGH'}
        if not (over or busy or STATE["edit"] is not None):
            return {'PASS_THROUGH'}
        vis, fcm = build_rows(context)
        cf = scene.frame_current
        ctrl = event.ctrl or getattr(event, "oskey", False)

        if STATE["edit"] is not None:                       # typing a value
            if t == 'LEFTMOUSE' and val == 'PRESS':
                self.commit_edit(context, vis, fcm)
            elif val == 'PRESS' and t in {'RET', 'NUMPAD_ENTER'}:
                self.commit_edit(context, vis, fcm)
                cs = STATE["cs"]
                order = [r["key"] for r in vis if r["kind"] == "r"]
                if cs and cs["k1"] in order and order.index(cs["k1"]) + 1 < len(order):
                    nk = order[order.index(cs["k1"]) + 1]
                    select(vis, {(nk, cs["f0"])})
            elif val == 'PRESS' and t == 'ESC':
                STATE["edit"] = None
            elif val == 'PRESS' and t == 'BACK_SPACE':
                STATE["edit"] = STATE["edit"][:-1]
                STATE["fresh"] = False
            elif val == 'PRESS' and event.unicode and event.unicode in "0123456789.-":
                STATE["edit"] = event.unicode if STATE.get("fresh") else STATE["edit"] + event.unicode
                STATE["fresh"] = False
            area.tag_redraw()
            return {'RUNNING_MODAL'}

        cd = STATE.get("coldrag")
        if cd:
            keys = [r["key"] for r in vis if r["kind"] == "r"]
            end = max(1, frame_at(mx))
            column = lambda a, b: {(k, x) for k in keys for x in range(min(a, b), max(a, b) + 1)}
            if t == 'MOUSEMOVE':
                cd["moved"] = cd["moved"] or end != cd["a"]
                if cd["moved"]:
                    select(vis, cd["base"] | column(cd["a"], end))
            elif t == 'LEFTMOUSE' and val == 'RELEASE':
                if not cd["moved"]:
                    col = column(cd["a"], cd["a"])
                    select(vis, cd["base"] - col if col <= cd["base"] else cd["base"] | col)
                STATE["coldrag"] = None
            area.tag_redraw()
            return {'RUNNING_MODAL'}

        if STATE["scrub"]:
            if t == 'MOUSEMOVE':
                scene.frame_set(frame_at(mx))
            elif t == 'LEFTMOUSE' and val == 'RELEASE':
                STATE["scrub"] = False
                set_mute(fcm, list(STATE["scr_m"]), False, "scr_m")
                scene.frame_set(scene.frame_current)
            area.tag_redraw()
            return {'RUNNING_MODAL'}

        pl = STATE["play"]
        if pl:                                                # plain drag plays
            if t == 'MOUSEMOVE':
                dx = event.mouse_x - pl["sx"]
                if not pl["moved"] and abs(dx) > 6:
                    pl["moved"] = True
                    STATE["click"] = (None, 0.0)
                    isolate_for_play(fcm, pl["key"])
                if pl["moved"]:
                    scene.frame_set(max(1, pl["sf"] + int(dx / 12)))
            elif t == 'LEFTMOUSE' and val == 'RELEASE':
                if pl["moved"]:
                    freed = list(STATE["scr_m"])
                    set_mute(fcm, freed, False, "scr_m")
                    tag_anim(freed)
                    scene.frame_set(scene.frame_current)
                elif pl["cell"]:
                    if pl["cell"] not in STATE["pick"]:
                        select(vis, {pl["cell"]})
                    scene.frame_set(pl["cell"][1])
                else:
                    STATE["sel"] = {pl["key"]}
                STATE["play"] = None
            area.tag_redraw()
            return {'RUNNING_MODAL'}

        pd = STATE["pdrag"]
        if pd:                                                # Shift+drag over cells
            if t == 'MOUSEMOVE' and vis:
                i = row_at(my, vis)
                if vis[i]["kind"] == "r":
                    cur = (vis[i]["key"], frame_at(mx))
                    if cur != pd["a"]:
                        pd["moved"] = True
                    if pd["moved"]:
                        select(vis, pd["base"] | rect_cells(vis, pd["a"], cur))
            elif t == 'LEFTMOUSE' and val == 'RELEASE':
                if not pd["moved"]:
                    select(vis, pd["base"] ^ {pd["a"]})
                STATE["pdrag"] = None
            area.tag_redraw()
            return {'RUNNING_MODAL'}

        vd = STATE["vdrag"]
        if vd:                                                # plain drag changes cell values
            if t == 'MOUSEMOVE':
                dx = event.mouse_x - vd["sx"]
                live = abs(dx) > 8
                if live or vd["mod"]:
                    step = scene.rigsheet_step * (0.1 if event.shift else 1)
                    for (k, f), (base, orig) in vd["cells"].items():
                        if live:
                            v = vd["cells"][vd["a"]][0] if scene.rigsheet_mode == 'COMMON' else base
                            set_key(fcm[k], f, v + dx * step)
                        elif orig is None:
                            del_key(fcm[k], f)
                        else:
                            set_key(fcm[k], f, orig)
                    vd["mod"] = live
                    refresh()
            elif t == 'LEFTMOUSE' and val == 'RELEASE':
                if vd["mod"]:
                    log_history("Drag", {c: o for c, (_, o) in vd["cells"].items()})
                    push("Rig sheet drag")
                else:
                    select(vis, {vd["a"]})
                STATE["vdrag"] = None
            area.tag_redraw()
            return {'RUNNING_MODAL'}

        sd = STATE["sdrag"]
        if sd:
            if t == 'MOUSEMOVE' and vis:
                i = row_at(my, vis)
                if i != sd["a"]:
                    sd["moved"] = True
                if sd["moved"]:
                    a, b = sorted((sd["a"], i))
                    STATE["sel"] = sd["base"] | {r["key"] for r in vis[a:b + 1] if r["kind"] == "r"}
            elif t == 'LEFTMOUSE' and val == 'RELEASE':
                if not sd["moved"]:
                    STATE["sel"] = sd["base"] ^ {sd["key"]}
                STATE["sdrag"] = None
            area.tag_redraw()
            return {'RUNNING_MODAL'}

        d = STATE["drag"]
        if d:
            if t == 'MOUSEMOVE' and vis:
                dx = event.mouse_x - d["sx"]
                live = abs(dx) > 8
                step = scene.rigsheet_step * (0.1 if event.shift else 1)
                common = scene.rigsheet_mode == 'COMMON'
                for r in vis:
                    if r["kind"] != "r":
                        continue
                    k, fc = r["key"], r["fc"]
                    if live and k in STATE["sel"]:
                        base = d["base"][d["akey"]] if common else d["base"][k]
                        set_key(fc, cf, base + dx * step)
                        d["mod"].add(k)
                    elif k in d["mod"]:
                        o = d["orig"].get(k)
                        del_key(fc, cf) if o is None else set_key(fc, cf, o)
                        d["mod"].discard(k)
                refresh()
            elif t == 'LEFTMOUSE' and val == 'RELEASE':
                if d["mod"]:
                    log_history("Drag", {(k, cf): d["orig"].get(k) for k in d["mod"]})
                    push("Rig sheet drag")
                STATE["drag"] = None
            area.tag_redraw()
            return {'RUNNING_MODAL'}

        # ---- normal interaction over the sheet
        if t == 'MOUSEMOVE':
            i = STATE["top"] + int((H - HEAD - my) // ROW_H) if my < H - HEAD else -1
            i = i if 0 <= i < len(vis) else -1
            if i != STATE["hover"]:
                STATE["hover"] = i
                area.tag_redraw()
            return {'PASS_THROUGH'}
        if t == 'ESC' and val == 'PRESS':
            return self.finish(context)
        if t in {'WHEELUPMOUSE', 'WHEELDOWNMOUSE'}:
            dd = -1 if t == 'WHEELUPMOUSE' else 1
            if event.shift:
                STATE["left"] = max(1, STATE["left"] + dd * 5)
            else:
                STATE["top"] = max(0, min(max(0, len(vis) - VROWS), STATE["top"] + dd))
            area.tag_redraw()
            return {'RUNNING_MODAL'}
        if val == 'PRESS' and ctrl and t in {'C', 'V'} and STATE["cs"]:
            do_copy(vis, fcm) if t == 'C' else (do_paste(vis, fcm), push("Rig sheet paste"))
            area.tag_redraw()
            return {'RUNNING_MODAL'}
        if val == 'PRESS' and t in {'DEL', 'BACK_SPACE'} and STATE["cs"]:
            do_delete(vis, fcm)
            push("Rig sheet delete keys")
            area.tag_redraw()
            return {'RUNNING_MODAL'}
        typing = (event.unicode and event.unicode in "0123456789.-") or t in {'RET', 'NUMPAD_ENTER'}
        if val == 'PRESS' and typing and not ctrl and STATE["iso"] and not block_cells(vis):
            select(vis, {(r["key"], cf) for r in vis if r["kind"] == "r" and r["key"] in STATE["iso"]})
        if val == 'PRESS' and not ctrl and STATE["cs"] and block_cells(vis):
            if event.unicode and event.unicode in "0123456789.-":
                STATE["edit"], STATE["fresh"] = event.unicode, False
                area.tag_redraw()
                return {'RUNNING_MODAL'}
            if t in {'RET', 'NUMPAD_ENTER'}:
                k, f = block_cells(vis)[0]
                STATE["edit"], STATE["fresh"] = "%.2f" % fcm[k].evaluate(f), True
                area.tag_redraw()
                return {'RUNNING_MODAL'}

        row = vis[STATE["top"] + int((H - HEAD - my) // ROW_H)] if (my < H - HEAD and 0 <= STATE["top"] + int((H - HEAD - my) // ROW_H) < len(vis)) else None
        f = frame_at(mx) if mx >= FX else None

        if t == 'RIGHTMOUSE' and val == 'PRESS' and row is not None:
            kids = row["kids"] if row["kind"] == "g" else [row["key"]]
            merged = STATE["sel"] | {k for k, _ in STATE["pick"]}   # names and yellow cells
            here = (row["key"], f)
            on_cell = f is not None and row["kind"] == "r"
            keep = here in STATE["pick"] if on_cell and row["key"] not in STATE["sel"] else bool(set(kids) & merged)
            if keep:
                STATE["sel"] = merged
            else:
                STATE["sel"] = set(kids)
                select(vis, set())
            if on_cell and here not in STATE["pick"]:
                select(vis, {here})
            cells = block_cells(vis) if f is not None else []
            STATE["ctx"] = {"rows": list(STATE["sel"]), "cells": cells, "frame": f, "target": row["key"]}
            area.tag_redraw()
            bpy.ops.wm.call_menu(name="RIGSHEET_MT_context")
            return {'RUNNING_MODAL'}

        if t == 'LEFTMOUSE' and val in {'PRESS', 'DOUBLE_CLICK'}:
            if my >= H - 20:
                right = sheet_right(area, region)
                if right - 28 < mx <= right:
                    return self.finish(context)
                return {'RUNNING_MODAL'}
            if my >= H - HEAD:                                   # frame header = scrub
                if mx >= FX and event.shift:                     # select whole column(s)
                    STATE["coldrag"] = {"a": frame_at(mx), "base": set(STATE["pick"]), "moved": False}
                elif mx >= FX:
                    STATE["scrub"] = True
                    isolate_for_play(fcm, header=True)
                    scene.frame_set(frame_at(mx))
                return {'RUNNING_MODAL'}
            if row is None:
                return {'RUNNING_MODAL'}
            if row["kind"] == "g" and mx < FX:                   # group row
                if event.shift or ctrl:
                    STATE["sel"] ^= set(row["kids"])
                else:
                    STATE["collapsed"] ^= {row["id"]}
                area.tag_redraw()
                return {'RUNNING_MODAL'}
            if row["kind"] != "r":
                return {'RUNNING_MODAL'}
            k = row["key"]
            if FX - 24 <= mx < FX - 6:                           # mute box
                row["fc"].mute = not row["fc"].mute
                push("Rig sheet mute")
            elif event.shift and mx >= FX:                       # Shift: pick cells
                STATE["pdrag"] = {"a": (k, f), "base": set(STATE["pick"]), "moved": False}
            elif event.shift or (ctrl and CVW <= mx < FX):       # Shift on name/current: pick rows
                STATE["sdrag"] = {"a": vis.index(row), "key": k, "base": set(STATE["sel"]), "moved": False}
            elif CVW <= mx < FX:                                 # name column
                STATE["sel"] = set() if STATE["sel"] == {k} else {k}
            elif mx >= FX and not ctrl and self.is_double(val, (k, f)):  # edit a cell
                if (k, f) not in STATE["pick"]:
                    select(vis, {(k, f)})
                STATE["edit"] = "%.2f" % row["fc"].evaluate(f)
                STATE["fresh"] = True
            elif not ctrl:                                       # plain: play
                STATE["play"] = {"sx": event.mouse_x, "sf": cf if mx < CVW else f, "moved": False,
                                 "cell": None if mx < CVW else (k, f), "key": k}
            elif mx < CVW or (f == cf and k in STATE["sel"] and len(STATE["sel"]) > 1):
                if k not in STATE["sel"]:                        # Ctrl: change selected rows
                    STATE["sel"] = {k}
                select(vis, {(k, cf)})
                STATE["drag"] = {"akey": k, "sx": event.mouse_x, "mod": set(),
                                 "base": {r["key"]: r["fc"].evaluate(cf) for r in vis if r["kind"] == "r"},
                                 "orig": {r["key"]: (get_key(r["fc"], cf).co[1] if get_key(r["fc"], cf) else None)
                                          for r in vis if r["kind"] == "r"}}
            else:                                                # Ctrl: change cell value(s)
                if (k, f) not in STATE["pick"]:
                    select(vis, {(k, f)})
                cells = {}
                for c in block_cells(vis):
                    kp = get_key(fcm[c[0]], c[1])
                    cells[c] = (fcm[c[0]].evaluate(c[1]), kp.co[1] if kp else None)
                STATE["vdrag"] = {"a": (k, f), "sx": event.mouse_x, "cells": cells, "mod": False}
                scene.frame_set(f)
            area.tag_redraw()
            return {'RUNNING_MODAL'}
        return {'PASS_THROUGH'}


ACTIONS = ("GRAPH", "MUTE", "UNMUTE", "ISOLATE", "SHOWALL", "COPY", "PASTE", "DELETE", "DETAILS", "ROWCOL", "CELLCOL")


class RIGSHEET_OT_action(bpy.types.Operator):
    bl_idname = "rigsheet.action"
    bl_label = "Rig Spreadsheet Action"
    bl_options = {'UNDO'}
    action: EnumProperty(items=[(a, a.title(), "") for a in ACTIONS])
    value: StringProperty()

    def execute(self, context):
        c = STATE["ctx"]
        if not c:
            return {'CANCELLED'}
        vis, fcm = build_rows(context)
        rows, a = c["rows"], self.action
        if a == "GRAPH":
            show_graph(context, set(rows))
        elif a in {"MUTE", "UNMUTE"}:
            for k in rows:
                if k in fcm:
                    fcm[k].mute = a == "MUTE"
                    STATE["iso_m"].discard(k)
                    STATE["scr_m"].discard(k)
        elif a == "ISOLATE":
            STATE["iso"] = set(rows)
            set_mute(fcm, [k for k in fcm if k not in STATE["iso"]], True, "iso_m")
        elif a == "SHOWALL":
            set_mute(fcm, list(STATE["iso_m"]), False, "iso_m")
            STATE["iso"] = set()
            for o in context.scene.objects:
                for fc in curves(o):
                    fc.hide = False
        elif a == "COPY":
            do_copy(vis, fcm)
        elif a == "PASTE":
            do_paste(vis, fcm)
        elif a == "DELETE":
            do_delete(vis, fcm)
        elif a in {"ROWCOL", "CELLCOL"}:
            if a == "ROWCOL":
                targets = [(k, None) for k in rows]
            else:
                targets = c["cells"] or [(k, f) for k in rows for f in range(1, 251)]
            for name in {k[0] for k, _ in targets}:
                ob = bpy.data.objects.get(name)
                d = load_cols(ob)
                for k, f in targets:
                    if k[0] != name:
                        continue
                    part = d["rows"] if f is None else d["cells"]
                    key = skey(k) if f is None else "%s@%d" % (skey(k), f)
                    part.pop(key, None) if self.value == "Reset" else part.__setitem__(key, self.value)
                save_cols(ob, d)
        elif a == "DETAILS" and c["cells"]:
            k, f = c["cells"][0]
            bpy.ops.rigsheet.details('INVOKE_DEFAULT', ob_name=k[0], data_path=k[1], index=k[2], frame=f)
        if STATE["area"]:
            STATE["area"].tag_redraw()
        return {'FINISHED'}


class RIGSHEET_MT_rowcol(bpy.types.Menu):
    bl_label = "Row colour"

    def draw(self, context):
        for n in list(COLORS) + ["Reset"]:
            op = self.layout.operator("rigsheet.action", text=n)
            op.action, op.value = "ROWCOL", n


class RIGSHEET_MT_cellcol(bpy.types.Menu):
    bl_label = "Cell colour"

    def draw(self, context):
        for n in list(COLORS) + ["Reset"]:
            op = self.layout.operator("rigsheet.action", text=n)
            op.action, op.value = "CELLCOL", n


class RIGSHEET_MT_context(bpy.types.Menu):
    bl_label = "Rig Spreadsheet"

    def draw(self, context):
        l, c = self.layout, STATE["ctx"] or {"rows": [], "cells": []}
        l.operator("rigsheet.action", text="Show graph editor").action = "GRAPH"
        l.menu("RIGSHEET_MT_cellcol", text="Change cell colour")
        l.menu("RIGSHEET_MT_rowcol", text="Change row colour")
        l.separator()
        l.operator("rigsheet.action", text="Mute").action = "MUTE"
        l.operator("rigsheet.action", text="Unmute").action = "UNMUTE"
        if c["cells"] and c.get("target") and c.get("frame") is not None:
            fc = find_fc(c["target"])
            if fc and c["frame"] in hidden_map(fc):
                l.menu("RIGSHEET_MT_hidden", text="Hidden keys")
        if c["rows"]:
            l.operator("rigsheet.action", text="Isolate row(s)").action = "ISOLATE"
        if STATE["iso"]:
            l.operator("rigsheet.action", text="Show all rows").action = "SHOWALL"
        if c["cells"]:
            l.separator()
            l.operator("rigsheet.action", text="Copy").action = "COPY"
            l.operator("rigsheet.action", text="Paste").action = "PASTE"
            l.operator("rigsheet.action", text="Delete key(s)").action = "DELETE"
            l.operator("rigsheet.action", text="Details and 3D position").action = "DETAILS"


class RIGSHEET_OT_details(bpy.types.Operator):
    bl_idname = "rigsheet.details"
    bl_label = "Cell Details"
    bl_options = {'UNDO'}
    ob_name: StringProperty()
    data_path: StringProperty()
    index: IntProperty()
    frame: IntProperty()
    value: FloatProperty(name="Value", precision=4)
    world = None

    def find(self, context):
        return find_fc((self.ob_name, self.data_path, self.index))

    def invoke(self, context, event):
        fc = self.find(context)
        if fc is None:
            return {'CANCELLED'}
        self.value = fc.evaluate(self.frame)
        context.scene.frame_set(self.frame)
        context.view_layer.update()
        RIGSHEET_OT_details.world = world_pos(bpy.data.objects[self.ob_name], self.data_path)
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        col = self.layout.column()
        col.label(text="%s [%d]  frame %d" % (self.data_path, self.index, self.frame))
        col.prop(self, "value")
        if RIGSHEET_OT_details.world:
            col.label(text="World position (read-only):")
            col.label(text="X %.3f   Y %.3f   Z %.3f" % RIGSHEET_OT_details.world)

    def execute(self, context):
        fc = self.find(context)
        if fc:
            k = (self.ob_name, self.data_path, self.index)
            old = key_value(k, self.frame)
            set_key(fc, self.frame, self.value)
            log_history("Details", {(k, self.frame): old})
        if STATE["area"]:
            STATE["area"].tag_redraw()
        return {'FINISHED'}


def fmt(v):
    return "no key" if v is None else "%.2f" % v


class RIGSHEET_OT_reset_ask(bpy.types.Operator):
    bl_idname = "rigsheet.reset_ask"
    bl_label = "Reset to previous"
    entry: IntProperty()
    change: IntProperty(default=-1)

    def execute(self, context):
        h = load_history(context.scene)
        e = next((x for x in h if x["id"] == self.entry), None)
        if e is None:
            return {'CANCELLED'}
        one = self.change
        picked = e["changes"] if one < 0 else e["changes"][one:one + 1]
        mine = {tuple(c[:4]) for c in picked}
        later = any(tuple(c[:4]) in mine for x in h if x["id"] > e["id"] for c in x["changes"])
        eid = e["id"]

        def draw(menu, ctx):
            l = menu.layout
            if later:
                l.label(text="Later changes to these cells will be overwritten.")
            op = l.operator("rigsheet.reset_do", text="Yes")
            op.entry, op.change = eid, one
            l.operator("rigsheet.reset_no", text="No")

        context.window_manager.popup_menu(draw, title="Do you want to proceed?", icon='QUESTION')
        return {'FINISHED'}


class RIGSHEET_OT_reset_no(bpy.types.Operator):
    bl_idname = "rigsheet.reset_no"
    bl_label = "No"

    def execute(self, context):
        return {'CANCELLED'}


class RIGSHEET_OT_reset_do(bpy.types.Operator):
    bl_idname = "rigsheet.reset_do"
    bl_label = "Reset to previous"
    bl_options = {'UNDO'}
    entry: IntProperty()
    change: IntProperty(default=-1)

    def execute(self, context):
        h = load_history(context.scene)
        e = next((x for x in h if x["id"] == self.entry), None)
        if e is None:
            return {'CANCELLED'}
        missing = 0
        one = self.change
        picked = e["changes"] if one < 0 else e["changes"][one:one + 1]
        for c in picked:
            name, path, index, frame, old, new = c[:6]
            fc = find_fc((name, path, index))
            if fc is None:
                missing += 1
            elif is_hidden(c):
                if new is None:
                    restore_key(fc, c[6]["kp"])
                else:
                    kp = closest(fc, frame, new)
                    if kp is None:
                        missing += 1
                    else:
                        move_value(fc, kp, old)
            elif old is None:
                del_key(fc, frame)
            else:
                set_key(fc, frame, old)
        if missing:
            self.report({'WARNING'}, "%d channel(s) no longer exist" % missing)
        else:
            if one >= 0:
                del e["changes"][one]
            if one < 0 or not e["changes"]:
                h.remove(e)
            context.scene["rigsheet_history"] = json.dumps(h)
        refresh()
        if STATE["area"]:
            STATE["area"].tag_redraw()
        return {'FINISHED'}


# ---------------------------------------------------------------- history window
HIST = {"area": None, "window": None, "handle": None, "top": 0, "ob": None, "grab": False}
HCOLS = (("Object", 2.0), ("Action", 1.2), ("Frame", .9), ("Channel", 1.0), ("Previous", .9), ("Current", .9),
         ("Source", 1.2), ("Edit", .6), ("Delete key", 1.1), ("Remove", .9), ("Reset", .8))
BUTTONS = 4
BAR, TOPH, LINE = 16, 52, 24


def channel_name(path, index):
    m = BONE_RE.match(path)
    prop = m.group(2) if m else path
    for start, short, axes in (("location", "Loc", "XYZ"), ("rotation_quaternion", "Rot", "WXYZ"),
                               ("rotation_axis", "Rot", "WXYZ"), ("rotation", "Rot", "XYZ"), ("scale", "Scale", "XYZ")):
        if prop.startswith(start):
            return "%s %s" % (short, axes[index] if index < len(axes) else index)
    return prop.strip('[]"\'')


def history_rows(scene):
    out = []
    for e in reversed(load_history(scene)):
        for n, c in enumerate(e["changes"]):
            if HIST["ob"] is None or c[0] == HIST["ob"]:
                out.append((e, n, c))
    return out


def col_edges(width):
    total, x, out = sum(w for _, w in HCOLS), 0, []
    for _, w in HCOLS:
        cw = (width - BAR) * w / total
        out.append((x, cw))
        x += cw
    return out


def page_size(height):
    return max(1, int((height - TOPH) // LINE))


def thumb(count, height):
    """scrollbar thumb as (bottom y, size)"""
    track, page = height - TOPH, page_size(height)
    size = max(24, track * min(1, page / max(1, count)))
    span = max(1, count - page)
    return track - size - (track - size) * min(1, HIST["top"] / span), size


class T_args:
    pass


def draw_history():
    try:
        paint_history()
    except Exception as ex:
        ctx = bpy.context
        if ctx.area == HIST["area"]:
            text(12, 20, "History window error: %s" % ex, 12, SELBG)
        print("Rig Spreadsheet history window:", ex)


def paint_history():
    ctx = bpy.context
    if ctx.area != HIST["area"] or ctx.region.type != 'WINDOW':
        return
    W, H = ctx.region.width, ctx.region.height
    rows = history_rows(ctx.scene)
    page = page_size(H)
    HIST["top"] = max(0, min(HIST["top"], len(rows) - page))
    edges = col_edges(W)
    gpu.state.blend_set('ALPHA')
    rect(0, 0, W, H, (.11, .11, .13, 1))
    rect(0, H - TOPH, W, TOPH, HDR)
    text(8, H - 17, "Animation History  |  %d changes  |  showing: %s" % (len(rows), HIST["ob"] or "all objects"), 12)
    text(W - 100, H - 17, "Clear all", 11, SELBG)
    for (name, _), (x, cw) in zip(HCOLS, edges):
        text(x + 6, H - TOPH + 8, name + (" (filter)" if name == "Object" else ""), 11, GREY)
    for v, (e, n, c) in enumerate(rows[HIST["top"]:HIST["top"] + page]):
        ob, path, index, frame, old = c[:5]
        m = BONE_RE.match(path)
        y = H - TOPH - (v + 1) * LINE
        rect(0, y, W - BAR, LINE - 1, LBL if v % 2 else CVC)
        vals = ("%s: %s" % (ob, m.group(1)) if m else ob, e["what"], frame_label(c), channel_name(path, index),
                fmt(old), current_value(c), e.get("source", "Spreadsheet"))
        for val, (x, cw) in zip(vals, edges[:-BUTTONS]):
            text(x + 6, y + 7, val[:max(1, int(cw / 7))], 11)
        if is_hidden(c):
            dot(edges[2][0] + edges[2][1] - 8, y + LINE / 2, 4, MAGENTA)
        live = is_hidden(c) and c[5] is not None
        for label, (x, cw) in zip(("Edit", "Delete", "Remove", "Reset"), edges[-BUTTONS:]):
            if live or label in ("Remove", "Reset"):
                rect(x + 3, y + 3, cw - 6, LINE - 7, GRP)
                text(x + 8, y + 7, label, 11)
    if not rows:
        text(12, H - TOPH - 24, "No changes yet", 12)
    for x, _ in edges[1:]:
        rect(x, 0, 1, H - TOPH + 24, HDR)
    rect(W - BAR, 0, BAR, H - TOPH, HDR)
    by, size = thumb(len(rows), H)
    rect(W - BAR + 3, by, BAR - 6, size, GREY)
    gpu.state.blend_set('NONE')


def close_history():
    if HIST["handle"]:
        bpy.types.SpaceImageEditor.draw_handler_remove(HIST["handle"], 'WINDOW')
    HIST.update(area=None, window=None, handle=None, grab=False, top=0, ob=None)


class RIGSHEET_OT_history_view(bpy.types.Operator):
    bl_idname = "rigsheet.history_view"
    bl_label = "History View"

    def invoke(self, context, event):
        HIST.update(area=context.area, window=context.window, top=0, grab=False)
        HIST["handle"] = bpy.types.SpaceImageEditor.draw_handler_add(draw_history, (), 'WINDOW', 'POST_PIXEL')
        context.window_manager.modal_handler_add(self)
        context.area.tag_redraw()
        return {'RUNNING_MODAL'}

    def cancel(self, context):
        close_history()

    def modal(self, context, event):
        area = HIST["area"]
        if area is None or area.type != 'IMAGE_EDITOR':
            close_history()
            return {'FINISHED'}
        region = window_region(area)
        mx, my = event.mouse_x - region.x, event.mouse_y - region.y
        W, H, t, val = region.width, region.height, event.type, event.value
        rows = history_rows(context.scene)
        page = page_size(H)
        last = max(0, len(rows) - page)

        def scroll_to(y):
            _, size = thumb(len(rows), H)
            frac = (H - TOPH - y - size / 2) / max(1, H - TOPH - size)
            HIST["top"] = int(round(max(0, min(1, frac)) * last))

        if HIST["grab"]:
            if t == 'MOUSEMOVE':
                scroll_to(my)
            elif t == 'LEFTMOUSE' and val == 'RELEASE':
                HIST["grab"] = False
            area.tag_redraw()
            return {'RUNNING_MODAL'}
        if not (0 <= mx < W and 0 <= my < H):
            return {'PASS_THROUGH'}
        if t == 'MOUSEMOVE':
            area.tag_redraw()
            return {'PASS_THROUGH'}
        if t in {'WHEELUPMOUSE', 'WHEELDOWNMOUSE'}:
            HIST["top"] = max(0, min(last, HIST["top"] + (-3 if t == 'WHEELUPMOUSE' else 3)))
        elif t == 'LEFTMOUSE' and val == 'PRESS':
            if my >= H - 26 and mx >= W - 110:
                bpy.ops.rigsheet.clear_ask('EXEC_DEFAULT')
            elif H - TOPH <= my < H - 26 and mx < col_edges(W)[0][1]:
                names = [None] + sorted({c[0] for e in load_history(context.scene) for c in e["changes"]})
                HIST["ob"] = names[(names.index(HIST["ob"]) + 1) % len(names)] if HIST["ob"] in names else None
                HIST["top"] = 0
            elif my < H - TOPH and mx >= W - BAR:
                HIST["grab"] = True
                scroll_to(my)
            elif my < H - TOPH and mx >= col_edges(W)[-BUTTONS][0]:
                i = HIST["top"] + int((H - TOPH - my) // LINE)
                if 0 <= i < len(rows):
                    e, n, c = rows[i]
                    col = max(j for j, (x, _) in enumerate(col_edges(W)[-BUTTONS:]) if mx >= x)
                    if col == 3:
                        bpy.ops.rigsheet.reset_ask('EXEC_DEFAULT', entry=e["id"], change=n)
                    elif col == 2:
                        bpy.ops.rigsheet.remove_ask('EXEC_DEFAULT', entry=e["id"], change=n)
                    elif is_hidden(c) and c[5] is not None:
                        args = T_args()
                        if fill(args, c):
                            run = bpy.ops.rigsheet.key_edit if col == 0 else bpy.ops.rigsheet.key_delete_ask
                            run('INVOKE_DEFAULT', **vars(args))
        else:
            return {'PASS_THROUGH'}
        area.tag_redraw()
        return {'RUNNING_MODAL'}


class RIGSHEET_OT_history_open(bpy.types.Operator):
    bl_idname = "rigsheet.history_open"
    bl_label = "Open History Window"

    def execute(self, context):
        wm = context.window_manager
        if HIST["window"] is not None:
            if HIST["window"] in list(wm.windows):
                self.report({'INFO'}, "The history window is already open")
                return {'CANCELLED'}
            close_history()
        before = set(wm.windows)
        bpy.ops.wm.window_new()
        win = next(w for w in wm.windows if w not in before)
        area = win.screen.areas[0]
        area.type = 'IMAGE_EDITOR'

        def start():
            with bpy.context.temp_override(window=win, area=area, region=window_region(area)):
                bpy.ops.rigsheet.history_view('INVOKE_DEFAULT')
            return None

        bpy.app.timers.register(start, first_interval=0.1)
        return {'FINISHED'}


class RIGSHEET_OT_clear_ask(bpy.types.Operator):
    bl_idname = "rigsheet.clear_ask"
    bl_label = "Clear history"

    def execute(self, context):
        def draw(menu, ctx):
            menu.layout.label(text="The animation itself will not change.")
            menu.layout.operator("rigsheet.clear_do", text="Yes")
            menu.layout.operator("rigsheet.reset_no", text="No")

        context.window_manager.popup_menu(draw, title="Do you want to proceed?", icon='QUESTION')
        return {'FINISHED'}


class RIGSHEET_OT_clear_do(bpy.types.Operator):
    bl_idname = "rigsheet.clear_do"
    bl_label = "Clear history"
    bl_options = {'UNDO'}

    def execute(self, context):
        context.scene["rigsheet_history"] = "[]"
        if HIST["area"]:
            HIST["area"].tag_redraw()
        return {'FINISHED'}


class RIGSHEET_PT_history(bpy.types.Panel):
    bl_label = "Recent History"
    bl_idname = "RIGSHEET_PT_history"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "RigSheet"
    bl_order = 1

    def draw(self, context):
        h = load_history(context.scene)
        self.layout.label(text="%d action(s) saved" % len(h))
        self.layout.operator("rigsheet.clear_ask", text="Clear all")
        if STATE["error"]:
            self.layout.label(text=STATE["error"], icon='ERROR')
        for e in reversed(h[-3:]):
            box = self.layout.box()
            box.label(text="#%d  %s (%d)" % (e["id"], e["what"], len(e["changes"])))
            for n, c in enumerate(e["changes"][:5]):
                col = box.column(align=True)
                icon = ICONS["set"]["dot"].icon_id if is_hidden(c) and "set" in ICONS else 0
                col.label(text="%s %s  frame %s" % (c[0], channel_name(c[1], c[2]), frame_label(c)), icon_value=icon)
                col.label(text="Previous: %s   Current: %s" % (fmt(c[4]), current_value(c)))
                if is_hidden(c) and c[5] is not None:
                    row = col.row(align=True)
                    for idname, label in (("rigsheet.key_edit", "Edit"), ("rigsheet.key_delete_ask", "Delete key")):
                        row.operator_context = 'INVOKE_DEFAULT'
                        if not fill(row.operator(idname, text=label), c):
                            row.enabled = False
                row = col.row(align=True)
                op = row.operator("rigsheet.remove_ask", text="Remove")
                op.entry, op.change = e["id"], n
                op = row.operator("rigsheet.reset_ask", text="Reset to previous")
                op.entry, op.change = e["id"], n


class RIGSHEET_PT_panel(bpy.types.Panel):
    bl_label = "Rig Spreadsheet"
    bl_idname = "RIGSHEET_PT_panel"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "RigSheet"

    def draw(self, context):
        s, col = context.scene, self.layout.column()
        col.operator("rigsheet.open", text="Close" if STATE["on"] else "Open Rig Spreadsheet")
        col.prop(s, "rigsheet_show_all")
        col.prop(s, "rigsheet_all_objects")
        col.prop(s, "rigsheet_record")
        col.prop(s, "rigsheet_channel_scrub")
        col.operator("rigsheet.history_open")
        col.prop(s, "rigsheet_only_selected")
        col.prop(s, "rigsheet_isolate_scrub")
        col.prop(s, "rigsheet_mode")
        col.prop(s, "rigsheet_step")


classes = (RIGSHEET_OT_open, RIGSHEET_OT_action, RIGSHEET_OT_details, RIGSHEET_MT_rowcol,
           RIGSHEET_MT_cellcol, RIGSHEET_MT_context, RIGSHEET_OT_reset_ask, RIGSHEET_OT_reset_no,
           RIGSHEET_OT_reset_do, RIGSHEET_OT_history_view, RIGSHEET_OT_history_open, RIGSHEET_OT_clear_ask,
           RIGSHEET_OT_clear_do, RIGSHEET_OT_key_edit, RIGSHEET_OT_key_delete_ask, RIGSHEET_OT_key_delete,
           RIGSHEET_MT_hidden, RIGSHEET_OT_remove_ask, RIGSHEET_OT_remove_do, RIGSHEET_PT_panel, RIGSHEET_PT_history)


def register():
    pcoll = bpy.utils.previews.new()
    icon = pcoll.new("dot")
    icon.icon_size = (16, 16)
    icon.icon_pixels_float = [v for y in range(16) for x in range(16)
                              for v in (MAGENTA if (x - 7.5) ** 2 + (y - 7.5) ** 2 <= 30 else (0, 0, 0, 0))]
    ICONS["set"] = pcoll
    S = bpy.types.Scene
    S.rigsheet_show_all = BoolProperty(
        name="Show all values", default=False,
        update=lambda self, ctx: STATE["area"].tag_redraw() if STATE["on"] else None)
    S.rigsheet_all_objects = BoolProperty(
        name="Show all animated objects", default=False,
        update=lambda self, ctx: STATE["area"].tag_redraw() if STATE["on"] else None)
    S.rigsheet_record = BoolProperty(name="Record history", default=True)
    S.rigsheet_channel_scrub = BoolProperty(name="Scrub this channel only", default=False)
    S.rigsheet_only_selected = BoolProperty(name="Selected bones only", default=False)
    S.rigsheet_isolate_scrub = BoolProperty(name="Isolate selected rows when scrubbing", default=True)
    S.rigsheet_mode = EnumProperty(name="Drag mode", items=[("COMMON", "Set common value", ""),
                                                            ("OFFSET", "Offset each row", "")])
    S.rigsheet_step = FloatProperty(name="Drag step per pixel", default=0.05, min=0.0001, soft_max=1.0)
    for c in classes:
        bpy.utils.register_class(c)
    H = bpy.app.handlers
    H.save_pre.append(before_save)
    H.save_post.append(after_save)
    H.load_pre.append(before_load)


def unregister():
    if "set" in ICONS:
        bpy.utils.previews.remove(ICONS.pop("set"))
    before_save()
    close_history()
    H = bpy.app.handlers
    for lst, fn in ((H.save_pre, before_save), (H.save_post, after_save), (H.load_pre, before_load)):
        if fn in lst:
            lst.remove(fn)
    if STATE["handle"]:
        bpy.types.SpaceView3D.draw_handler_remove(STATE["handle"], 'WINDOW')
        STATE.update(on=False, handle=None)
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
    S = bpy.types.Scene
    del S.rigsheet_channel_scrub, S.rigsheet_record, S.rigsheet_all_objects, S.rigsheet_show_all, S.rigsheet_only_selected, S.rigsheet_isolate_scrub, S.rigsheet_mode, S.rigsheet_step
