# Instructions for the AI assistant applying this patch

You are helping the owner install a **small, already-finished patch** to their
Testarossa / JARVIS Windows observer. The patch is complete and tested.
**Your job is to copy two files into place and verify them. It is not to
review, improve, refactor, or "clean up" anything.**

If you feel the urge to change something, stop and ask the owner instead.

---

## 1. What is in this folder

| File | What it is |
|---|---|
| `observer.py` | Patched replacement for `C:\AI\JARVIS\ComputerAwareness\observer.py` |
| `blender_window_capture.py` | Patched replacement for `C:\AI\JARVIS\ComputerAwareness\blender_window_capture.py` |
| `test_observer_fixes.py` | Optional tests (see section 6) |
| `INSTALL.txt` | Short human summary |

Expected SHA-256 of the two files you are installing:

```
83d519361da003810b28927b8f3cb28281e615ae9d961fb05ab5d7f049f10426  observer.py
cf58a96c6fe42da360553d97cdde2b09e59377a2cdc3fc935a8b660998745ea2  blender_window_capture.py
```

If the hashes do not match, the files were altered in transit. Stop and tell
the owner. Do not "fix" them.

## 2. What the patch does (for your understanding only)

- Restores two lookup tables, `_CONTROL_KEYS` and `_CONTROL_APPS`, that were
  accidentally deleted from the live `observer.py`. Without them
  `launch_app`, `press_key` and `press_chord` crash with `NameError`.
- Makes the Blender capture explain *why* it can't see Blender (not running,
  minimized, no window, blank frame, render failed) instead of crashing the
  connection.
- Finds Blender by program name (`blender.exe`) in any folder, not only
  `D:\blender\blender.exe`.
- Re-sends the last good Blender frame for up to 120 seconds when Blender is
  minimized, tagged as stale.
- Stops writing a full traceback to `observer.py.errors.log` for every missed
  Blender frame.
- Makes the observer retry binding to its network address every 5 seconds
  instead of exiting if the adapter isn't up yet.

## 3. HARD RULES: do not break these

1. **Do not edit the two patched files.** Copy them byte-for-byte. Do not
   reformat, re-indent, "tidy", add type hints, rename anything, or paste them
   through a chat window or an editor that rewrites them.
2. **Keep Windows line endings (CRLF).** Both files are pure CRLF. Copy the
   files; do not retype or re-save them. Verify with the hashes in section 1.
3. **Do not change these values** in `observer.py`, ever:
   `BIND = "172.30.50.1"`, `PORT = 8766`, `ALLOWED_CLIENT = "172.30.50.10"`,
   `BLENDER = r"D:\blender\blender.exe"`, `KEY_PATH`, or anything touching
   HMAC, timestamp, nonce, or client-IP checks. These are security controls.
   Do not "make it listen on 0.0.0.0" or "relax" any check.
4. **Do not touch `observer.key`** or any key, token, or credential file. Do not
   print, copy, or upload their contents.
5. **Do not edit anything else.** Not the Blender bridge, not
   `foreground_authorizer.py`, not `window_selection.py`, not the UI server, not
   the `.ps1` launcher, not the Godot project.
6. **Do not merge, delete, or "deduplicate" the many `observer.py.*` backup
   files or the other copies of the observer.** They are the owner's safety net.
7. **Do not install new packages**, upgrade Python or Pillow, or change
   firewall rules, scheduled tasks, or services.
8. **Do not run the optional tests against the owner's real folder** (see
   section 6).
9. **Do not delete or overwrite `observer.py.errors.log`.** It is evidence.
10. **Do not claim something works unless you actually ran the check.** If you
    could not run a step, say so plainly.

## 4. Before you start: one thing to check

There are **two different observer installs**, and only one should be running:

- `C:\AI\JARVIS\ComputerAwareness\`: the live copy this patch targets. It has
  the Blender capture feature.
- `%LOCALAPPDATA%\Testarossa\ComputerAwareness\`: an older copy installed by
  `Testarossa-ComputerAwareness.ps1`. It has **no** Blender capture.

Find out which one is currently running (look at the command line of the
`python.exe` process listening on port 8766), and **tell the owner**. If the
`%LOCALAPPDATA%` one is running, Blender can never be read no matter what this
patch does. **Do not "fix" this yourself.** Report it and let the owner choose.

## 5. Procedure

Run these in a normal PowerShell window as the owner's user. Do not elevate
unless a step truly fails without it, and say so if you do.

**Step 1: Stop only the observer process.**
Find the `python.exe` running `observer.py` (and nothing else) and stop it.
Do not stop Blender, the bridge, or the authorizer unless the owner says so.

**Step 2: Make a timestamped backup of the two current files.**

```powershell
$dir = "C:\AI\JARVIS\ComputerAwareness"
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
Copy-Item "$dir\observer.py" "$dir\observer.py.before-patch-$stamp.bak"
Copy-Item "$dir\blender_window_capture.py" "$dir\blender_window_capture.py.before-patch-$stamp.bak"
```

Confirm both `.bak` files exist before continuing.

**Step 3: Copy the two patched files over the originals** (replace, do not
edit):

```powershell
$src = "<folder containing the patch files>"
Copy-Item "$src\observer.py" "$dir\observer.py" -Force
Copy-Item "$src\blender_window_capture.py" "$dir\blender_window_capture.py" -Force
```

**Step 4: Verify the hashes** match section 1:

```powershell
Get-FileHash "$dir\observer.py" -Algorithm SHA256
Get-FileHash "$dir\blender_window_capture.py" -Algorithm SHA256
```

If either differs, restore the backups (section 8) and report.

**Step 5: Syntax-check with the owner's own Python** (it is Python 3.13):

```powershell
& "C:\Users\GarlicNightmare\AppData\Local\Programs\Python\Python313\python.exe" -m py_compile "$dir\observer.py" "$dir\blender_window_capture.py"
```

No output means success. Any error means restore the backups and report.

**Step 6: Start the observer the same way the owner normally starts it.**
If you don't know how, ask. Do not invent a new startup method.

**Step 7: Check it is alive.** Confirm a `python.exe` is listening on
`172.30.50.1:8766`. Then look at the end of `observer.py.errors.log`:
there should be **no** new `NameError` and no Python traceback from starting up.

## 6. About `test_observer_fixes.py`

It is optional and only for a throwaway copy. It needs a dummy
`observer.key`, and it starts a local test server. **Never** run it inside
`C:\AI\JARVIS\ComputerAwareness` and never create or overwrite a real
`observer.key`. If you want to run it, copy `observer.py`,
`blender_window_capture.py`, `window_selection.py` and the test into a
temporary folder, add a file named `observer.key` containing 64 hex
characters (for example 32 repeats of `a1`), and run
`python test_observer_fixes.py`. Expect 13 passing tests. If you skip this,
that is fine.

## 7. How to confirm it works (ask the owner to do the visible parts)

| Situation | Expected result |
|---|---|
| Blender open and visible | Blender panel shows live frames |
| Blender minimized | Last frame keeps showing for up to ~2 minutes, then a clear "minimized" reason (the observer sends HTTP 503 with `"reason":"minimized"`) |
| Blender closed | A clear "not running" reason, not a crash |
| Ask Testarossa to open Notepad / press a key | Works (used to raise `NameError`) |
| `observer.py.errors.log` | No flood of tracebacks; at most one short "Blender unavailable (...)" line per reason every 5 minutes |

**Known limits. Do not try to fix these as part of this task:**
- A minimized Blender still cannot be seen *live*. Doing that needs a render
  from inside Blender via the bridge, which is a separate piece of work.
- The UI text "Windows observer unreachable" comes from UI code that is not in
  this patch. It will not change until that UI reads the new reason.
- The Screen panel error "Could not start observation" and the chat stuck on
  "Thinking..." (`ConnectionResetError`) are separate problems. Report what
  you see; don't improvise fixes.

## 8. Rollback

If anything fails, stop the observer, then:

```powershell
Copy-Item "$dir\observer.py.before-patch-$stamp.bak" "$dir\observer.py" -Force
Copy-Item "$dir\blender_window_capture.py.before-patch-$stamp.bak" "$dir\blender_window_capture.py" -Force
```

Start the observer again and tell the owner it was rolled back and why.

## 9. When you finish, report exactly this

1. Which observer copy was running before you started (`C:\AI\JARVIS` or
   `%LOCALAPPDATA%`).
2. The two SHA-256 hashes you measured after copying.
3. Whether `py_compile` passed.
4. Whether the observer is listening on `172.30.50.1:8766`.
5. Whether new errors appeared in `observer.py.errors.log`.
6. Anything you did **not** do or could not verify.

Do not add suggestions for other changes unless the owner asks.
