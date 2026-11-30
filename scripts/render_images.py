"""Render the README images with headless Google Chrome (set CHROME_BIN if it is elsewhere).

    python3 scripts/render_images.py

docs/hero-{light,dark}.png      from docs/hero.html (1280x440)
docs/report-{light,dark}.png    the top of demo-report/report/index.html (1100x1400)
.claude-plugin/icon.png         from docs/icon.html (512x512)
All at 2x.
"""
import os
import subprocess
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
CH = os.environ.get("CHROME_BIN", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")


def shot(src, out, w, h, dark=False):
    prof = tempfile.mkdtemp(prefix="fr-chrome-")
    cmd = [CH, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--user-data-dir=" + prof, "--force-device-scale-factor=2",
           "--window-size=%d,%d" % (w, h), "--virtual-time-budget=3000", "--screenshot=" + out]
    if dark:
        cmd += ["--force-dark-mode", "--blink-settings=preferredColorScheme=0"]
    subprocess.run(cmd + ["file://" + src], capture_output=True, timeout=90)
    print(out, os.path.exists(out))


def main():
    shot(os.path.join(ROOT, "docs", "hero.html"), os.path.join(ROOT, "docs", "hero-light.png"), 1280, 440)
    shot(os.path.join(ROOT, "docs", "hero.html"), os.path.join(ROOT, "docs", "hero-dark.png"), 1280, 440, dark=True)
    rep = os.path.join(ROOT, "demo-report", "report", "index.html")
    shot(rep, os.path.join(ROOT, "docs", "report-light.png"), 1100, 1400)
    shot(rep, os.path.join(ROOT, "docs", "report-dark.png"), 1100, 1400, dark=True)
    shot(os.path.join(ROOT, "docs", "icon.html"), os.path.join(ROOT, ".claude-plugin", "icon.png"), 512, 512)


if __name__ == "__main__":
    main()
