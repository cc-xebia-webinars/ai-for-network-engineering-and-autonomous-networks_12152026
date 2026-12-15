"""Translate intent into device configs: one template per vendor, one file per device."""

import sys
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from rich.table import Table

from ibn import fabric, paths
from ibn.intent import Intent, IntentError, load_intent
from ibn.inventory import gateway, inventory
from ibn.ui import console


def acl_name(segment: str) -> str:
    return f"SEG-{segment.upper()}"


def acl_rules(intent: Intent, segment: fabric.Segment, all_segments: list[fabric.Segment]):
    """Permit what the intent allows, deny every other segment, then permit the rest.

    The final permit is for traffic leaving the fabric. Anything between segments that the
    intent doesn't name has already hit a deny line by then.
    """
    by_name = {s.name: s for s in all_segments}
    rules = []
    for reach in intent.reachability:
        if reach.from_segment == segment.name:
            dst = by_name[reach.to_segment]
            rules.append(("permit", reach.proto, segment.subnet, dst.subnet, reach.port))
    rules += [("deny", "ip", segment.subnet, o.subnet, None) for o in all_segments if o != segment]
    rules.append(("permit", "ip", "any", "any", None))
    keys = ("action", "proto", "src", "dst", "port")
    return [
        {"seq": 10 * (i + 1), **dict(zip(keys, rule, strict=True))} for i, rule in enumerate(rules)
    ]


def render_all(intent: Intent) -> dict[str, str]:
    """Render every device's config in memory, keyed by device name."""
    env = Environment(
        loader=FileSystemLoader(paths.TEMPLATES),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )
    facts = inventory(intent.site)
    all_segments = fabric.segments(intent.site)
    configs = {}
    for name, dev in facts.items():
        peers = {p.peer for p in dev.ports}
        neighbors = [
            {"ip": facts[p].loopback, "asn": facts[p].asn, "peer": p} for p in sorted(peers)
        ]
        segments = [
            {
                "name": s.name,
                "vlan": s.vlan,
                "gateway": gateway(s.subnet),
                "acl": acl_name(s.name),
                "rules": acl_rules(intent, s, all_segments),
            }
            for s in dev.segments
        ]
        template = env.get_template(f"vendor_{dev.vendor.lower()}.j2")
        configs[name] = template.render(
            hostname=name,
            asn=dev.asn,
            loopback=dev.loopback,
            ports=dev.ports,
            neighbors=neighbors,
            segments=segments,
        )
    return configs


def write_configs(configs: dict[str, str], outdir: Path) -> None:
    outdir.mkdir(parents=True, exist_ok=True)
    for old in outdir.glob("*.cfg"):
        old.unlink()
    for name, text in configs.items():
        (outdir / f"{name}.cfg").write_text(text, encoding="utf-8", newline="\n")


def read_configs(outdir: Path) -> dict[str, str]:
    files = sorted(outdir.glob("*.cfg"))
    if not files:
        raise IntentError([f"No compiled configs in {outdir}. Run 'uv run python -m ibn.compile'."])
    return {f.stem: f.read_text(encoding="utf-8") for f in files}


def main() -> int:
    try:
        intent = load_intent()
    except IntentError as exc:
        console.print("[red]The intent file has problems. Fix them, then compile again.[/red]")
        for problem in exc.problems:
            console.print(f"  - {problem}")
        return 1
    configs = render_all(intent)
    write_configs(configs, paths.BUILD_DIR)
    facts = inventory(intent.site)
    table = Table(
        title=f"Compiled {intent.site} from {paths.INTENT_FILE.name}", title_justify="left"
    )
    for col in ("Device", "Role", "Vendor", "Lines", "File"):
        table.add_column(col)
    for name, text in configs.items():
        rel = (paths.BUILD_DIR / f"{name}.cfg").relative_to(paths.PROJECT).as_posix()
        table.add_row(name, facts[name].role, facts[name].vendor, str(len(text.splitlines())), rel)
    console.print(table)
    console.print(f"[green]{len(configs)} device configs written.[/green] Next: ibn.verify")
    return 0


if __name__ == "__main__":
    sys.exit(main())
