"""Package the built dashboard and Python agent for wheel installation."""

from pathlib import Path

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class CustomBuildHook(BuildHookInterface):
    PLUGIN_NAME = "custom"

    def initialize(self, version, build_data) -> None:
        if version != "standard":
            return
        packages = Path(self.root).resolve().parent
        dashboard = packages / "web" / "dist"
        agent = packages / "lens-agent" / "lens_agent"
        if not (dashboard / "index.html").is_file():
            raise ValueError(
                "Build the dashboard with npm run build --prefix packages/web before building the wheel"
            )
        if not (agent / "live.py").is_file():
            raise ValueError("Build the RosLens wheel from the complete repository")
        includes = build_data["force_include"]
        includes[str(dashboard)] = "lens_cli/dashboard"
        for name in ("healthy", "qos_001"):
            fixture = (
                packages.parent
                / "fixtures"
                / "snapshots"
                / f"jazzy-fastrtps-{name}.json"
            )
            includes[str(fixture)] = f"lens_cli/fixtures/{fixture.name}"
        for source in sorted(agent.glob("*.py")):
            includes[str(source)] = f"lens_agent/{source.name}"
