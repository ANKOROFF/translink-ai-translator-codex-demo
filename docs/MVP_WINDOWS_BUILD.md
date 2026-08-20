# Windows portable build

Run on a Windows build machine from the repository root. Python **3.12 or
newer** is required; a Python 3.9 installation on `PATH` is not sufficient.
The script prefers the Windows Python Launcher (`py`) and validates the actual
interpreter before doing any work.

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\build_windows.ps1
```

The script installs the project and PyInstaller in the selected Python
environment, builds a one-folder executable with static UI assets, creates an
isolated `.build-venv`, creates `input`, `output`, `data` and `logs`, then
produces `dist\TranslinkTranslator.zip`. It invokes the venv's Python
explicitly and checks every pip/PyInstaller exit code. A ZIP is created only
after `TranslinkTranslator.exe` and the bundled UI asset have been verified.
Failed setup or builds fail closed and never print a success message.

The customer ZIP is self-contained and does not require Python on the customer
machine.

Final Windows verification is required: extract the ZIP under a standard user
directory, launch the EXE, configure an API key, upload a synthetic document,
and confirm that the browser opens and output is produced. The portable MVP is
not an MSI, Windows service or updater.
