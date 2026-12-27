# Skip objects mid-print

One part came loose, but the rest of the plate is fine? Skip just that part and let the others finish, without pausing or using the cloud.

## Before you start

- Python 3.8 or newer, and `curl` (included with Windows 10/11 and macOS)
- On the printer: **LAN Only** and **Developer Mode** turned on
- In the slicer: **Label objects** turned on, with at least two objects on the plate
- The computer and printer on the same network

## Install

```
git clone https://github.com/amankrokx/skip-objects-midprint
cd skip-objects-midprint
pip install -r requirements.txt
```

## Use it

```
python gui.py
```

1. Enter the access code from the printer's WLAN screen. The IP and serial number are usually found for you.
2. Click the part that failed, on the plate map or in the list.
3. Click **Skip selected** and confirm. **A skip can't be undone.**

Prefer the terminal?

```
python skip.py              # list the parts, changes nothing
python skip.py skip 390     # skip by ID or part of the name
python skip.py --save       # remember the printer and access code
```

It won't skip parts that are already finished. If you choose everything that's still printing, it tells you to stop the print instead.

## Supported printers

| Printer | Status | Notes |
|---|---|---|
| Bambu Lab P1S | ✅ Confirmed | Firmware 01.10.00.00 |
| Bambu Lab P1P, X1, X1C, A1, A1 mini | 🟡 Untested, likely to work | Should use the same local commands |
| Bambu Lab X1E, P2S, H2 series | ❔ Unknown | Reports welcome |
| Other brands | ❌ No | Klipper has its own `EXCLUDE_OBJECT` command |

**Tried another printer?** Open an issue or a pull request with the model, the firmware version and whether the skip worked. Test it on a cheap print with a few small objects.

## If something goes wrong

- **Printer not found:** enter the IP and serial number yourself.
- **Can't download the job file:** the file has to be on the printer's storage. Jobs sent over LAN usually are.
- **"Sliced without Label objects":** turn that setting on and slice again. It can also be off when the plate has only one object.

## How it works

It downloads the current job from the printer over FTPS, reads the object IDs from it, and sends a `skip_objects` command over MQTT.

## Privacy and safety

- Everything stays on your local network. The page only opens on your own computer.
- The access code is saved only if you ask, as plain text in `.skip-objects.json` in your home folder.
- The printer uses a self-signed certificate that this tool doesn't verify, so use it only on a network you trust.

This is an unofficial project, not affiliated with or endorsed by any printer maker. Use it at your own risk.

## License

[GPL-3.0](LICENSE). You're free to use, change and share this. If you distribute it or a modified version, you must share the source under the same license.
