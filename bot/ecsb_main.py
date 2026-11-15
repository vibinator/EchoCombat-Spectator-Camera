"""Echo Combat Spectator Bot - one program, started in one of these ways:

    EchoCombatSpectatorBot.exe                      the window (or, when it is not installed yet, the installer)
    EchoCombatSpectatorBot.exe --spectate           the window, and Echo VR started as a spectator of the fullest
                                                    public Echo Combat match straight away (the window's button)
    EchoCombatSpectatorBot.exe --join MATCH-ID      the window, and Echo VR started as a spectator of that match
    EchoCombatSpectatorBot.exe --portable           the window of a copy that is not installed, without installing
    EchoCombatSpectatorBot.exe --engine ...         the camera engine, no window (see ecsb_engine.py)
    EchoCombatSpectatorBot.exe --install [--quiet] [--no-desktop] [--no-autostart]
    EchoCombatSpectatorBot.exe --uninstall [--quiet]
    EchoCombatSpectatorBot.exe --selftest           checks that everything it needs is inside it, prints one line
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if not getattr(sys, "frozen", False):
    for folder in (HERE, os.path.join(os.path.dirname(HERE), "camera")):
        if folder not in sys.path:
            sys.path.insert(0, folder)


def say(text):
    """Print where there is somewhere to print (a windowed exe started from a console has no stdout of its own)."""
    if sys.stdout is not None:
        try:
            print(text, flush=True)
            return
        except (OSError, ValueError):
            pass


def selftest():
    import ecsb_common as C
    problems = []
    try:
        import spectator_camera as sc
        if sc.camera_director is None:
            problems.append("camera_director did not load")
        else:
            geo = sc.camera_director.map_geometry
            free = sc.camera_director.map_free
            maps = [m for m in ("mpl_combat_combustion", "mpl_combat_dyson", "mpl_combat_fission", "mpl_combat_gauss")
                    if sc.camera_director.FreeSpace.of(m) is not None]
            if len(maps) != 4:
                problems.append(f"free-space data for {len(maps)} of 4 maps")
            if geo is None or free is None:
                problems.append("map data missing")
    except Exception as e:  # noqa: BLE001 (anything at all is a failed self-test)
        problems.append(f"camera code: {e!r}")
    try:
        import ecsb_install as I
        plugin = I.bundled_plugin()
    except Exception as e:  # noqa: BLE001
        problems.append(f"installer: {e!r}")
        plugin = None
    try:
        import tkinter  # noqa: F401
    except Exception as e:  # noqa: BLE001
        problems.append(f"window toolkit: {e!r}")
    line = (f"{C.APP_NAME} {C.VERSION}: " + ("OK" if not problems else "FAILED - " + "; ".join(problems))
            + f" (camera code and map data for 4 maps inside; nEVR mod DLL {'inside' if plugin else 'not in this build'})")
    say(line)
    try:   # (a windowed exe cannot print: leave the line where a build script can read it)
        out = os.environ.get("ECSB_SELFTEST_OUT")
        if out:
            with open(out, "w", encoding="utf-8") as f:
                f.write(line + "\n")
    except OSError:
        pass
    return 1 if problems else 0


def main():
    argv = sys.argv[1:]
    if "--engine" in argv:
        argv.remove("--engine")
        import ecsb_engine
        return ecsb_engine.main(argv)
    if "--selftest" in argv:
        return selftest()
    if "--install" in argv or "--uninstall" in argv:
        import ecsb_install
        return ecsb_install.main(argv)
    import ecsb_app
    return ecsb_app.main(argv)


if __name__ == "__main__":
    sys.exit(main())
