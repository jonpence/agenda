"""Run pytest in a disposable environment with the current checkout's editable install."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def main():
    if sys.prefix == sys.base_prefix:
        raise SystemExit("Use this checkout's virtual environment")
    if any(arg.startswith("--basetemp") for arg in sys.argv):
        raise SystemExit("Set TMPDIR to choose a parent for the disposable test directory")
    git = shutil.which("git")
    if not git:
        raise SystemExit("Git is required")
    # Git prefers ordinary drive paths. Cleanup needs the extended prefix for nested mail records.
    parent = Path(tempfile.gettempdir()).resolve()
    directory = str(parent)
    if os.name == "nt" and not directory.startswith("\\\\"):
        directory = "\\\\?\\" + directory
    with tempfile.TemporaryDirectory(prefix="at-", dir=directory) as folder:
        scratch = parent / Path(folder).name
        if any((parent / ".git").exists() or (parent / "todo/todo.toml").exists() for parent in scratch.parents):
            raise SystemExit("Set TMPDIR outside any repository or backlog")
        # No inherited account tokens, Git settings, listeners, backlog or Python path.
        keep = {"SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "LANG", "LC_ALL"}
        env = {k: v for k, v in os.environ.items() if k.upper() in keep}
        for key in ("HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "TMP", "TEMP", "TMPDIR"):
            env[key] = str(scratch)
        env.update(
            PATH=os.pathsep.join([str(Path(sys.executable).parent), str(Path(git).parent), os.defpath]),
            AGENDA_HOME=str(scratch / "state"),
            GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL="file",
            GIT_TERMINAL_PROMPT="0", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", REQUIRE_AGENDA_BASELINE="1",
        )
        command = [sys.executable, "-I", "-B"]
        check = "import agenda; from pathlib import Path; print(Path(agenda.__file__).resolve())"
        installed = subprocess.check_output([*command, "-c", check], cwd=scratch, env=env, text=True).strip()
        if Path(installed) != ROOT / "agenda/__init__.py":
            raise SystemExit("Install this checkout into its own virtual environment first")
        return subprocess.call([*command, "-m", "pytest", "-p", "no:cacheprovider",
                                "--basetemp", str(scratch / "p"), *sys.argv[1:]], cwd=ROOT, env=env)


if __name__ == "__main__":
    sys.exit(main())
