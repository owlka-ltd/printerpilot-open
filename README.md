# PrinterPilot

Design it, slice it, print it and watch it, from your phone.

PrinterPilot has two parts:

- **The hub**, a program on your Mac or PC. It talks to your printers, keeps your files and recordings, and does the CAD and slicing.
- **The iPhone app**, which drives the hub. There is also a desktop app for Mac and Windows (`desktop/`).

It works with Klipper printers through Moonraker, and with Bambu Lab printers on your own network. The CAD tools are built on
[build123d](https://github.com/gumyr/build123d) and Open CASCADE. The slicer is [OrcaSlicer](https://github.com/OrcaSlicer/OrcaSlicer).

## Shared as-is

This is shared in case it is useful to you. **No support, fixes, replies or updates are promised**, and it may change or stop at any
time. It controls machines that get hot and move: do not leave a printer unattended on the strength of this software. There is no
warranty (see the licences).

## Build it

### 1. The hub

You need Python 3.11 or later and OrcaSlicer installed.

```
python3 -m venv hub/.venv
hub/.venv/bin/pip install -r hub/requirements.txt
cd hub
.venv/bin/python -m printerpilot_hub add --family moonraker --host <printer address> --name "My printer"
.venv/bin/python -m printerpilot_hub add --family bambu --host <printer address> --serial <serial> --access-code-prompt
.venv/bin/python -m printerpilot_hub pair-app     # prints a token for the app, once
.venv/bin/python -m printerpilot_hub run          # port 8095
```

The CAD tools need their own environment: see the top of `hub/requirements-cad.txt`, then set `PRINTERPILOT_CAD_PYTHON` to its
Python. To start the hub at login on a Mac, edit the paths in `hub/launchd/com.example.printerpilot-hub.plist`.

### 2. The iPhone app

You need Xcode 27 and an Apple developer account (a free one runs it on your own phone, without notifications). Open
`PrinterPilot.xcodeproj` and, in every target, choose your own team and replace `com.owlkaltd.printerpilot` with your own bundle
identifier. The same identifier also appears in the `.entitlements` files and in `hub/printerpilot_hub/`: search for it. Build the
`PrinterPilot` scheme.

### 3. The desktop app

You need Node 22 or later and Rust: `cd desktop && npm install && npm run app:dev`.

### 4. The chat's safety check

The full chat can run commands on your computer, so each step first goes through an approval judge. With no judge built, the hub uses
a simpler assistant instead.

```
cd hub/gate
cargo build --release --locked
mkdir -p ~/.local/share/printerpilot/bin && cp target/release/printerpilot-gate ~/.local/share/printerpilot/bin/
```

The judge's source and its rules are in `hub/gate/vendor/`. It uses the Claude Code you are signed in to on that computer.

**It guards against accidents, not attackers.** It is there to stop a well-meaning AI making a mistake. It will not stop someone, or an
AI, deliberately trying to get round it.

**Some steps need a person's yes, and that needs Owlka.** The question is shown by the Owlka app on the same computer. Without Owlka,
the chat still reads, designs, slices and makes changes that can be undone, but any step that needs a yes is refused and the chat
says so. There is no other way to approve it.

Downloading a script and running it always needs a yes, unless you have said you trust where it comes from. Nobody is trusted to
begin with. To change that, set either of these for the hub, comma-separated:

| Setting | Example |
| --- | --- |
| `PRINTERPILOT_TRUSTED_GITHUB_OWNERS` | `my-org,my-name` |
| `PRINTERPILOT_TRUSTED_DOWNLOAD_HOSTS` | `downloads.example.com` |

If you publish your own builds, these have no default either. A blank one hides its row in Settings, and a signed Mac installer
refuses to build without a source address:

| What | iPhone (`Info.plist`) | Desktop (set when building) |
| --- | --- | --- |
| Privacy page | `PPPrivacyURL` | `PP_PRIVACY_URL` |
| Terms page | `PPTermsURL` | `PP_TERMS_URL` |
| Support email | `PPSupportEmail` | `PP_SUPPORT_EMAIL` |
| Where the installer's source offer points | | `PP_SOURCE_URL` |

### 5. Faster 3D previews (optional)

With Rust installed, `hub/scripts/install_fast_reader.sh` builds a small program that opens big models in the 3D view in a few
seconds. Without it they still open, more slowly.

## Your own keys

No keys are included. Everything below is optional, and each feature stays off without its key.

| For | You need | Where it goes |
| --- | --- | --- |
| Notifications and lock-screen updates | An Apple push key (.p8), its key ID and your team ID | See `hub/printerpilot_hub/push.py` |
| Using the app away from home | A relay you run yourself. **We do not provide one**: the maker's relay is not open to other builds, none is included, and the address in the code is a placeholder that goes nowhere | `PRINTERPILOT_RELAY_URL` on the hub, `defaultRelayURL` in `PrinterPilot/Hub/PairCode.swift`, `DEFAULT_RELAY_URL` in `desktop/src-tauri/src/relay/paircode.rs` |
| Google sign-in | A Google client ID | `PRINTERPILOT_GOOGLE_CLIENT_ID` |
| AI help | Claude Code signed in on the hub's computer, or another provider's key | The app's Settings |
| Thingiverse, MyMiniFactory | Each site's API key | The app's Settings |
| AI-made 3D models | Your own Meshy key | The app's Settings |
| Google Nest cameras | Device Access credentials | See `hub/printerpilot_hub/nest_camera.py` |

Keys are kept in the Mac's Keychain or Windows Credential Manager, never in a file in this repository.

## Model sites

| Site | What you get |
| --- | --- |
| Thingiverse, MyMiniFactory | Search, model pages and AI search inside the app, through each site's official API and your own key |
| MakerWorld, Printables | Search, browse, filters, model pages, comments, "fits my printers", AI search and adding a model to your Library, inside the app |

**MakerWorld and Printables have no official API.** PrinterPilot uses the same web interface their own pages use. It is unpublished, so
it may change or stop working at any time. You must follow each site's terms, and each designer's licence.

* **Printables** is asked by a plain client that says what it is (`PrinterPilot/1.0`).
* **MakerWorld** model pages are asked for the same way. Everything else goes through your own browser, which you opened and cleared
  yourself: the app's own web page, or your Chrome on the hub's computer. Nothing is forged. Downloads use your own sign-in.
* **If a site shows a bot check, you see it.** PrinterPilot never answers it and never tries to get round it.
* **Requests only follow something you did.** Nothing crawls a site. One tap is normally one request; an AI search makes several, at most
  24 for one question over all the sites, spaced out.
* **To switch a site off**, make a file called `model_sites_off` in the hub's config folder with one name per line: `makerworld`,
  `printables`, `thingiverse` or `myminifactory`. It takes effect at once, in both apps, in AI search and in the chat.

## Try it without a printer

`python3 tools/madeup_workshop.py` runs the real hub with invented printers. See `tools/workshop/README.md`.

## Tests

```
cd hub && .venv/bin/python scripts/run_tests_chunked.py --hub-only
cd hub/gate && cargo test
cd desktop && npm test && npm run test:rust
```

Some tests need files that are not ours to share (other people's models) and are skipped.

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md) to send a change. Read [SECURITY.md](SECURITY.md) before running the hub, and use it to report
a security problem privately.

## Licence

The hub, the desktop app and the approval judge are AGPL-3.0. The iPhone app is Apache-2.0. Details, and the third-party
software used, are in [docs/POLICY-LICENCES.md](docs/POLICY-LICENCES.md).

Comments in the code sometimes name design notes, plans or repositories that are not published here.

The code is free to use. The PrinterPilot name and icon are not: see [TRADEMARKS.md](TRADEMARKS.md).
