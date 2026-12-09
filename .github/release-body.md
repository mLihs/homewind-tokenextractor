New in this release: **Homewind Dyson Check 0.1.0**, a second app. It checks whether a Dyson fan accepts the commands Homewind sends and writes a log you can send us. Tested on a Dyson Purifier Cool TP09: all steps pass. The Token Extractor itself is unchanged since 0.1.4.

<p>
  <img src="https://raw.githubusercontent.com/mLihs/homewind-tokenextractor/v0.1.5/docs/screenshots/dysoncheck-sign-in.png" alt="Dyson Check: sign in" width="49%">
  <img src="https://raw.githubusercontent.com/mLihs/homewind-tokenextractor/v0.1.5/docs/screenshots/dysoncheck-result.png" alt="Dyson Check: test result on a TP09" width="49%">
</p>

## Platform-specific notes

### macOS (Apple Silicon)

The Mac build runs on Apple Silicon (M1 or newer), not on Intel Macs.

- Download `HomewindTokenExtractor-macOS.dmg` from Releases
- Open the disk image. The app inside is `HomewindTokenExtractor.app`
- Drag it to your Applications folder, or open it from the disk image
- First launch: right-click the app and choose **Open**, then **Open** again. A normal double-click is blocked because the app is not signed with an Apple developer certificate
- If macOS still blocks it, open System Settings > Privacy & Security, scroll to Security, and click **Open Anyway**
- Optional, in Terminal: `xattr -cr /path/to/HomewindTokenExtractor.app`
- The first time you add a fan, allow the app to find devices on your local network

### Windows

- Download `HomewindTokenExtractor-Windows.zip` from Releases
- Extract the folder anywhere
- Open that folder and run `HomewindTokenExtractor.exe`

Antivirus warnings: the app may be flagged as unknown. Add an exception if needed.

No installation: just extract and run the `.exe`.

Dependencies: everything is bundled. No extra software is needed.

Compatibility: Windows 10 (1809+) and Windows 11.

### Linux

- Download `HomewindTokenExtractor-Linux.tar.gz` from Releases
- Extract: `tar -xzf HomewindTokenExtractor-Linux.tar.gz`
- Make executable: `chmod +x HomewindTokenExtractor/HomewindTokenExtractor`
- Run: `./HomewindTokenExtractor/HomewindTokenExtractor`

## Homewind Dyson Check

`HomewindDysonCheck-macOS.dmg` and `HomewindDysonCheck-Windows.zip` are the fan check (its version is shown in the app). It tests whether a Dyson fan accepts Homewind's commands and writes a log without passwords, credentials or the full serial number. See the README.

- Mac: open the disk image, then right-click `HomewindDysonCheck.app` and choose **Open** (the app is not signed). Allow access to the local network when asked.
- Windows: extract the zip and run `HomewindDysonCheck.exe` inside the folder.
- Sign in with your Dyson account, pick the fan, click **Test starten**, then **Log speichern** and send us the file.

The test switches the fan and, on Hot+Cool models, briefly its heater. Dyson Check is an independent tool: it signs in the way the MyDyson app does and then talks to the fan on your home network. Dyson's terms of use do not provide for this.

## General use

This software is provided "as is" without warranties. The authors are not liable for any damages or issues arising from use.

### Personal use only

You are responsible for complying with Xiaomi's and Dyson's terms of service and local laws. Use at your own risk.

### Hardware / firmware notice

This project interacts with physical devices and network services. Incorrect usage may lead to device malfunction, connection issues, or data loss.

### Reverse engineering notice

The apps use reverse-engineered protocols (miIO, Dyson cloud and local MQTT). Behavior may change because of vendor updates.

### Brand independence

Not affiliated with or endorsed by Xiaomi, SmartMi, Aqara, Dyson, or any mentioned brands. All trademarks belong to their respective owners.
