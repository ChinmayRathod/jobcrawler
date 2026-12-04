# Run Job Scout on Windows

## First setup

1. Install **Python 3.11 or newer**. In a new terminal, `py -3 --version` or `python --version` should show a supported version.
2. Copy or extract the whole project to a writable folder, for example `C:\Apps\JobScout`. Keep `backend`, `scripts`, and the batch files together. **Do not copy `.venv` from another machine or location.**
3. Double-click [start-app.bat](start-app.bat). It creates `.venv`, installs missing dependencies, starts the app, and opens [Job Scout](http://127.0.0.1:8000). First setup requires internet access; subsequent launches reuse the environment.

No Node.js, separate database server, or manual environment activation is needed. `start-app.cmd` remains an alternative entry point.

## Start and stop

| Action | File | Effect |
| --- | --- | --- |
| Start | [start-app.bat](start-app.bat) | Starts the UI and scheduler; enabled alerts resume. |
| Stop | [stop-app.bat](stop-app.bat) | Stops this project's app process tree, including scheduled checks and deliveries. |

Keep the startup terminal open and the computer awake while you want checks to run. Closing the browser only closes the UI; the app keeps running.

To stop, double-click `stop-app.bat` and read its result. Alternatively, press **Ctrl+C** in the startup terminal. Once stopped, the browser page cannot load new data until you start the app again. A startup terminal left open after the stop command can be closed.

The stop launcher uses the included `scripts\stop-app.ps1` helper. It matches this folder's `.venv\Scripts\python.exe` running `-m jobcrawler.web`, then terminates that process and its children. It works with custom ports and database paths. It does not stop unrelated Python programs or apps from other project folders. Use the same Windows account that started the app. If you launched with a different Python environment, use Ctrl+C in that terminal.

Stopping does **not** delete jobs, applied marks, search settings, or notification history. It leaves the saved alert-enabled setting intact, so scheduled checks resume when the app starts again. To keep notifications disabled after a restart, turn them off in **Telegram alerts** and save before stopping.

The stop batch file terminates the process immediately. A running check will be marked interrupted on the next startup; jobs already committed remain saved. If a Telegram delivery was in flight, its status may become uncertain and need review in notification history before retrying.

## Scheduled Telegram checks

1. Start the app and open **Telegram alerts**.
2. Enter your bot token and select your chat. See [Telegram setup](docs/telegram-alerts.md) for creating a bot.
3. Select companies, keywords, location, and the per-company job limit. Choose newly discovered jobs, newer employer updates, or both.
4. Enable scheduled checks and save the settings.

The backend saves these preferences. It avoids overlapping checks and respects company cooldowns. Recent unapplied jobs qualify by employer dates; each scheduled run uses yesterday's date in India time. The UI shows schedule status, check results, and delivery history. Keep the app running, the computer awake, and internet connected for notifications.

## Commands and custom options

From the project folder in PowerShell or Command Prompt:

```powershell
.\start-app.bat
.\stop-app.bat --no-pause
```

`--no-pause` makes the stop command return immediately after reporting the result. Without it, the window waits for a keypress so you can read the message. It exits with `0` when stopped or already stopped, `1` on failure, and `2` for invalid arguments.

To use a different port or database, choose the options at startup:

```powershell
.\start-app.bat --port 8001 --db "data\my-jobs.sqlite3"
```

Open `http://127.0.0.1:8001` in this example. The stop launcher stops all app instances launched through this project's environment, regardless of port. Run only one application instance per database.

## Read the logs and inspect a crawl

Open [Diagnostics](http://127.0.0.1:8000/diagnostics) from the sidebar. It refreshes automatically and shows worker use, active companies, scheduled eligibility, upstream cooldowns, and the 25 most recent finished company crawls. A check ID lets you match a row to the log. Unknown metrics on older checks mean those values were not recorded.

The startup terminal and `data\logs\job-scout.log` show lifecycle messages. The file rotates at about 2 MB and keeps three older files. Follow it from another PowerShell window:

```powershell
Get-Content .\data\logs\job-scout.log -Tail 30 -Wait
```

For a one-worker comparison, stop the running app with **Ctrl+C**, then start it again:

```powershell
.\start-app.bat --crawl-workers 1
```

Use `--log-level DEBUG` for additional application detail or `--log-file "data\logs\pilot.log"` for a separate run log. Log timestamps use UTC. Diagnostics displays dates in your browser's time zone.

History cleanup runs at app startup and on India date rollover. It retains 30 calendar dates of crawl and Telegram delivery history, including today. Saved jobs and applied marks remain in the database.

## Verify safely

From the project root after first setup, run:

```powershell
.\scripts\verify-app.ps1
```

The command runs named offline checks for concurrent workers, shared upstream cooldowns, restart recovery, Diagnostics, and safe logging. It prints **Verification passed** and exits with code `0` when all checks pass. A failing test reports its name and returns a nonzero exit code. The checks use temporary databases and simulated responses. You can run the command while the app is open.

For all backend tests, run:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s backend/tests -v
```


## Move to another Windows machine

For a fresh installation, copy the project without `.venv` or `data`, then follow the first-setup steps.

To keep your existing collection:

1. Pause Telegram alerts, let active checks and deliveries finish, then stop the app on the old device.
2. Copy the project without `.venv` and without any `.telegram-token` files. Keep `data\jobs.sqlite3`, or your custom database file, in the corresponding location on the new machine.
3. Run `start-app.bat` on the new machine. It creates a new Python environment.
4. Enter the Telegram bot token again and enable alerts on the new machine only. Windows-encrypted token files belong to the original account and should not be transferred.

The database preserves jobs, applied marks, alert preferences, scan progress, and notification history. Browser preferences such as the Opportunities date picker must be selected again. Leave alerts disabled on the old device to avoid duplicate notifications from two separate installations.

## Troubleshooting

- **Python is missing:** install Python 3.11+ and reopen the launcher.
- **Copied or incomplete environment:** close the app, rename `.venv` to `.venv-old`, and start again. Keep `data`.
- **Port already occupied:** stop the previous app. If another program uses that port, choose a different `--port`. The stop launcher will not terminate that other program.
- **No matching app found:** it is already stopped, or was launched through another environment or project folder. Stop that instance in its own terminal.
- **Unable to stop:** use the Windows account that started the app, or press Ctrl+C in its startup terminal. The helper reports failures instead of stopping arbitrary processes.
- **PowerShell script blocked by device policy:** the stop launcher sets an execution policy only for its helper process; it does not change machine settings. If your organization still blocks it, use Ctrl+C.
- **No Telegram messages:** confirm alerts are enabled, inspect the last check and delivery status, and keep the computer awake with internet access. Stopping the app also stops its scheduler.

These batch files run the app locally. They do not install a Windows service or configure startup on login. For application behavior and provider details, see [README.md](README.md).
