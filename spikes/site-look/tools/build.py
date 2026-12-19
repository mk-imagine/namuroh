"""Write each candidate's screens from templates/: the same markup for all,
only tokens.css differs. Run after tools/palette.py."""
import pathlib
ROOT = pathlib.Path(__file__).resolve().parent.parent
T = ROOT / "templates"
header = (T / "header.inc").read_text().rstrip("\n")
# (directory, screens). D's comparison variants need only the public page.
TARGETS = [("a", ("about", "editor")), ("b", ("about", "editor")), ("c", ("about", "editor")),
           ("d", ("about", "editor")),
           ("d/compare-stone-links", ("about",)), ("d/compare-slate-night", ("about",))]
for target, screens in TARGETS:
    up = "../" * (target.count("/") + 1)
    for name in screens:
        h = header.replace("{{CUR_HOME}}", "").replace(
            "{{CUR_ADMIN}}", ' aria-current="page"' if name == "editor" else "")
        html = (T / f"{name}.html").read_text().replace("{{HEADER}}", h)
        html = html.replace('href="../styles/main.css"', f'href="{up}styles/main.css"')
        (ROOT / target / f"{name}.html").write_text(html)
print("built", ", ".join(t for t, _ in TARGETS))
