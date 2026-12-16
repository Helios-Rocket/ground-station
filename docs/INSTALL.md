# Installing the Helios Ground Station

This guide takes a fresh laptop to a working ground station. Follow the section for your
operating system, then the [common steps](#common-steps-all-operating-systems) and
[verification](#verify-the-installation).

**Budget about 30 minutes and a good internet connection.** The install downloads roughly
500 MB and uses about **1.5 GB of disk**, mostly the Qt GUI library and OpenCV. After that the
ground station works **fully offline**, so install and verify before you leave for the launch
site.

| You will install | Why |
|---|---|
| **Git** | to download the code and get updates |
| **uv** | Python project manager. It installs the right Python (3.12) and every library automatically; you do **not** need to install Python yourself. |
| **OBS Studio** ≥ 28 | the livestream (optional if you're not running the stream) |
| Drivers / permissions | so the app can open USB radios, trackers and cameras |

Commands go in a terminal: **Terminal** on macOS, **PowerShell** on Windows, your shell on
Linux. Lines starting with `#` are comments; don't type them.

---

## macOS (Apple Silicon or Intel, macOS 12 or newer)

### 1. Command-line tools and Homebrew

```bash
# Installs git and compilers. A dialog appears; click Install. Skip if `git --version` already works.
xcode-select --install

# Homebrew package manager (skip if `brew --version` already works):
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
```

At the end, the Homebrew installer prints two or three `echo ... >> ~/.zprofile` / `eval ...`
lines under **"Next steps"**. Run them, then **close and reopen Terminal**.

### 2. uv and OBS

```bash
brew install uv
brew install --cask obs        # optional: livestream
```

(Without Homebrew: `curl -LsSf https://astral.sh/uv/install.sh | sh`, and get OBS from
<https://obsproject.com>.)

### 3. Serial devices (radios, trackers, Teensy)

- **No drivers needed** for TeleBT, Teensy, and most USB-serial chips (CP210x, FTDI, CH340 are
  built into current macOS). If a device doesn't show up in `--list-ports`, install the chip
  maker's driver (Silicon Labs "CP210x VCP", FTDI "VCP", or WCH "CH34x").
- Always use the **`/dev/cu.*`** names, not `/dev/tty.*`. The `tty` versions can block when
  opened.

### 4. Camera permission

The first time the app opens a camera, macOS asks whether the **app you launched it from**
(Terminal, iTerm, or VS Code) may use the camera. Click **Allow**. If you clicked Don't Allow,
or cameras show "not available":

*System Settings → Privacy & Security → Camera →* turn on Terminal (or your terminal app / VS
Code), then **quit and reopen that app**.

Next: [common steps](#common-steps-all-operating-systems).

---

## Windows 10 / 11 (64-bit x86)

> Windows on ARM (e.g. Snapdragon laptops) is not recommended: some libraries may not have
> ARM builds. Use an x86-64 machine for launch day.

### 1. Git, uv and OBS

Open **PowerShell** (Start → type "PowerShell"). `winget` is built into Windows 11 and updated
Windows 10:

```powershell
winget install --id Git.Git -e
winget install --id astral-sh.uv -e
winget install --id OBSProject.OBSStudio -e     # optional: livestream
```

**Close and reopen PowerShell** so the new commands are found. Check with `git --version` and
`uv --version`.

No winget? Install Git from <https://git-scm.com/download/win> (defaults are fine), uv with:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

and OBS from <https://obsproject.com>.

### 2. Serial devices

- TeleBT and Teensy use Windows' built-in USB serial driver; nothing to install.
- CP210x / FTDI / CH340 adapters usually install from Windows Update automatically the first
  time they're plugged in (wait a minute). If one shows as an unknown device in **Device
  Manager**, install the chip maker's driver.
- Ports are named `COM3`, `COM7`, … Find them in **Device Manager → Ports (COM & LPT)** or with
  `uv run helios-gs --list-ports`. A device keeps its COM number when plugged into the same
  USB socket; label your cables and sockets.
- Only one program can open a COM port at a time. Close Arduino Serial Monitor, PuTTY, AltosUI,
  etc. before starting the ground station.

### 3. Camera permission

*Settings → Privacy & security → Camera →* turn on **Camera access** and **Let desktop apps
access your camera**.

### 4. If the app fails with "DLL load failed"

Install the Microsoft Visual C++ runtime:
<https://aka.ms/vs/17/release/vc_redist.x64.exe>, then try again.

Next: [common steps](#common-steps-all-operating-systems).

---

## Linux (Ubuntu / Debian; Fedora and Arch notes inline)

Tested target: **Ubuntu 22.04 / 24.04** desktop. Other distributions work with the equivalent
packages.

### 1. System packages

```bash
sudo apt update
sudo apt install -y git curl v4l-utils \
    libegl1 libgl1 libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 \
    libxcb-shape0 libxcb-xinerama0 libfontconfig1 libdbus-1-3
```

The `libxcb-*` / `libegl1` packages are what the Qt GUI needs. Without them the app fails
with *"Could not load the Qt platform plugin xcb"*.

- Fedora: `sudo dnf install git curl v4l-utils mesa-libEGL libxkbcommon-x11 xcb-util-cursor xcb-util-wm xcb-util-keysyms`
- Arch: `sudo pacman -S git curl v4l-utils libxkbcommon-x11 xcb-util-cursor xcb-util-wm xcb-util-keysyms`

### 2. uv

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Then **close and reopen the terminal** (or run `source ~/.local/bin/env`). Check with
`uv --version`.

### 3. Serial port permission (required)

Serial devices belong to a group your user isn't in by default:

```bash
sudo usermod -aG dialout $USER        # Arch: use 'uucp' instead of 'dialout'
```

**Log out and back in** (or reboot) for this to take effect. Check with `groups`, which must
list `dialout`. Without this, every radio shows *"cannot open … Permission denied"*.

### 4. Stop ModemManager from grabbing radios (important)

On many distributions **ModemManager** probes every new `/dev/ttyACM*` device, which includes
the TeleBT and the Teensy, as if it were a cell modem. It sends it junk for several seconds and
can block or confuse the device. The ground station never uses a modem, so disable it:

```bash
sudo systemctl disable --now ModemManager
```

(If you need ModemManager for a real cellular modem, add a udev rule with
`ENV{ID_MM_DEVICE_IGNORE}="1"` for the radios' USB IDs instead.)

### 5. Stable port names

`/dev/ttyACM0`, `/dev/ttyUSB0`, … can swap order between boots. Use the permanent names in the
config instead:

```bash
ls -l /dev/serial/by-id/
# e.g. usb-Altus_Metrum_TeleBT-v4.0_1234-if00 -> ../../ttyACM0
```

and put the full path, e.g. `port: /dev/serial/by-id/usb-Altus_Metrum_TeleBT-v4.0_1234-if00`.

### 6. Cameras

```bash
v4l2-ctl --list-devices      # shows which /dev/videoN belongs to which camera
```

Desktop users normally have camera access already. If not: `sudo usermod -aG video $USER`, then
log out and back in. Each UVC camera often creates **two** `/dev/video*` nodes; the first of
each pair is the video stream. You can use the path directly: `device: /dev/video2`.

### 7. OBS (optional)

```bash
sudo add-apt-repository ppa:obsproject/obs-studio && sudo apt install -y obs-studio
# or, any distro:  flatpak install flathub com.obsproject.Studio
```

Next: [common steps](#common-steps-all-operating-systems).

---

## Common steps (all operating systems)

### 1. Download the code

Pick a folder, then:

```bash
git clone https://github.com/Helios-Rocket/ground-station.git helios-ground-station
cd helios-ground-station
```

(If the repository is private, GitHub will ask you to sign in. Use a
[personal access token](https://github.com/settings/tokens) as the password, or run
`gh auth login` if you have the GitHub CLI.)

### 2. Install Python and all libraries

```bash
uv sync
```

This downloads Python 3.12 (if needed) and the exact library versions pinned in `uv.lock` into
a private `.venv/` folder inside the project. It doesn't touch any other Python on your
machine. It takes 1–5 minutes.

### 3. Set up OBS (livestream laptop only)

1. Open OBS. If the auto-configuration wizard appears, choose *Optimize for streaming*.
2. *Tools → WebSocket Server Settings* → tick **Enable WebSocket server**. Click **Show Connect
   Info** and note the port (4455) and password.
3. Put that password in `config/launch.yaml` under the `obs` plugin (`password:`).

The full streaming setup (YouTube, scenes) is in [OPERATIONS.md](OPERATIONS.md#obs-and-youtube-setup-one-time).

---

## Verify the installation

Run these three checks from the project folder:

```bash
# 1. Automated tests: should end with "passed" and no failures (about 30 s)
uv run pytest -m "not stress"

# 2. The full app with simulated hardware: a window opens with live data
uv run helios-gs config/sim.yaml

# 3. With your hardware plugged in: every radio/tracker should be listed
uv run helios-gs --list-ports
```

In the simulated app (check 2) you should see:

- **Telemetry** tab: values updating and altitude plots rising.
- **Health / Preflight** tab: everything green **OK** except `obs` (WAITING unless OBS is
  running with the WebSocket server on).
- **Video** tab: two moving test patterns.

Close the window to quit. A `recordings/` folder now holds that test session; you can delete it.

To test a real camera before configuring everything: in `config/sim.yaml` change one camera's
`device: sim` to `device: 0`, run it again, and look at the Video tab.

---

## Updating

```bash
cd helios-ground-station
git pull
uv sync
```

Do this **before** the trip, while you have internet.

## Uninstalling

Delete the project folder. That removes the code, its Python and all libraries. Optionally run
`uv cache clean` to free uv's download cache, and uninstall uv/OBS/Git through your normal
package manager.

---

## Troubleshooting installation

| Symptom | Fix |
|---|---|
| `uv: command not found` / `'uv' is not recognized` | Close and reopen the terminal after installing. On Linux, `source ~/.local/bin/env`. |
| `uv sync` fails with network/SSL errors | Firewalled network (some university Wi-Fi). Try another network or a phone hotspot. |
| Linux: *Could not load the Qt platform plugin "xcb"* | Install the packages in [Linux step 1](#1-system-packages). For details, run with `QT_DEBUG_PLUGINS=1 uv run helios-gs` |
| Linux: *Permission denied: '/dev/ttyACM0'* | [dialout group](#3-serial-port-permission-required), then **log out and back in** |
| Linux: TeleBT/Teensy connects, then drops or prints garbage for the first ~10 s | [ModemManager](#4-stop-modemmanager-from-grabbing-radios-important) |
| Windows: *DLL load failed while importing …* | [Visual C++ runtime](#4-if-the-app-fails-with-dll-load-failed) |
| Windows: port opens fails with *Access is denied* | Another program has the COM port open (serial monitor, AltosUI, Arduino IDE) |
| macOS: cameras "not available" | [Camera permission](#4-camera-permission) for the terminal app, then restart it |
| A device doesn't appear in `--list-ports` | Try another cable (many USB cables are charge-only) and another USB port. Check the OS device list (System Information / Device Manager / `dmesg -w` while plugging in). |
| Tests fail | Run `uv sync` again, then `uv run pytest -m "not stress" -x -v` and send the output to the software lead |
