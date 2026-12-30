# SteamlessController for CachyOS / Arch

The Linux version of SteamlessController with this fork's addons. It lets you use the 2026 Steam Controller without Steam. It's an app with a window and a tray icon that:

- presents the controller to games as an **Xbox 360 pad**, with rumble
- turns the **right trackpad into a mouse** (press = left click) and the **left trackpad into a scroll wheel** (press = right click), with click and movement haptics
- lets you **remap every button**, including the back paddles, trackpad presses and the trigger's full pull, to an Xbox button, a keyboard key or combination, or a mouse button, with **profiles** you can switch from the window or the tray
- shows a **live controller picture** that lights up the buttons you press; click a button in it to remap it
- lets you set each trackpad to mouse, scroll wheel or nothing, with speed sliders
- has the addon switches: **Trackpads**, **Haptic Vibration** and **Check for Updates** (which can also install the update)
- powers a wireless controller off with **Steam + Y**
- steps aside while **Steam** is running, so you don't get double input (you can turn this off)

## Install

Download `steamless-controller-*.pkg.tar.zst` from the [latest release](https://github.com/JC3901/SteamlessController/releases/latest), then:

```sh
sudo pacman -U ~/Downloads/steamless-controller-*.pkg.tar.zst
```

Open **SteamlessController** from the app menu and switch on **Start on login** under Settings. Closing the window leaves it running in the tray. Click the tray icon to bring the window back. If the controller isn't picked up the first time, unplug and replug it (or turn it off and on) once, so the new udev rule applies.

To build it from source instead: `cd linux && makepkg -si`.

## How it works

Since kernel 7.3, Linux has its own driver for this controller (hid-steam), which gives you a basic gamepad. The driver is designed to step aside while an app holds the controller's hidraw node, the way Steam does. This app does the same. When it quits, it puts the controller back in its normal mode and the kernel's gamepad returns.

Settings: `~/.config/steamless-controller/settings.json`. Log: `~/.local/state/steamless-controller/log.txt` (also under **Open Log** in the tray menu).

## Not in the Linux version (yet)

Switching profiles automatically per game, gyro, and DualShock 4 mode.
