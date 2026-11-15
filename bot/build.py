"""Builds Echo Combat Spectator Bot into bot\\dist:

    EchoCombatSpectatorBot-Setup-<version>.exe     the program: run it and it installs itself (one button)
    EchoCombatSpectatorBot-nEVR-mod-<version>.zip  the nEVR mod alone (DLL + settings sheet), when the DLL was built
    SHA256SUMS.txt

    python build.py [--no-plugin] [--require-plugin] [--keep-work]

Needs Python 3.9+ with PyInstaller (pip install pyinstaller). Everything the program runs on is put inside the exe:
Python itself, the camera code and the map data (spectator_camera.py, camera_director.py, map_geometry.py,
map_free.py from the folder camera), the window toolkit.

The nEVR mod's DLL (nevr_plugin\\plugin.c) needs a C compiler. The first of these that is found is used:
    the command in the environment variable ECSB_CC (e.g.  zig cc -target x86_64-windows-gnu)
    zig (on the PATH)     x86_64-w64-mingw32-gcc     gcc     cl (run this from an "x64 Native Tools" prompt)
Without one the program is built without the mod (it says so; --require-plugin makes that an error): the program
then still works with a game on nEVR, through the game's API - only "starts and stops with the game" is missing.

The work is done in a folder on this PC's own disk (the project may be on a network share), and only the results
are copied into dist.
"""
import hashlib
import json
import os
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile

BOT = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BOT)
CAMERA = os.path.join(ROOT, "camera")
sys.path.insert(0, BOT)
import ecsb_common as C  # noqa: E402

DIST = os.path.join(BOT, "dist")
PLUGIN_DIR = os.path.join(BOT, "nevr_plugin")
PLUGIN_BUILD = os.path.join(PLUGIN_DIR, "build")
PLUGIN_DLL = C.APP_ID + ".dll"
PLUGIN_SHEET = C.APP_ID + ".plugin.json"
EXPORTS = [f"{prefix}Plugin{name}" for prefix in ("Nevr", "Nvr")
           for name in ("GetInfo", "GetApiVersion", "GetCapabilities", "InitEx", "Init", "Shutdown")]
# What a plugin may need besides itself: Windows' own DLLs (nEVR loads a plugin with its own folder and System32
# only on the search path).
SYSTEM_DLLS = ("kernel32.dll", "msvcrt.dll", "ucrtbase.dll", "ntdll.dll", "user32.dll", "advapi32.dll", "shell32.dll")


def run(cmd, **kw):
    print("  > " + " ".join(f'"{c}"' if " " in c else c for c in cmd), flush=True)
    return subprocess.run(cmd, **kw)


def commit():
    try:
        out = subprocess.run(["git", "-c", "safe.directory=*", "-C", ROOT, "rev-parse", "HEAD"], capture_output=True,
                             text=True, timeout=30).stdout.strip()
        return out if len(out) == 40 else "0" * 40
    except (OSError, subprocess.SubprocessError):
        return "0" * 40


# ---- the nEVR mod's DLL --------------------------------------------------------------------------------------

def compiler():
    """(kind, command) of the C compiler to use, or None."""
    given = os.environ.get("ECSB_CC")
    if given:
        cmd = shlex.split(given, posix=False)
        return ("cl" if os.path.basename(cmd[0]).lower() in ("cl", "cl.exe") else "gcc"), cmd
    zig = shutil.which("zig")
    if zig:
        return "gcc", [zig, "cc", "-target", "x86_64-windows-gnu"]
    for name in ("x86_64-w64-mingw32-gcc", "gcc"):
        found = shutil.which(name)
        if found:
            return "gcc", [found, "-static"]
    cl = shutil.which("cl")
    if cl:
        return "cl", [cl]
    return None


def pe_facts(path):
    """(is it 64-bit x86, names it exports, DLLs it imports) of a PE file."""
    with open(path, "rb") as f:
        data = f.read()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    machine, nsections = struct.unpack_from("<HH", data, pe + 4)
    optsize = struct.unpack_from("<H", data, pe + 20)[0]
    opt = pe + 24
    plus = struct.unpack_from("<H", data, opt)[0] == 0x20B
    dirs = opt + (112 if plus else 96)
    sections = []
    for i in range(nsections):
        s = opt + optsize + 40 * i
        vsize, vaddr, rsize, raddr = struct.unpack_from("<IIII", data, s + 8)
        sections.append((vaddr, max(vsize, rsize), raddr))

    def at(rva):
        for vaddr, size, raddr in sections:
            if vaddr <= rva < vaddr + size:
                return rva - vaddr + raddr
        raise ValueError("address outside the file's sections")

    def text(rva):
        start = at(rva)
        return data[start:data.index(b"\0", start)].decode("ascii", "replace")

    exports, imports = [], []
    exp_rva = struct.unpack_from("<I", data, dirs)[0]
    if exp_rva:
        e = at(exp_rva)
        count, names = struct.unpack_from("<I", data, e + 24)[0], struct.unpack_from("<I", data, e + 32)[0]
        exports = [text(struct.unpack_from("<I", data, at(names) + 4 * i)[0]) for i in range(count)]
    imp_rva = struct.unpack_from("<I", data, dirs + 8)[0]
    if imp_rva:
        i = at(imp_rva)
        while True:
            name = struct.unpack_from("<I", data, i + 12)[0]
            if not name:
                break
            imports.append(text(name))
            i += 20
    return machine == 0x8664 and plus, exports, imports


def check_plugin(path):
    """Why this DLL would not do as the mod, or None when it will."""
    try:
        x64, exports, imports = pe_facts(path)
    except (OSError, ValueError, struct.error, IndexError) as e:
        return f"cannot be read as a DLL ({e})"
    if not x64:
        return "is not a 64-bit DLL"
    missing = [name for name in EXPORTS if name not in exports]
    if missing:
        return "does not export " + ", ".join(missing)
    strange = [d for d in imports if d.lower() not in SYSTEM_DLLS and not d.lower().startswith("api-ms-win-")]
    if strange:
        return "needs DLLs that are not Windows' own: " + ", ".join(strange)
    with open(path, "rb") as f:
        if b"NEVR-BUILD " in f.read():   # (nEVR's installer takes any DLL with that text for the runtime itself)
            return 'contains the text "NEVR-BUILD "'
    return None


def build_plugin(work):
    """Compile nevr_plugin\\plugin.c into nevr_plugin\\build\\. Returns the DLL's path, or None (no compiler)."""
    found = compiler()
    if not found:
        return None
    kind, cc = found
    os.makedirs(PLUGIN_BUILD, exist_ok=True)
    local = os.path.join(work, "plugin")   # (compiled on the local disk, then copied)
    os.makedirs(local, exist_ok=True)
    out = os.path.join(local, PLUGIN_DLL)
    major, minor, patch = (C.VERSION.split("-")[0].split(".") + ["0", "0"])[:3]
    defines = {"ECSB_VERSION": f'"{C.VERSION}"', "ECSB_VERSION_MAJOR": major, "ECSB_VERSION_MINOR": minor,
               "ECSB_VERSION_PATCH": patch, "ECSB_COMMIT": f'"{commit()}"'}
    source = os.path.join(PLUGIN_DIR, "plugin.c")
    if kind == "cl":
        cmd = cc + ["/nologo", "/O2", "/MT", "/W3", "/LD"] + [f"/D{k}={v}" for k, v in defines.items()] \
            + [source, f"/Fe:{out}", f"/Fo:{local}\\"]
    else:
        cmd = cc + ["-O2", "-s", "-shared", "-Wall", "-Wextra"] + [f"-D{k}={v}" for k, v in defines.items()] + ["-o", out, source]
    result = run(cmd, cwd=local)
    if result.returncode != 0 or not os.path.isfile(out):
        raise SystemExit("the nEVR mod's DLL did not compile")
    problem = check_plugin(out)
    if problem:
        raise SystemExit(f"the nEVR mod's DLL {problem}")
    shutil.copyfile(out, os.path.join(PLUGIN_BUILD, PLUGIN_DLL))
    shutil.copyfile(os.path.join(PLUGIN_DIR, PLUGIN_SHEET), os.path.join(PLUGIN_BUILD, PLUGIN_SHEET))
    print(f"  nEVR mod: {os.path.join(PLUGIN_BUILD, PLUGIN_DLL)} ({os.path.getsize(out)} bytes), "
          f"{len(EXPORTS)} exports, needs only Windows' own DLLs")
    return os.path.join(PLUGIN_BUILD, PLUGIN_DLL)


# ---- the program -----------------------------------------------------------------------------------------------

def version_file(path):
    numbers = tuple(int(n) for n in (C.VERSION.split("-")[0].split(".") + ["0", "0", "0"])[:3]) + (0,)
    strings = {"CompanyName": "ECRanked", "FileDescription": C.APP_NAME, "FileVersion": C.VERSION,
               "InternalName": C.APP_ID, "OriginalFilename": C.EXE_NAME, "ProductName": C.APP_NAME,
               "ProductVersion": C.VERSION,
               "LegalCopyright": "Not affiliated with Ready At Dawn or Meta. Echo VR is their game."}
    table = ", ".join(f"StringStruct({k!r}, {v!r})" for k, v in strings.items())
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"VSVersionInfo(ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}, mask=0x3f, flags=0x0, OS=0x40004, "
                f"fileType=0x1, subtype=0x0, date=(0, 0)), kids=[StringFileInfo([StringTable('040904B0', [{table}])]), "
                f"VarFileInfo([VarStruct('Translation', [1033, 1200])])])\n")


def build_program(work, plugin):
    icon = os.path.join(BOT, "icon.ico")
    if not os.path.isfile(icon):
        run([sys.executable, os.path.join(BOT, "make_icon.py"), icon], check=True)
    version_file(os.path.join(work, "version.txt"))
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--windowed",
           "--name", C.APP_ID, "--icon", icon, "--version-file", os.path.join(work, "version.txt"),
           "--distpath", os.path.join(work, "out"), "--workpath", os.path.join(work, "pyi"), "--specpath", work,
           "--paths", BOT, "--paths", CAMERA, "--add-data", f"{icon}{os.pathsep}."]
    for module in ("spectator_camera", "camera_director", "map_geometry", "map_free", "ecsb_engine", "ecsb_install",
                   "ecsb_app", "ecsb_common"):
        cmd += ["--hidden-import", module]
    for module in ("numpy", "PIL", "matplotlib", "scipy", "pandas", "requests", "pytest", "setuptools", "pip"):
        cmd += ["--exclude-module", module]   # (none of it is used; whatever is installed here must not ride along)
    if plugin:
        cmd += ["--add-data", f"{plugin}{os.pathsep}nevr_plugin",
                "--add-data", f"{os.path.join(PLUGIN_BUILD, PLUGIN_SHEET)}{os.pathsep}nevr_plugin"]
    cmd.append(os.path.join(BOT, "ecsb_main.py"))
    if run(cmd, cwd=work).returncode != 0:
        raise SystemExit("PyInstaller failed")
    exe = os.path.join(work, "out", C.EXE_NAME)
    if not os.path.isfile(exe):
        raise SystemExit("PyInstaller wrote no exe")
    return exe


def selftest(exe, work):
    """Run the built exe's own check (it has no console: it leaves its line in a file)."""
    out = os.path.join(work, "selftest.txt")
    env = dict(os.environ, ECSB_SELFTEST_OUT=out)
    code = subprocess.run([exe, "--selftest"], env=env, timeout=300).returncode
    line = open(out, encoding="utf-8").read().strip() if os.path.exists(out) else "(the program left no self-test line)"
    print("  " + line)
    if code != 0 or ": OK" not in line:
        raise SystemExit("the built program failed its self-test")
    return line


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def main():
    args = sys.argv[1:]
    work = tempfile.mkdtemp(prefix="ecsb-build-")
    print(f"{C.APP_NAME} {C.VERSION} - building in {work}")
    plugin = None
    if "--no-plugin" not in args:
        print("nEVR mod:")
        plugin = build_plugin(work)
        if plugin is None:
            if "--require-plugin" in args:
                raise SystemExit("no C compiler found for the nEVR mod (see the top of build.py)")
            print("  no C compiler found: building WITHOUT the nEVR mod (see the top of build.py)")
    print("Program:")
    exe = build_program(work, plugin)
    line = selftest(exe, work)
    os.makedirs(DIST, exist_ok=True)
    for old in os.listdir(DIST):
        if old.startswith(C.APP_ID) or old == "SHA256SUMS.txt":
            os.remove(os.path.join(DIST, old))
    outputs = [os.path.join(DIST, f"{C.APP_ID}-Setup-{C.VERSION}.exe")]
    shutil.copyfile(exe, outputs[0])
    if plugin:
        outputs.append(os.path.join(DIST, f"{C.APP_ID}-nEVR-mod-{C.VERSION}.zip"))
        with zipfile.ZipFile(outputs[1], "w", zipfile.ZIP_DEFLATED) as z:
            z.write(plugin, PLUGIN_DLL)
            z.write(os.path.join(PLUGIN_BUILD, PLUGIN_SHEET), PLUGIN_SHEET)
            z.write(os.path.join(PLUGIN_DIR, "README.txt"), "README.txt")
    with open(os.path.join(DIST, "SHA256SUMS.txt"), "w", encoding="utf-8", newline="\n") as f:
        for path in outputs:
            f.write(f"{sha256(path)}  {os.path.basename(path)}\n")
    with open(os.path.join(DIST, "build.json"), "w", encoding="utf-8") as f:
        json.dump({"version": C.VERSION, "commit": commit(), "python": sys.version.split()[0], "selftest": line,
                   "nevr_mod": bool(plugin), "files": {os.path.basename(p): os.path.getsize(p) for p in outputs}}, f, indent=2)
    print("Built:")
    for path in outputs:
        print(f"  {path}  ({os.path.getsize(path) / 1e6:.1f} MB)")
    if "--keep-work" not in args:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
