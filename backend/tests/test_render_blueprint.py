"""Contract tests for the render.yaml <-> backend/Dockerfile deploy pair.

Render runs `docker build -f <dockerfilePath> <dockerContext>` and defaults
dockerContext to the repo root, so every COPY source in the Dockerfile must
exist inside that context. These tests pin the whole deploy chain:

- dockerfilePath resolves from the repo root
- every COPY source exists in the configured build context
- the CMD module lives in the build context
- healthCheckPath is configured and maps to a real FastAPI route
- the PORT env var matches the Dockerfile CMD and EXPOSE
- every env var render.yaml sets is actually read by app.config.Settings

Stdlib-only on purpose: they must run before `pip install -r requirements.txt`
has ever been executed, which is exactly when a broken blueprint is noticed.

Run: python backend/tests/test_render_blueprint.py
"""

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RENDER_YAML = ROOT / "render.yaml"
DOCKERFILE = ROOT / "backend" / "Dockerfile"
MAIN_PY = ROOT / "backend" / "app" / "main.py"
CONFIG_PY = ROOT / "backend" / "app" / "config.py"


def render_text() -> str:
    return RENDER_YAML.read_text(encoding="utf-8")


def render_scalar(key: str):
    match = re.search(
        rf"^[ \t]*{re.escape(key)}:[ \t]*(\S+)[ \t]*$", render_text(), re.MULTILINE
    )
    return match.group(1) if match else None


def render_port():
    match = re.search(r"key:[ \t]*PORT[ \t]*\n[ \t]*value:[ \t]*(\d+)", render_text())
    return match.group(1) if match else None


def render_env_keys():
    keys = re.findall(r"key:[ \t]*(\S+)", render_text())
    return [k for k in keys if k != "PORT"]


def build_context() -> Path:
    ctx = render_scalar("dockerContext")
    return (ROOT / ctx).resolve() if ctx else ROOT.resolve()


def dockerfile_lines():
    return DOCKERFILE.read_text(encoding="utf-8").splitlines()


def copy_sources():
    sources = []
    for line in dockerfile_lines():
        if line.startswith("COPY "):
            parts = line.split()[1:]
            sources.extend(parts[:-1])  # last token is the destination
    return sources


def cmd_argv():
    for line in dockerfile_lines():
        if line.startswith("CMD "):
            return json.loads(line[4:])
    return []


def cmd_port():
    argv = cmd_argv()
    if "--port" in argv:
        return argv[argv.index("--port") + 1]
    return None


def exposed_ports():
    ports = []
    for line in dockerfile_lines():
        if line.startswith("EXPOSE "):
            ports.extend(line.split()[1:])
    return ports


def app_routes():
    return re.findall(r'@app\.(?:get|post|put|delete|patch)\("([^"]+)"', MAIN_PY.read_text(encoding="utf-8"))


def settings_fields():
    return re.findall(r"^ {4}(\w+)\s*:\s*\w", CONFIG_PY.read_text(encoding="utf-8"), re.MULTILINE)


class RenderBlueprintContractTest(unittest.TestCase):
    def test_dockerfile_path_resolves(self):
        path = render_scalar("dockerfilePath")
        self.assertIsNotNone(path, "render.yaml must set dockerfilePath")
        assert path is not None
        self.assertTrue(
            (ROOT / path).exists(), f"dockerfilePath {path} does not exist in the repo"
        )

    def test_copy_sources_exist_in_build_context(self):
        ctx = build_context()
        missing = [src for src in copy_sources() if not (ctx / src).exists()]
        self.assertEqual(
            missing,
            [],
            "COPY sources missing from the build context "
            f"{ctx} (set dockerContext in render.yaml): {missing}",
        )

    def test_cmd_module_exists_in_build_context(self):
        argv = cmd_argv()
        self.assertTrue(argv, "Dockerfile must define a CMD")
        module = next((a for a in argv if re.fullmatch(r"[\w.]+:[\w]+", a)), None)
        self.assertIsNotNone(module, f"CMD {argv} carries no module:attr target")
        assert module is not None
        module_path = module.split(":")[0].replace(".", "/") + ".py"
        self.assertTrue(
            (build_context() / module_path).exists(),
            f"CMD module {module} not found in build context {build_context()}",
        )

    def test_health_check_path_configured(self):
        self.assertIsNotNone(
            render_scalar("healthCheckPath"),
            "render.yaml must set healthCheckPath so deploys are gated on the "
            "existing /health endpoint",
        )

    def test_health_check_path_is_a_route(self):
        path = render_scalar("healthCheckPath")
        self.assertIn(
            path,
            app_routes(),
            f"healthCheckPath {path} is not a route registered in {MAIN_PY.name}",
        )

    def test_port_env_matches_dockerfile(self):
        self.assertEqual(
            render_port(),
            cmd_port(),
            "render.yaml PORT must match the uvicorn --port in the Dockerfile CMD",
        )
        self.assertIn(
            cmd_port(),
            exposed_ports(),
            "Dockerfile EXPOSE must match the uvicorn --port in the CMD",
        )

    def test_env_vars_are_read_by_settings(self):
        fields = settings_fields()
        for key in render_env_keys():
            self.assertIn(
                key.lower(),
                fields,
                f"render.yaml sets {key} but app.config.Settings has no matching field",
            )

    def test_dockerignore_is_honored(self):
        # Docker only honors a .dockerignore at the root of the build context.
        dockerignore = DOCKERFILE.parent / ".dockerignore"
        if not dockerignore.exists():
            self.skipTest("no .dockerignore next to the Dockerfile yet")
        self.assertEqual(
            build_context(),
            DOCKERFILE.parent.resolve(),
            ".dockerignore sits next to the Dockerfile but the build context "
            "is elsewhere, so it is silently ignored",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
