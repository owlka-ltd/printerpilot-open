"""The name the app shows for a slicer setting, written by us.

WHY THIS IS NOT A COPY OF ORCA'S TEXT. Orca is AGPL-3.0 and its labels and tooltips are its own authored English. The
schema the hub ships (``data/orca-schema-*.facts.json``) carries none of it, so a name has to come from somewhere else.
It comes from the KEY: ``layer_height`` becomes "Layer height" (underscores to spaces, first word capitalised), with
two small tables of OUR wording for the places where that reads badly:

* ``_WORDS``: how a single word is spelled when it is an acronym or an abbreviation ("gcode" is "G-code").
* ``_OVERRIDES``: a whole name for the keys that read as nonsense however the words are spelled.

A choice's NAME (``ENUM_NAMES``) is ours too, and so is the unit symbol the app shows beside a number (it comes from
``schema.UNIT_SYMBOLS``, a closed list of symbols, never Orca's text).

A setting's EXPLANATION is deliberately absent. There is no tooltip function: we do not know what a setting does well
enough to say it, and a sentence that sounds right but is invented is worse than none. The app shows the name alone.

A schema generated on the customer's own machine from Orca's source may carry Orca's label for a key; that file is
theirs and never ships, so ``apply_labels`` leaves such a label alone and only fills the gaps.
"""
from __future__ import annotations

import re
from typing import Any

_WORDS: dict[str, str] = {
    "gcode": "G-code", "id": "ID", "ids": "IDs", "idx": "index", "num": "number of", "xy": "XY",
    "3mf": "3MF", "stl": "STL", "stls": "STLs", "sla": "SLA", "mmu": "MMU", "ams": "AMS", "hrc": "HRC",
    "efc": "EFC", "pwm": "PWM", "ssl": "SSL", "bbl": "BBL", "zaa": "ZAA", "url": "URL",
    "x": "X", "y": "Y", "z": "Z", "e": "E",
}

# Keys whose name is nonsense even with the words spelled out, or that carry a number that must read as a fraction.
_OVERRIDES: dict[str, str] = {
    "overhang_1_4_speed": "Overhang speed, 1/4 supported",
    "overhang_2_4_speed": "Overhang speed, 2/4 supported",
    "overhang_3_4_speed": "Overhang speed, 3/4 supported",
    "overhang_4_4_speed": "Overhang speed, 4/4 supported",
    "layer_num": "Layer number",
    "is_infill_first": "Infill printed first",
    "datadir": "Data directory",
    "outputdir": "Output directory",
    "logfile": "Log file",
    "zhop": "Z hop",
    "print_time_sec": "Print time in seconds",
    "curr_bed_type": "Current bed type",
    "uptodate": "Up to date",
    "uptodate_filaments": "Filaments up to date",
    "uptodate_settings": "Settings up to date",
    "eng_plate_temp": "Engineering plate temperature",
    "eng_plate_temp_initial_layer": "Engineering plate temperature, initial layer",
    "printhost_apikey": "Print host API key",
    "printhost_cafile": "Print host CA file",
    "print_host_webui": "Print host web page",
    "long_retractions_when_ec": "Long retraction on extruder change",
    "retraction_distances_when_ec": "Retraction distance on extruder change",
}

# OUR NAMES FOR EVERY CHOICE. The schema carries a choice's VALUE (``tree(auto)``), which is what Orca reads, and none of
# Orca's labels for it, so the settings screen showed the raw value. These are our own words for each one. A value not
# listed reads as its own words (``_value_words``), so a new Orca release degrades to the old behaviour rather than to a
# blank. ``test_every_choice_in_the_schema_has_a_name`` fails when a release adds one we have not named.
_SURFACE = {
    "monotonic": "Monotonic", "monotonicline": "Monotonic lines", "rectilinear": "Rectilinear",
    "alignedrectilinear": "Aligned rectilinear", "concentric": "Concentric", "hilbertcurve": "Hilbert curve",
    "archimedeanchords": "Archimedean chords", "octagramspiral": "Octagram spiral", "spiralinset": "Spiral inwards",
}
_LIFT = {"Auto Lift": "Automatic", "Normal Lift": "Straight up", "Slope Lift": "Sloped", "Spiral Lift": "Spiral"}
_LIFT_WHERE = {"All Surfaces": "Everywhere", "Top Only": "Only above top surfaces", "Bottom Only": "Only above bottom surfaces",
               "Top and Bottom": "Above top and bottom surfaces"}
_NOZZLE_VOLUME = {"Standard": "Standard", "High Flow": "High flow", "Hybrid": "Hybrid", "TPU High Flow": "High flow for TPU",
                  "E3D High Flow": "E3D high flow", "Extra High Flow": "Extra high flow"}
_FILL_ORDER = {"default": "Default", "outward": "From the middle outwards", "inward": "From the edge inwards"}
_LAYER_ORDER = {"Auto": "Automatic", "Customize": "Choose it myself"}
ENUM_NAMES: dict[str, dict[str, str]] = {
    # New in OrcaSlicer 2.5.1.
    "adaptive_infill_gradient": {"linear": "Linear", "quadratic": "Quadratic", "exponential": "Exponential"},
    "adaptive_infill_mode": {"disabled": "Off", "distance_warp": "Distance warp", "smooth_blend": "Smooth blend",
                             "stepped_shells": "Stepped shells", "lobes": "Lobes", "normal_z": "Surface direction, Z",
                             "normal_y": "Surface direction, Y", "normal_x": "Surface direction, X"},
    "bed_exclude_volume_mode": {"shared": "The same for every nozzle", "toolhead_offset": "Moves with each nozzle's offset",
                                "per_extruder": "Set for each extruder"},
    "belt_slice_rotation": {"none": "None", "x": "X", "y": "Y", "z": "Z"},
    "bottom_surface_fill_order": _FILL_ORDER, "top_surface_fill_order": _FILL_ORDER,
    "center_of_surface_pattern": {"each_surface": "Each surface", "each_model": "Each object",
                                  "each_assembly": "Each group of joined objects"},
    "enable_arc_fitting": {"disabled": "Off", "enabled": "On", "sparse_infill": "Infill only"},
    "extruder_nozzle_volume_type": _NOZZLE_VOLUME,
    "fan_direction": {"undefine": "Not set", "left": "Left", "right": "Right", "both": "Both sides"},
    "imex_tool_layout": {"front-left": "Front left", "front-right": "Front right", "rear-left": "Back left",
                         "rear-right": "Back right"},
    "imex_viz_theme": {"standard": "Standard", "deuteranopia": "For red-green colour blindness",
                       "tritanopia": "For blue-yellow colour blindness", "high_contrast": "High contrast"},
    "prime_volume_mode": {"Default": "Default", "Saving": "Use less filament", "Fast": "Faster"},
    "toolchange_ordering": {"default": "Default", "cyclic": "Take turns"},
    "top_surface_expansion_direction": {"inward_and_outward": "Inwards and outwards", "inward": "Inwards",
                                        "outward": "Outwards"},
    "bed_temperature_formula": {"by_first_filament": "From the first filament", "by_highest_temp": "From the hottest filament"},
    "bottom_surface_pattern": _SURFACE, "top_surface_pattern": _SURFACE, "internal_solid_infill_pattern": _SURFACE,
    "brim_type": {"auto_brim": "Automatic (only where needed)", "brim_ears": "Ears at the corners", "painted": "Where painted",
                  "outer_only": "Outside only", "inner_only": "Inside holes only", "outer_and_inner": "Outside and inside",
                  "no_brim": "No brim", "leading_edge_only": "Leading edge only"},
    "counterbore_hole_bridging": {"none": "None", "partiallybridge": "Partial bridge", "sacrificiallayer": "Sacrificial layer"},
    "curr_bed_type": {"Cool Plate": "Cool plate", "Engineering Plate": "Engineering plate", "High Temp Plate": "High-temperature plate",
                      "Textured PEI Plate": "Textured PEI plate", "Textured Cool Plate": "Textured cool plate",
                      "Supertack Plate": "Supertack plate"},
    "default_nozzle_volume_type": _NOZZLE_VOLUME, "nozzle_volume_type": _NOZZLE_VOLUME,
    "display_orientation": {"landscape": "Landscape", "portrait": "Portrait"},
    "dont_filter_internal_bridges": {"disabled": "Filter them (fewer bridges)", "limited": "Filter some",
                                     "nofilter": "Keep every one"},
    "draft_shield": {"disabled": "Off", "enabled": "On"},
    "enable_extra_bridge_layer": {"disabled": "Off", "external_bridge_only": "Outer bridges only",
                                  "internal_bridge_only": "Inner bridges only", "apply_to_all": "All bridges"},
    "enable_power_loss_recovery": {"printer_configuration": "As the printer is set up", "enable": "On", "disable": "Off"},
    "ensure_vertical_shell_thickness": {"none": "Off", "ensure_critical_only": "Only where it matters most",
                                        "ensure_moderate": "Moderate", "ensure_all": "Everywhere"},
    "extruder_type": {"Direct Drive": "Direct drive", "Bowden": "Bowden"},
    "filament_map_mode": {"Auto For Flush": "Automatic, least purging", "Auto For Match": "Automatic, match the colours",
                          "Manual": "Choose it myself", "Nozzle Manual": "Choose the nozzle myself", "Default": "Default"},
    "filament_retract_lift_enforce": _LIFT_WHERE, "retract_lift_enforce": _LIFT_WHERE,
    "filament_z_hop_types": _LIFT, "z_hop_types": _LIFT,
    "first_layer_sequence_choice": _LAYER_ORDER, "other_layers_sequence_choice": _LAYER_ORDER,
    "fuzzy_skin": {"none": "Off", "external": "Outside walls", "hole": "Inside holes", "all": "Outside walls and holes",
                   "allwalls": "Every wall", "disabled_fuzzy": "Off"},
    "fuzzy_skin_mode": {"displacement": "Move the wall", "extrusion": "Vary the extrusion", "combined": "Both"},
    "fuzzy_skin_noise_type": {"classic": "Classic (random)", "perlin": "Perlin", "billow": "Billow",
                              "ridgedmulti": "Ridged", "voronoi": "Voronoi", "ripple": "Ripple"},
    "gap_fill_target": {"everywhere": "Everywhere", "topbottom": "Top and bottom surfaces only", "nowhere": "Nowhere"},
    "gcode_flavor": {"marlin": "Marlin (legacy)", "klipper": "Klipper", "reprapfirmware": "RepRapFirmware",
                     "repetier": "Repetier", "marlin2": "Marlin 2"},
    "input_shaping_type": {"Default": "Printer's own setting", "Disable": "Off"},
    "ironing_pattern": {"rectilinear": "Rectilinear", "concentric": "Concentric"},
    "support_ironing_pattern": {"rectilinear": "Rectilinear", "concentric": "Concentric"},
    "ironing_type": {"no ironing": "Off", "top": "Every top surface", "topmost": "Topmost surface only",
                     "solid": "Every solid surface"},
    "material_print_speed": {"slow": "Slow", "fast": "Fast"},
    "nozzle_type": {"undefine": "Not set", "hardened_steel": "Hardened steel", "stainless_steel": "Stainless steel",
                    "tungsten_carbide": "Tungsten carbide", "brass": "Brass"},
    "print_order": {"default": "Default", "as_obj_list": "In the order of the object list",
                    "best_of": "Shortest path", "snake": "Back and forth"},
    "print_sequence": {"by layer": "All objects layer by layer", "by object": "One object at a time"},
    "printer_structure": {"undefine": "Not set", "corexy": "CoreXY", "i3": "Bed-slinger (i3)", "hbot": "H-bot",
                          "delta": "Delta"},
    "printer_technology": {"FFF": "Filament (FFF)", "SLA": "Resin (SLA)"},
    "printhost_authorization_type": {"key": "API key", "user": "User name and password"},
    "seam_position": {"nearest": "Nearest", "aligned": "Aligned", "aligned_back": "Aligned, at the back",
                      "back": "Back", "random": "Random"},
    "seam_slope_type": {"none": "Off", "external": "Outside walls only", "all": "Every wall"},
    "skirt_type": {"combined": "One around everything", "perobject": "One per object"},
    "slicing_mode": {"regular": "Regular", "even_odd": "Even-odd (for overlapping shells)", "close_holes": "Close holes"},
    "sparse_infill_pattern": {
        "rectilinear": "Rectilinear", "alignedrectilinear": "Aligned rectilinear", "zigzag": "Zig-zag",
        "crosszag": "Cross zig-zag", "lockedzag": "Locked zig-zag", "line": "Lines", "grid": "Grid",
        "triangles": "Triangles", "tri-hexagon": "Tri-hexagon", "cubic": "Cubic", "adaptivecubic": "Adaptive cubic",
        "quartercubic": "Quarter cubic", "supportcubic": "Support cubic", "lightning": "Lightning",
        "honeycomb": "Honeycomb", "3dhoneycomb": "3D honeycomb", "lateral-honeycomb": "Lateral honeycomb",
        "lateral-lattice": "Lateral lattice", "crosshatch": "Cross hatch", "tpmsd": "TPMS-D", "tpmsfk": "TPMS-FK",
        "gyroid": "Gyroid", "concentric": "Concentric", "hilbertcurve": "Hilbert curve",
        "archimedeanchords": "Archimedean chords", "octagramspiral": "Octagram spiral"},
    "support_base_pattern": {"default": "Default", "rectilinear": "Rectilinear", "rectilinear-grid": "Rectilinear grid",
                             "honeycomb": "Honeycomb", "lightning": "Lightning", "hollow": "Hollow"},
    "support_interface_pattern": {"auto": "Automatic", "rectilinear": "Rectilinear", "concentric": "Concentric",
                                  "rectilinear_interlaced": "Rectilinear, interlaced", "grid": "Grid",
                                  "spiralinset": "Spiral inwards"},
    "support_pillar_connection_mode": {"zigzag": "Zig-zag", "cross": "Cross", "dynamic": "Dynamic"},
    "support_style": {"default": "Default", "grid": "Grid", "snug": "Snug", "organic": "Organic",
                      "tree_slim": "Tree, slim", "tree_strong": "Tree, strong", "tree_hybrid": "Tree, hybrid"},
    "support_type": {"normal(auto)": "Normal, placed automatically", "tree(auto)": "Tree, placed automatically",
                     "normal(manual)": "Normal, only where painted", "tree(manual)": "Tree, only where painted"},
    "thumbnails_format": {"PNG": "PNG", "JPG": "JPEG", "QOI": "QOI", "BTT_TFT": "BTT TFT screen", "COLPIC": "ColPic"},
    "timelapse_type": {"0": "Traditional", "1": "Smooth (with a wipe tower)"},
    "wall_direction": {"ccw": "Anticlockwise", "cw": "Clockwise"},
    "wall_generator": {"classic": "Classic", "arachne": "Arachne (variable width)"},
    "wall_sequence": {"inner wall/outer wall": "Inner walls first", "outer wall/inner wall": "Outer wall first",
                      "inner-outer-inner wall": "Inner, outer, then inner"},
    "wipe_tower_type": {"type1": "Type 1", "type2": "Type 2"},
    "wipe_tower_wall_type": {"rectangle": "Rectangle", "cone": "Cone", "rib": "Ribbed"},
    "material_type": {"Tough": "Tough", "Flexible": "Flexible", "Casting": "Casting", "Dental": "Dental",
                      "Heat-resistant": "Heat-resistant"},
    "overhang_fan_threshold": {"0%": "Every overhang (0%)", "10%": "10%", "25%": "25%", "50%": "50%", "75%": "75%",
                               "95%": "95%"},
}

# Choices whose values are NUMBERS or SUGGESTIONS, not names: they read as themselves and need no entry.
_NUMERIC_CHOICES = frozenset({"infill_anchor", "infill_anchor_max", "prime_tower_brim_width",
                              "support_interface_bottom_layers", "support_interface_top_layers", "host_type"})


def _value_words(value: str) -> str:
    s = value.replace("_", " ").strip()
    return s[:1].upper() + s[1:] if s else value


def choice_name(key: str, value: str) -> str:
    """Our name for one choice of one setting; an unknown one reads as its own words."""
    return ENUM_NAMES.get(key, {}).get(value) or (value if key in _NUMERIC_CHOICES else _value_words(value))


# OUR TITLES FOR ORCA'S DIALOG LAYOUT. The schema says where Orca's own settings dialog shows each setting, as
# identifiers (``page`` "process.quality", ``group`` "seam"; schema.parse_layout). These are the words a person reads,
# written by us. ``test_every_page_and_group_has_a_title`` fails when an Orca release adds one we have not titled.
_KIND_TITLES = {"process": "Print", "filament": "Filament", "machine": "Printer"}
PAGE_TITLES: dict[str, str] = {
    "process.quality": "Quality", "process.strength": "Strength", "process.speed": "Speed", "process.support": "Support",
    "process.multimaterial": "Several filaments", "process.others": "Other",
    "filament.filament": "Filament", "filament.cooling": "Cooling", "filament.setting-overrides": "Retraction for this filament",
    "filament.advanced": "Filament G-code", "filament.multimaterial": "Several filaments",
    "filament.dependencies": "Which printers it suits", "filament.notes": "Notes",
    "machine.basic-information": "The machine", "machine.extruder": "Extruder", "machine.motion-ability": "Motion limits",
    "machine.machine-g-code": "Printer G-code", "machine.multimaterial": "Several filaments", "machine.notes": "Notes",
}
GROUP_TITLES: dict[str, str] = {
    "acceleration": "Acceleration", "acceleration-limitation": "Acceleration limits", "accessory": "Accessories",
    "adaptive-bed-mesh": "Adaptive bed mesh", "advanced": "Advanced", "auxiliary-part-cooling-fan": "Auxiliary fan",
    "basic-information": "Basics", "bed-temperature": "Bed temperature", "belt-printer": "Belt printer",
    "belt-purge-tower": "Belt purge tower", "filament-for-supports": "Support filament",
    "idex-iqex-configuration": "Independent print heads", "machine-frame-transforms": "Machine frame",
    "plugin-configuration": "Plug-ins", "slicing-pipeline-plugin": "Slicing plug-in",
    "before-layer-change-g-code": "G-code before each layer change", "bridging": "Bridges", "brim": "Brim",
    "change-extrusion-role-g-code": "G-code when the feature changes", "change-filament-g-code": "G-code to change filament",
    "clumping-detection-g-code": "G-code for clump detection", "compatible-printers": "Printers it suits",
    "compatible-process-profiles": "Print profiles it suits", "cooling-fan": "Cooling fan",
    "cooling-for-specific-layer": "Cooling for the first layers", "exhaust-fan": "Exhaust fan",
    "extruder-clearance": "Room around the extruder", "filament-end-g-code": "G-code when this filament ends",
    "filament-for-features": "Which filament prints what", "filament-start-g-code": "G-code when this filament starts",
    "file-header-g-code": "G-code at the top of the file", "first-layer-speed": "First layer speed",
    "flow-ratio-and-pressure-advance": "Flow and pressure advance", "flush-options": "Purging",
    "fuzzy-skin": "Fuzzy skin", "g-code-output": "G-code output", "infill": "Infill", "ironing": "Ironing",
    "jerk-limitation": "Jerk limits", "jerk-xy": "Jerk", "junction-deviation": "Junction deviation",
    "layer-change-g-code": "G-code at each layer change", "layer-height": "Layer height",
    "layer-height-limits": "Layer height limits", "line-width": "Line width", "machine-end-g-code": "End G-code",
    "machine-start-g-code": "Start G-code", "multi-filament": "Several filaments", "notes": "Notes",
    "ooze-prevention": "Stopping ooze", "other-layers-speed": "Speed after the first layer",
    "overhang-speed": "Overhang speed", "overhangs": "Overhangs", "part-cooling-fan": "Part cooling fan",
    "pause-g-code": "G-code to pause", "position": "Position", "post-processing-scripts": "Post-processing scripts",
    "precision": "Precision", "prime-tower": "Prime tower", "print-chamber-temperature": "Chamber temperature",
    "print-temperature": "Nozzle temperature", "printable-space": "Printable area",
    "printing-by-object-g-code": "G-code between objects", "raft": "Raft",
    "resonance-compensation": "Resonance compensation", "retraction": "Retraction",
    "retraction-when-switching-material": "Retraction when changing filament", "seam": "Seam",
    "single-extruder-multi-material-parameters": "One nozzle, several filaments",
    "single-extruder-multi-material-setup": "One nozzle, several filaments: setup", "skirt": "Skirt",
    "special-mode": "Special modes", "speed-limitation": "Speed limits", "support": "Support",
    "support-filament": "Support filament", "support-ironing": "Ironing the support", "template-custom-g-code": "Template G-code",
    "timelapse-g-code": "Timelapse G-code",
    "tool-change-parameters-with-multi-extruder-mm-printers": "Tool changes, several extruders",
    "tool-change-parameters-with-single-extruder-mm-printers": "Tool changes, one extruder",
    "top-bottom-shells": "Top and bottom shells", "travel-speed": "Travel speed", "tree-supports": "Tree supports",
    "volumetric-speed-limitation": "Flow limit", "wall-generator": "How walls are made", "walls": "Walls",
    "walls-and-surfaces": "Walls and surfaces", "wipe-tower": "Wipe tower", "wipe-tower-parameters": "Wipe tower settings",
    "z-contouring": "Z contouring", "z-hop": "Z hop",
}


def page_title(page: str) -> str:
    """"Print: Quality" for "process.quality". The kind comes first so the three dialogs' pages stay together."""
    kind, _, _ = page.partition(".")
    name = PAGE_TITLES.get(page) or _value_words(page.partition(".")[2].replace("-", " "))
    return f"{_KIND_TITLES.get(kind, _value_words(kind))}: {name}"


def group_title(group: str) -> str:
    return GROUP_TITLES.get(group) or _value_words(group.replace("-", " "))


_CODE_LIKE = re.compile(r"^[a-z]\d+$")           # m73 -> M73


def _naive(key: str) -> str:
    words = [w for w in key.split("_") if w]
    if not words:
        return key
    s = " ".join(words)
    return s[:1].upper() + s[1:]


def label_for(key: str) -> str:
    """A readable name for ``key``. Always returns something: an unknown key reads as its own words."""
    if key in _OVERRIDES:
        return _OVERRIDES[key]
    out = []
    for w in key.split("_"):
        if not w:
            continue
        if w in _WORDS:
            out.append(_WORDS[w])
        elif _CODE_LIKE.match(w):
            out.append(w.upper())
        else:
            out.append(w)
    if not out:
        return key
    s = " ".join(out)
    return s[:1].upper() + s[1:]


def apply_labels(schema: Any, ours: dict[str, str] | None = None) -> Any:
    """Give every setting without a label one of ours. Never touches a tooltip, and never overwrites a label.

    ``ours`` is names we have already written by hand (the intent map's, for the settings an AI may change); they read
    better than anything derived, so they come before it."""
    ours = ours or {}
    for key, d in schema.keys.items():
        if not d.label:
            d.label = label_for(key) if key in _OVERRIDES else (ours.get(key) or label_for(key))
        # A choice's name and a setting's unit, both ours (see ENUM_NAMES and schema.UNIT_SYMBOLS). They go into the
        # fields every app already reads (`enum_labels`, `sidetext`), so a phone already in the customer's hands shows
        # them without an update. Only filled where empty: a schema built on the customer's own Mac keeps Orca's.
        if d.enum_values and not d.enum_labels:
            d.enum_labels = [choice_name(key, v) for v in d.enum_values]
        if not d.sidetext and getattr(d, "unit", None):
            d.sidetext = d.unit
        # WHERE ORCA SHOWS IT. `category` is the section every app already groups by, so a setting Orca's dialog places
        # goes into that page's section ("Print: Quality") instead of "More print settings"; `group_title` names the
        # group on that page, for an app that draws Orca's groups. A setting Orca's dialog never shows keeps its old one.
        if getattr(d, "page", None):
            d.category = page_title(d.page)
            if getattr(d, "group", None):
                d.group_title = group_title(d.group)
    return schema


def override_report() -> dict[str, Any]:
    """What the override tables change relative to the plain 'underscores to spaces' rule, for review."""
    return {"overrides": dict(_OVERRIDES), "words": dict(_WORDS)}


def differs_from_plain(keys) -> list[str]:
    """The keys among ``keys`` whose name is not just underscores-to-spaces."""
    return sorted(k for k in keys if label_for(k) != _naive(k))
