# Homewind Token Extractor

This app is a helper app for [Homewind](https://homewind.io). It adds Xiaomi fans to Homewind with one click, or it gets the fan token so you can add a fan to Homewind manually.

![Your fans: each fan has Copy token and Add to Homewind](docs/screenshots/your-fans.png)

<p>
  <img src="docs/screenshots/sign-in-email.png" alt="Sign in with email and password" width="49%">
  <img src="docs/screenshots/sign-in-qr.png" alt="Sign in with a QR code from the Xiaomi Home app" width="49%">
</p>

## What you do

1. Open the app and sign in to Xiaomi Home with your email and password, or with a QR code from the Xiaomi Home app on your phone. The password is not saved.
2. You see your fans. Only fans that Homewind can control are listed. Homewind devices on your network appear as small tiles under the title.
3. Click a Homewind tile if more than one is there, then click **Add to Homewind**. **Search for Homewind** looks on the network again.
4. **Reload fans**, the circular arrows at the top right, loads the list again without asking for the password again.

The first time you open the app on a Mac, a normal double-click may be blocked. Right-click the app, choose **Open**, then choose **Open** again. The first time the app looks for Homewind, after you sign in, macOS or Windows may ask if the app may look for devices on your local network. Allow that.

A step-by-step guide, including several Homewinds and the messages on a fan, is in [Using the app](docs/USAGE.md).

## Get the app

When a version is published, open the Releases page of this repository and download the file for your computer. You do not need to install Python.

- Mac: `HomewindTokenExtractor-macOS.dmg`. Open the disk image, then open **HomewindTokenExtractor**.
- Windows: `HomewindTokenExtractor-Windows.zip`. Unzip it and run **HomewindTokenExtractor.exe** inside the folder.
- Linux: `HomewindTokenExtractor-Linux.tar.gz`. Unpack it and run the program inside.

## Homewind Dyson Check

A second app in this repository, version 0.1.0. It checks whether a Dyson fan accepts the commands Homewind sends. Those commands come from the `DysonFanAsync` library, which has been tried with a TP09 only. Other models (for example a Hot+Cool) are the reason this app exists.

<p>
  <img src="docs/screenshots/dysoncheck-sign-in.png" alt="Dyson Check: sign in with your Dyson account" width="49%">
  <img src="docs/screenshots/dysoncheck-result.png" alt="Dyson Check: test result on a TP09, all steps pass" width="49%">
</p>

1. Open the app and sign in with your Dyson account: e-mail, the code Dyson sends, then the code and your password.
2. Pick a fan. The app looks for it on the home network. If it does not find it, type the fan's IP address.
3. Click **Test starten**. The fan runs through a few speeds, switches off, and — only if it can heat — heats for a moment. It is put back as it was.
4. Click **Log speichern** and send us that file.

Nothing is saved on the computer. The e-mail, password, login token and the fan's local password stay in memory only for the test, and they are not written into the log. The log hides the serial number (only the last four characters remain). The app talks only to Dyson, to sign in and list fans, and to the fan you picked. It does not send the log anywhere by itself.

When a version is published, the Mac disk image is `HomewindDysonCheck-macOS.dmg` and the Windows zip is `HomewindDysonCheck-Windows.zip`.

Dyson Check is an independent tool, not affiliated with or endorsed by Dyson. It signs in to your Dyson account the way the MyDyson app does and then talks to the fan directly on your home network (its local MQTT broker). Dyson's terms of use do not provide for this. The test switches the fan and, on Hot+Cool models, briefly its heater. Use it at your own risk; it is provided as is, without warranty.

## For developers

Pushes to `main` and pull requests run [GitHub Actions](.github/workflows/build.yml), which uploads a Mac, Windows, and Linux build of the Token Extractor, plus Mac and Windows builds of Dyson Check. A version tag such as `v0.1.1` also publishes those files as a GitHub Release.

### Run from source

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install .
homewind-tokenextractor        # or: python -m homewind_tokenextractor
homewind-dysoncheck            # or: python -m homewind_dysoncheck
```

### Build

```bash
pip install pyinstaller pillow
pyinstaller HomewindTokenExtractor.spec --clean -y
```

The Mac app uses `icon.icns`, and Windows and Linux use `icon.ico`. Both are made by `tools/make_icons.py` from the Homewind wind mark. Run it on a Mac with `.venv/bin/python tools/make_icons.py` after the logo changes.

Homewind Dyson Check is a separate program in `src/homewind_dysoncheck` (version 0.1.0, `homewind-dysoncheck`). Build it with `pyinstaller HomewindDysonCheck.spec --clean -y`. The Token Extractor stays on its own version.

### Fans shown

`src/homewind_tokenextractor/assets/fans/catalog.json` lists known models with a product name and an image. Fans whose model starts with `dmaker.fan.`, `zhimi.fan.`, or `xiaomi.fan.` also appear, because SmartMiFanAsync accepts them. Without a catalog entry they show a placeholder and the model ID. `enabled: false` hides a model (for example `dmaker.fan.1c`, which has only 3 speeds). Images are square PNGs on white, 352 px.

### Tests

```bash
pip install pytest && PYTHONPATH=src pytest -q
```

## Docs

- [Using the app](docs/USAGE.md) — sign-in, fan list, adding a fan, what is stored, and what the error texts mean.
- [Add to Homewind concept](docs/ADD_TO_HOMEWIND_CONCEPT.md) — design notes for the LAN API (German). Stage A is what the app does today. Stage B (showing that a fan is already in Homewind, and updating its token) is not built yet.

## Credits

Xiaomi Cloud login from [GUI-Miio-Tokenextrator-All-Plattforms](https://github.com/mLihs/GUI-Miio-Tokenextrator-All-Plattforms), based on [Xiaomi-cloud-tokens-extractor](https://github.com/PiotrMachowski/Xiaomi-cloud-tokens-extractor). MIT License.

The Dyson Check was written from the behaviour documented by [opendyson](https://github.com/libdyson-wg/opendyson), [libdyson-rest](https://github.com/cmgrayb/libdyson-rest) and [libdyson-neon](https://github.com/libdyson-wg/libdyson-neon) (no code copied).

Third-party parts in the apps keep their own licenses: PySide6 / Qt (LGPL-3.0), zeroconf (LGPL-2.1), requests (Apache-2.0) with urllib3, idna, charset-normalizer (MIT/BSD) and certifi (MPL-2.0), pycryptodome (BSD-2-Clause, partly public domain), and the fonts Inter and Outfit (SIL Open Font License 1.1, texts in [`src/homewind_tokenextractor/assets/fonts/`](src/homewind_tokenextractor/assets/fonts/)). PyInstaller builds the apps from the source in this repository (`.github/workflows/build.yml`) as folders, not single files, so the Qt and other LGPL libraries can be replaced.
