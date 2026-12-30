# The prime tower: a limit on its shape, and skipping it

A tower about 1 cm thick and over 20 cm high came loose beside a two-colour ball on a Snapmaker U1.

## The limit

**Height divided by the thinnest side: at most 6, and at most 5 in a flexible filament (TPU, TPE, PEBA, EVA).** The worst height
decides, so ribs that taper upwards are judged where they are thin. The brim does not count. A tower 15 mm tall or less passes.

| | height | thinnest side | ratio | |
|---|---|---|---|---|
| The ball's tower, sliced with OrcaSlicer 2.4.2 | 217 mm | 11.5 mm | 18.8 | came loose at 167 mm |
| The slicers' own table for a 100 / 250 / 350 mm tower | | 20 / 40 / 60 mm | 5.0 / 6.25 / 5.8 | |
| The same ball re-sliced | 218 mm | 46 mm | 4.7 | not printed yet |

**This is a judgement, not a test result.** 6 is about what OrcaSlicer and Bambu Studio aim for themselves. 5 for flexible filament
is a guess on the safe side. No tower has been broken on purpose to find the real number. Change it in one place:
`LIMIT` and `LIMIT_FLEXIBLE` in `hub/printerpilot_hub/slicer/tower_shape.py`.

## Where it is applied

| Route | What happens |
|---|---|
| Anything the hub slices (Make, chat, queue), either slicer | The finished G-code is measured. Too thin: sliced again with longer ribs and a wider brim, up to three times, measured each time, and the result says so. No room for a thick one: refused in words, nothing kept. |
| A ready-made file sent through the queue | The check before a send stops it. "Send anyway" passes it. |
| A file already on a printer | The first start is refused in words. Starting it again within 15 minutes prints it. |

Slicing first and measuring after costs a second slice when a tower is too thin. It cannot be worked out beforehand: a tower is
only as tall as the last colour change.

**Not covered:** a print started on the printer's own screen or from another program; a file too big to read back in 13 minutes;
and a tower that comes loose for another reason, such as a dirty plate.

## Skipping the tower

**Snapmaker U1: yes.** The tower is listed as "Prime Tower" beside the parts. Skipped, the printer still swaps heads, heats, lifts and
refills the nozzle where the tower stood; only the tower's plastic is left out. The refill (10 mm of filament a swap) then lands loose
at that spot, which is clear of every part. `slicer/skippable_tower.py` says how.

Checked by running real files through the U1's published firmware code (skip handling and filament bookkeeping) at 24 moments in and
between head swaps: no part line changed, and no part started with an unfilled nozzle. **Not checked: a real print with the tower
skipped on a real U1.**

It also put right something nobody had noticed: OrcaSlicer prints the tower inside whichever part came before it, so skipping that part
dropped about half of the tower as well.

**Standard Klipper printers (Sovol SV08 Max): not offered.** With one nozzle the tower also clears out the last colour.

**Bambu Lab A1 and H3C: no.** Their printers skip by a number the slicer gives each part, and neither slicer gives the tower one. Nobody
has tried adding one, and on the A1 the tower is what keeps the colours apart.

## Is a tower needed on a printer with a head per colour?

Not to keep colours apart: they never share a nozzle. It cleans the first centimetre after a head has been waiting, which on the U1 can
drip or start late. So it stays on, and the customer can switch it off.
