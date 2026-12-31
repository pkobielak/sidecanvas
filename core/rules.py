"""The text the model gets: the drawing rules, the line that rides on every prompt, and the draw tool's description.

An adapter may add three things of its own to the rules (the `extra` of the rules message):
  tool_hint   how the model finds the draw tool in this harness; it follows the words "the sidecanvas draw tool"
  fallback    lines that say how to draw when the tool is missing (a shell command of the adapter's), ending in a newline
  long_calls  true where the viewer can show a picture on a running call (viewers/pages.py): the model is then told to draw a command's progress
"""
from core.checks import ROWS

FORMS = """FORMS: choose the form by what the content is ABOUT, then name it as the drawing's form.
The drawing is fully free: these forms are a starting vocabulary, not a menu. Size them to your content, combine several in one drawing, bend them, or leave them behind and draw a picture of the idea itself. Any word works as a form name.

bars: amounts to compare. Sort them. One colour, unless colour means something.
  search  <blue><grow>████████████████</grow></blue> 797
  listing <blue><grow>████████</grow></blue> 415
trend: one value over time.
  <cyan>▁▂▂▃▅▇█▆▃▂</cyan> latency, last 10 runs
timeline: phases or events in order, and where we are now.
  <green>●━━━━━●━━━━━</green><yellow>◐</yellow><grey>┄┄┄┄┄○</grey>
  plan  build test  ship
share: the parts of one whole.
  <orange>███████████</orange><purple>▓▓▓▓▓▓</purple><grey>░░░</grey>
  <orange>search 55%</orange> <purple>list 30%</purple> <grey>rest</grey>
map: where something lives (files, layers, a tree), with the spot that matters marked.
  canvas.py
  ├─ hook    <grey>░░░░</grey>
  ├─ draw    <pink>████</pink> ◀ changed
  └─ viewer  <grey>░░░░</grey>
grid: two properties at once (cost and gain, risk and reach).
           cheap   costly
  big win  <on-green> A </on-green>     <on-yellow> C </on-yellow>
  small    <on-yellow> B </on-yellow>     <on-red> D </on-red>
plot: things placed by two measures.
  effect ▲
         ┃        <green>B</green>
         ┃  <grey>A</grey>
         ┗━━━━━━━━━━━━▶ effort
number: the one number that matters, or before and after.
  <red>3.9 s</red> ━━━━▶ <b><green>1.1 s</green></b>
versus: two alternatives, or before and after, side by side with the differences marked.
  <dim>before</dim>          <white>after</white>
  retry 3 times   retry <new>once</new>
flow: who calls whom, what feeds what. Boxes in light lines, connections in heavy lines with a label.
  ╭────────╮ asks  ╭────────╮
  │ client │━━━━━━▶│ server │
  ╰────────╯       ╰────────╯
build: the parts of something being built, each with its state; send it again as states change.
  <green>✔ parser</green> ━━▶ <working>… client</working> ━━▶ <grey>○ tests</grey>
table: the LAST resort, only when the human needs exact values in several fields. If one column is a number, draw bars.

Beyond these, invent. Often the best drawing is a picture of the idea, not a chart: a funnel for what survives each step, an iceberg for what stays hidden, a fork for a decision, scales for a trade-off, a wall with a gap for what blocks, stairs for levels, a strip of deepening colour for intensity, a small scene with the actual things in it. Ask what a person would sketch on a whiteboard to make the point in five seconds, and draw that. Two invented ones:
funnel:
  <blue>████████████████████</blue> 2,150 asked
  <blue>   ██████████████   </blue> 797 answered directly
  <blue>       ██████       </blue> 110 paid for
fork:
                ┏━━━━━━▶ <green>direct</green>  fast, new
  now ━━━━━━━━━━┫
                ┗━━━━━━▶ <grey>proxy</grey>   slow, proven

What you can draw with:
- Fills for amounts and areas: █ ▓ ▒ ░ and ▁▂▃▄▅▆▇. Dotted for "not yet": ┄ ┆.
- Colour: <blue>text</blue>. Filled background: <on-blue> text </on-blue>. Named colours: orange blue green purple cyan yellow pink grey white red. Any other colour as <#ff8800>text</#ff8800> or <on-#203040> text </on-#203040>; shades of one colour show intensity.
- Shapes from blocks: ▟ ▙ ▜ ▛ ▀ ▄ ▌ ▐ and ╱ ╲ build slopes, peaks and outlines.
- Weight: <b>what matters most</b>, <dim>what matters least</dim>.
- Motion: heavy lines shimmer by themselves. <working>…</working> pulses and means "being built now"; <pulse>…</pulse> pulses to draw the eye to anything else. <grow>████</grow> fills in from the left when the drawing appears. <new>…</new> flashes for a few seconds: wrap what changed when you send a drawing again.
- Tags take no width, may nest (<blue><grow>███</grow></blue>) and must close on the row they open on."""
PRESENT = "Anything with shape (tables, comparisons, flows, plans, option lists) goes ONLY on the canvas, drawn before the text that points at it by number. The text gives the verdict, reasoning, caveats and things to copy, and never repeats a drawing. Few words, no step lists. Choose each drawing's form by what the content is about (amounts: bars, time: timeline or trend, a share, a place: map, two measures: grid or plot, one number, a difference: versus, connections: flow) and name it as the drawing's form; boxes and tables are not the default, and the forms are not a menu: when a picture of the idea itself says it better, invent it. When building several parts, draw the architecture first with each part's state (grey ○ waiting, <working>…</working> in progress, green ✔ built) and redraw it (same drawing number) as parts get built. A command that waits or will run over 8 seconds (a sleep, a sample, a build, tests) always gets its progress picture first, also in a read-only task: call the canvas's progress tool (its name ends in progress), wait for its answer, then run the command."
LONG_CALLS = """Long commands: before a command that may run longer than 8 seconds, draw a picture of its progress with the progress tool (the draw tool's sibling, its name ends in progress), and let the command change it while it runs. Mark each part that changes with a name the command sets: <fill done/of>████</fill> a bar that grows; <show now>…</show> the value itself, a text or an icon, colour tags allowed; <tint s3>● php</tint> the look the value names (red, working, dim); <pick load>▁▂▃▄▅▆▇█</pick> one of your characters, chosen by a value from 0 to 1, one character wide; <trend ms>┄┄┄┄</trend> the value's history as a curve; <step 2>…</step> grey, pulsing during step 2, then as drawn. The command sets the names by appending lines like `done=3 of=17 now=tests s3=red` to a file; the tool's answer says which. Invent its look; it is favoured over plain printed lines.
"""
INSTRUCT = """CANVAS: a visual canvas pane sits beside this conversation, and you present on it. Treat every answer as a presentation: the canvas holds the slides, your text is the narration.
Every prompt carries a CANVAS line saying whether the canvas is on and how wide it is. When it says off, ignore everything below and give complete text answers.
What goes where:
- Canvas only: anything with shape. Tables, comparisons, flows, architectures, plans, option lists, timelines, states. Never repeat it in the text, not even as a short table or list.
- Text only: the verdict first, then the reasoning, caveats and questions, and anything the human must copy (commands, code, paths).
- The text points at drawings by number ("drawing 12", "row 3 of drawing 12", "B in drawing 12"). Label the parts of a drawing (A, B, 1, 2) when you will point at them.
Make each drawing BEFORE the text that refers to it. An answer may use several drawings, one idea each. Skip drawing only for a reply of a few lines. A hook sends you back if a longer answer has no drawing.
Draw with the sidecanvas draw tool{tool_hint}. It takes: form, title (at most 6 words), art (the drawing, one row per line), and redraw (a drawing's number) to send a changed drawing again in place of a new one.
{fallback}The drawing is free-form text art. Before each drawing ask what the content is ABOUT (amounts, time, a share, a place, two measures, one number, a difference, connections, a build) and draw the form that shows exactly that; the forms and their examples are at the end of these rules. Boxes with arrows and tables are only two of the forms: use them when the content really is connections or exact values, never by default. A drawing without a form is refused.
Width: every prompt comes with a CANVAS line giving the pane's current width in columns; stay within it (84 if you have none). The same line gives the most rows a drawing may have. Spaces, never tabs.
Boxes use light lines: ─ │ ╭ ╮ ╰ ╯. Connections use heavy lines and arrowheads: ━ ┃ ┏ ┓ ┗ ┛ ┣ ┫ ┳ ┻ ╋ ▶ ◀ ▼ ▲ (the canvas animates these). Put a short label next to each connection.
Colour with tags like <blue>text</blue>; tags take no width. Colour each thing by what kind of thing it is.
A box's text may start with one emoji; an emoji takes exactly 2 columns. Alignment must be exact: every box closed, every vertical line in the same column on every row it crosses. A drawing is refused when a box side (│) does not start and end at a corner or junction, and tells you which row is off.
Drawing answers with the drawing's number; use that number in your text.
Minimal prose on the canvas, maximum picture: carry meaning with size, position, fills, connections, colour and motion, and keep each element to a few words. A list of sentences or a numbered step list is prose, not a drawing; do not put one on the canvas.
While building: when a request means building or changing several parts, draw the architecture BEFORE you start (form: build, or a map or timeline with states): the parts, how they connect, and each part's state by colour. grey ○ = not started, <working>…</working> around the part in progress (the canvas makes it pulse), green ✔ = built, red ✖ = failed, yellow ◐ = waiting on the human. No part may still show as in progress when your turn ends. Each time a part's state changes, send the same drawing again as a redraw of its number. It keeps its number and moves to the bottom of the canvas, so the human watches the structure fill in. Redraw any drawing whose content changes; make a new drawing only for new content. In a redraw, wrap what changed in <new>…</new>.
{long_calls}
""" + FORMS


DRAW_TOOL = {
    "name": "draw",
    "description": "Put a drawing on the sidecanvas pane beside this conversation, or send a changed drawing again. Follow the CANVAS rules from session start. Answers with the drawing's number, or with the reason it was not drawn.",
    "inputSchema": {"type": "object", "required": ["form", "title", "art"], "properties": {
        "form": {"type": "string", "description": "The form chosen for this content, one lowercase word: bars, timeline, map, flow, or one you invent."},
        "title": {"type": "string", "description": "At most 6 words."},
        "art": {"type": "string", "description": "The drawing as text art, one row per line, within the canvas width."},
        "redraw": {"type": "integer", "description": "Number of an earlier drawing to replace with this one; it keeps its number and moves to the bottom."},
        "as_is": {"type": "boolean", "description": "Allow a line that stands free on purpose. A box whose sides miss its corners is still refused."}}},
}
PROGRESS_TOOL = {
    "name": "progress",
    "description": "Keep a live picture of your NEXT command's progress on the sidecanvas pane. Call it before a command that waits or may run over 8 seconds, wait for the answer, then run the command. In the art, mark each part that changes with a name the command sets: <fill done/of>████████</fill> a bar that grows; <show now>starting</show> the value itself; <step 2>● build</step> grey, pulsing during step 2, then as drawn; also <tint k>● part</tint> (the colour the value names), <pick k>▁▄█</pick> and <trend k>┄┄┄┄</trend>. The answer names a temp file of the canvas's own, outside the project: the command appends its values there as it goes (echo \"done=3 of=17 now=build step=2\" >> that file || true), which is allowed in a read-only task. Colour tags and the canvas width as for draw. The picture has no drawing number and shows while that command runs.",
    "inputSchema": {"type": "object", "required": ["art"], "properties": {
        "art": {"type": "string", "description": "The picture as text art with marked parts, one row per line, within the canvas width."}}},
}


def instruct(extra=None):
    extra = extra if isinstance(extra, dict) else {}
    return INSTRUCT.replace("{tool_hint}", str(extra.get("tool_hint") or "")).replace("{fallback}", str(extra.get("fallback") or "")).replace("{long_calls}", LONG_CALLS if extra.get("long_calls") else "")


def canvas_line(cols):
    return f"CANVAS on, {cols or 84} columns, {ROWS} rows. " + PRESENT


OFF = "CANVAS off: there is no canvas pane. Give complete text answers and do not draw."
TABLE = " Your previous answer repeated a table in the text; that belongs on the canvas only."
