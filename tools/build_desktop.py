"""Build a local GUI launcher with Windows .NET Framework. No downloads."""
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4
import zlib

ROOT = Path(__file__).resolve().parents[1]


def icon():
    """Draw a newspaper tile at native taskbar and Explorer sizes."""
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    def pixel(x, y):
        if max(abs(x-16)-9, 0)**2 + max(abs(y-16)-9, 0)**2 > 49:
            return bytes(4)
        if 6 <= x < 26 and 7 <= y < 11:
            return bytes.fromhex("58e0beff")
        if (6 <= x < 14 and 14 <= y < 21 or
                16 <= x < 26 and (14 <= y < 16 or 18 <= y < 20) or
                6 <= x < 26 and 23 <= y < 25):
            return bytes.fromhex("f4faffff")
        return bytes.fromhex("122c45ff")

    sizes = (16, 24, 32, 48, 64, 128, 256)
    header = struct.pack("<HHH", 0, 1, len(sizes))
    images = b""
    for n in sizes:
        raw = b"".join(b"\0" + b"".join(pixel((x+.5)*32/n, (y+.5)*32/n)
                                        for x in range(n)) for y in range(n))
        png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", n, n, 8, 6, 0, 0, 0))
               + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
        header += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(png),
                              6 + 16 * len(sizes) + len(images))
        images += png
    return header + images


def build(output):
    if output.suffix.lower() != ".exe":
        raise ValueError("Expected .exe output")
    frontend = (ROOT / "workbench/src/main.tsx").read_text(encoding="utf8")
    pages = re.findall(r"id: '([a-z]+)', label: '([^']+)', icon:", frontend)
    launcher = (ROOT / "workbench/start.ps1").read_text(encoding="utf-8-sig")
    allowed = next(line for line in launcher.splitlines() if "$Page =" in line)
    ids = [key for key, _ in pages]
    if ids[:1] != ["home"] or len(set(ids)) != len(ids) or set(ids) != set(re.findall("'([a-z]+)'", allowed)):
        raise ValueError("Navigation and launcher do not agree")
    compiler = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework/v4.0.30319/csc.exe"
    with TemporaryDirectory(dir=output.parent) as temp:
        folder = Path(temp)
        (folder / "app.ico").write_bytes(icon())
        source = "static class Pages {\n"
        for name, values in zip(("Ids", "Labels"), zip(*pages)):
            source += "public static readonly string[] " + name + " = {" + ", ".join(map(json.dumps, values)) + "};\n"
        (folder / "Pages.cs").write_text(source + "}", encoding="ascii")
        subprocess.run([compiler, "/nologo", "/target:winexe", "/optimize+", "/codepage:65001",
                        "/win32icon:app.ico", "/out:app.exe", "/reference:System.Windows.Forms.dll",
                        "/reference:System.Drawing.dll", "Pages.cs", ROOT / "tools/Desktop.cs"],
                       cwd=folder, check=True)
        # TemporaryDirectory has an owner-only ACL on Windows. Create the
        # deliverable beside the target so it inherits the project permissions.
        staged = output.with_name("." + uuid4().hex + ".tmp")
        with staged.open("xb") as stream:
            stream.write((folder / "app.exe").read_bytes())
        try:
            staged.replace(output)
        finally:
            staged.unlink(missing_ok=True)


if __name__ == "__main__":
    build(Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT / "新闻机器人.exe")
