---
name: android-adb
description: Use Android apps through ADB (Android Debug Bridge) on a connected phone or BlueStacks. Launch apps, read the screen with UI hierarchy dumps and screenshots, tap, swipe, type, press keys, and verify every action. Use when the user asks to open, control, or check an Android app.
---

# Android ADB

Control Android apps through ADB from this Windows PC. Works with a USB/Wi-Fi
connected phone and with BlueStacks.

## 1. Find adb and connect

Try these in order until one answers `adb version`:

```powershell
adb version
& "C:\Program Files\BlueStacks_nxt\HD-Adb.exe" version
& "$HOME\AppData\Local\Android\Sdk\platform-tools\adb.exe" version
```

Set `$adb` to the working path for the rest of the session. Then:

```powershell
& $adb devices
```

- BlueStacks: if no device is listed, enable ADB in BlueStacks Settings >
  Advanced > Android Debug Bridge, note the port it shows (often 5555), then
  `& $adb connect 127.0.0.1:5555` and re-check `devices`.
- Phone: USB debugging must be on and the RSA prompt accepted on the phone.
  A device shown as `unauthorized` means the prompt is waiting on the phone;
  ask the user to accept it. `offline` means reconnect: `& $adb kill-server`,
  then `& $adb devices` again.
- If several devices are listed, always pass `-s <serial>` on every command.
  Never guess which device the user means if it is ambiguous; ask.

Verify before proceeding: `& $adb shell getprop ro.product.model` returns a
model name. If it errors, you are not connected; do not continue.

## 2. Find and launch an app

```powershell
& $adb shell pm list packages | Select-String <keyword>
& $adb shell monkey -p <package> -c android.intent.category.LAUNCHER 1
```

If monkey fails, resolve the launcher activity and start it directly:

```powershell
& $adb shell cmd package resolve-activity --brief <package>
& $adb shell am start -n <package>/<activity>
```

Verify the app actually came to the foreground (monkey exit code is not proof):

```powershell
& $adb shell dumpsys window windows | Select-String mCurrentFocus
```

The focused window must name the target package. Wait 2-3 seconds after launch
before checking; first launches are slower.

## 3. See the screen

Prefer the UI hierarchy; it gives exact element bounds:

```powershell
& $adb shell uiautomator dump /sdcard/ui.xml
& $adb pull /sdcard/ui.xml $HOME\ui.xml
```

Read `ui.xml`: each node has `text`, `content-desc`, `resource-id`, `bounds`
(`[x1,y1][x2,y2]`), and `clickable`. Tap the centre of the target bounds.

If the hierarchy is empty or the app is a game/canvas, use a screenshot and
the vision model instead:

```powershell
& $adb shell screencap -p /sdcard/screen.png
& $adb pull /sdcard/screen.png $HOME\Pictures\adb-screen.png
```

## 4. Act

```powershell
& $adb shell input tap <x> <y>
& $adb shell input swipe <x1> <y1> <x2> <y2> <duration_ms>
& $adb shell input text "hello%sworld"        # %s is a space; quote carefully
& $adb shell input keyevent 4                 # Back; 3=Home, 66=Enter, 67=Delete
& $adb shell input keyevent 26                # Power/wake toggle
```

Rules:
- One action, then re-dump the hierarchy or screenshot and confirm the screen
  changed as expected before the next action. Never fire a blind sequence.
- Coordinates come from element bounds or a fresh screenshot, never from memory
  of a previous session; layouts change.
- Typing: focus the text field first (tap it, verify keyboard/focus in the
  dump), then `input text`. Special characters need escaping; for long or
  complex text, type in short chunks and verify.
- Scrolling: swipe from lower-middle to upper-middle (or reverse), then
  re-dump. Stop when the target element appears or the dump stops changing.

## 5. Finish and report

- Confirm the final state with `mCurrentFocus` and/or a hierarchy dump showing
  the expected screen. Report what is actually on screen, not what you intended.
- If an action fails twice, stop, report exactly what you tried and what the
  screen shows, and ask the user. Do not loop.
- Record working package names, activity names, and element ids you discovered
  in your daily memory file so the next session starts faster.

## Guardrails

- Only control devices and accounts the user owns.
- Never enter passwords, PINs, payment details, or one-time codes through ADB.
  If an app asks for them, stop and hand over to the user.
- Never install APKs from unknown sources. `adb install` only with a file the
  user provided or explicitly approved.
- Do not automate reward, offer-wall, or paid-to-play objectives, and do not
  automate gameplay in games whose terms prohibit bots/macros. If unsure
  whether automation is allowed for an app, ask the user before acting.
- Destructive actions (uninstall, clear app data, factory settings) require
  the user to explicitly ask for that exact action first.
