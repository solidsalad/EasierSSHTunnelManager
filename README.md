# Easier SSH Tunnel Manager

> Fork of [ProjectMakersDE/EasySSHTunnelManager](https://github.com/ProjectMakersDE/EasySSHTunnelManager) with the changes from upstream PRs #2 to #6 merged:
>
> | Change | Upstream PR |
> |---|---|
> | Tunnels keyed by id, ports closed on stop with ControlMaster in ~/.ssh/config, optional user/port, Ayatana tray support, English labels | [#2](https://github.com/ProjectMakersDE/EasySSHTunnelManager/pull/2) |
> | Running / Connecting / Stopped / Offline status, ssh errors in a Messages column, ON/OFF switch per row, Start all / Stop all, open in terminal, quit confirmation | [#3](https://github.com/ProjectMakersDE/EasySSHTunnelManager/pull/3) |
> | Detection of tunnels opened outside the app | [#4](https://github.com/ProjectMakersDE/EasySSHTunnelManager/pull/4) |
> | Tunnel colors and a dark theme | [#5](https://github.com/ProjectMakersDE/EasySSHTunnelManager/pull/5) |
> | Autostart question in install.sh | [#6](https://github.com/ProjectMakersDE/EasySSHTunnelManager/pull/6) |
>
> Only in this fork:
>
> | Change |
> |---|
> | Color picker with presets, your colors, recent colors and shades per color |
> | Duplicate a tunnel; clicking the selected row opens Edit |
> | Fedora, Arch and openSUSE support in install.sh, window mode without a tray |
> | Settings window, ZeroOmega export with a preview, optional auto switch rules learned per tunnel |
> | Start all / Stop all in the tray menu, a notification when a tunnel stops unexpectedly |
>
> The app is renamed to Easier SSH Tunnel Manager: command `easier_ssh_tunnel.py`, config in `~/.config/easier-ssh-tunnel/`. On first start it copies the tunnels from `~/.config/easy-ssh-tunnel/`, so it can be installed next to the original.
>
> The screenshots below use demo tunnels on example.com hosts.

![Logo](icons/logo.png)

**A simple, user-friendly GUI application for managing SSH tunnels on Linux.** Easier SSH Tunnel Manager lets you create, configure, and monitor local, remote, and dynamic SSH tunnels through an intuitive interface with system tray integration.

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Python 3.6+](https://img.shields.io/badge/python-3.6+-blue.svg)](https://www.python.org/downloads/)
[![GTK 3](https://img.shields.io/badge/GTK-3.0-green.svg)](https://www.gtk.org/)

---

## Screenshots

### Main Window
![Main Window](screenshots/main-window.png)

*Main window: ON/OFF switch, tunnel color, status and the last ssh error per tunnel.*

### System Tray Integration
![System Tray](screenshots/system-tray.png)

*Tray menu: status on the left (🟢 running, 🟡 connecting, 🔴 stopped, 🟠 external, ⚪ offline), tunnel color on the right. Click a tunnel to switch it on or off; Start all / Stop all below the list.*

### Add/Edit Tunnel Dialog
![Add Tunnel](screenshots/add-tunnel.png)

*Tunnel dialog. Click the color to open the picker. User and Port left empty are taken from `~/.ssh/config`.*

### Color Picker
![Color Picker](screenshots/color-picker.png)

*Theme presets, your colors, recent colors, and five shades of the selected color.*

### Settings
![Settings](screenshots/settings.png)

*Import and export, ZeroOmega export, site tracking and the browsers used for it.*

### ZeroOmega Export Preview
![ZeroOmega Export Preview](screenshots/export-preview.png)

*What the export adds or changes in your ZeroOmega backup, and learned rules an existing rule already covers.*

---

## Features

- **System Tray Integration:**
  - Icon appears in the top bar (system tray)
  - Left-click: Quick menu showing all tunnels with status indicators
  - Click on tunnel name to toggle it on/off
  - "Open terminal for" submenu: an ssh session to a tunnel's host in the default terminal
  - Each tunnel shows its status (🟢 running, 🟡 connecting, 🔴 stopped, 🟠 external, ⚪ offline) and local port
  - One item to start all tunnels, or stop all when any runs
  - A desktop notification when a tunnel stops unexpectedly
  - The icon shows the state: white when nothing is started, green when every started tunnel runs, orange when some of them stopped, red when all of them stopped
  - A red badge on the icon counts the notifications: stopped tunnels and tunnels opened outside the app that you did not acknowledge yet
  - "Manage Tunnels..." option to open the full configuration GUI

- **Multiple Tunnel Types:**
  - Local port forwarding (`-L`): Forward a local port to a remote destination
  - Remote port forwarding (`-R`): Forward a remote port to a local destination
  - Dynamic port forwarding (`-D`): Create a SOCKS proxy

- **Easy Management:**
  - Add, edit, and remove tunnel configurations
  - Start and stop tunnels with the ON/OFF switch on each row or with the toolbar buttons
  - Start all or stop all tunnels at once
  - View tunnel status in real-time, with the last ssh error (for example a port that is already in use) in the Messages column
  - Open an interactive ssh session to a tunnel's host in the default terminal
  - Tunnels opened outside the app (a plain `ssh -D/-L` in a terminal, or a forward on a shared ControlMaster connection) appear in the list as External while they are open; select one to **Add** it (a permanent entry), **Acknowledge** it (clears it from the tray badge) or **Close & remove** it. They stay listed until logout, and their switch can start them from the app
  - Duplicate a tunnel with the next free port and a neighbouring shade of its color
  - Export SOCKS tunnels to ZeroOmega, optionally with auto switch rules learned per tunnel
  - Persistent configuration storage

- **User-Friendly Interface:**
  - Dark GTK3 interface
  - A color per tunnel, shown in the list and as a dot in the tray menu
  - Color picker with 24 theme presets, your colors, recent colors and 5 shades of the selected color (2 tints, the color, 2 darker shades); a custom color can be added with the GTK color editor, changed by clicking it again, and removed in edit mode
  - Simple dialog for configuring tunnels
  - Real-time status indicators

## Requirements

- Python 3.6+ with PyGObject and pycairo
- GTK 3 GObject introspection
- AyatanaAppIndicator3 or AppIndicator3 introspection, for the tray icon (optional: without it the app runs as a window)
- OpenSSH client
- `ss` from iproute2, for status and port detection

## Installation

### Install with install.sh (recommended)

```bash
git clone https://github.com/solidsalad/EasierSSHTunnelManager.git
cd EasierSSHTunnelManager
sudo ./install.sh
```

install.sh detects the package manager (apt, dnf, pacman or zypper) and:
- installs the dependencies listed below for your distribution
- copies the app to `/usr/local/bin/easier_ssh_tunnel.py` and the icons to `/usr/local/share/easier-ssh-tunnel/`
- adds "Easier SSH Tunnel Manager" to the applications menu
- on GNOME without tray support, installs the AppIndicator extension where the distribution packages it and prints how to enable it
- asks whether to start the app at login

### Dependencies per distribution

| Distribution | Command |
|---|---|
| Ubuntu 22.04+, Debian 12+, Linux Mint, Pop!_OS | `sudo apt-get install python3 python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1 iproute2 openssh-client` |
| Fedora (RHEL, Rocky, Alma: enable EPEL first) | `sudo dnf install python3 python3-gobject python3-cairo gobject-introspection gtk3 libayatana-appindicator-gtk3 iproute openssh-clients` |
| Arch Linux, Manjaro, EndeavourOS | `sudo pacman -S --needed python python-gobject python-cairo gtk3 libayatana-appindicator iproute2 openssh` |
| openSUSE Tumbleweed, Leap | `sudo zypper install python3 python3-gobject python3-gobject-cairo python3-gobject-Gdk typelib-1_0-Gtk-3_0 typelib-1_0-AyatanaAppIndicator3-0_1 iproute2 openssh-clients` |

On older Debian and Ubuntu releases without the Ayatana package, use `gir1.2-appindicator3-0.1` instead.

install.sh was tested on 2026-10-02 in containers of Ubuntu 24.04, Debian 12, Fedora (latest), Arch Linux (latest) and openSUSE Tumbleweed: dependencies install, the app starts under a virtual display, falls back to window mode without a tray, and reports ssh errors. The tray icon itself was tested on Ubuntu 24.04 GNOME.

### Tray icon per desktop

| Desktop | Tray icon |
|---|---|
| KDE Plasma, Cinnamon, Xfce 4.16+ | built in |
| GNOME on Ubuntu | works out of the box (Ubuntu AppIndicators extension) |
| GNOME on Fedora, Debian, Arch, openSUSE | needs the "AppIndicator and KStatusNotifierItem Support" extension, see below |

Enable the GNOME extension after installing it (install.sh installs the package on Fedora, Debian and Arch; on openSUSE get it from [extensions.gnome.org](https://extensions.gnome.org/extension/615/appindicator-support/)), then log out and back in:

```bash
gnome-extensions enable appindicatorsupport@rgcjonas.gmail.com
```

When no tray is available the app opens its window instead of hiding in the tray, and closing the window quits it.

### Run without installing

After installing the dependencies for your distribution:

```bash
cd EasierSSHTunnelManager
./easier_ssh_tunnel.py
```

### Updating to Latest Version

The app compares itself with the version on this repository's `master` branch:
- **Settings → Search for updates** shows whether a newer version exists, with the latest change, and offers **Install update**. The app then replaces itself and restarts; running tunnels are switched on again.
- Once a day the app checks by itself and shows a notification when there is a new version.
- From a terminal: `easier_ssh_tunnel.py --update`

The update replaces the app wherever it is installed. A system-wide install (`/usr/local`) asks for your password. New dependencies are not installed by an update; run `sudo ./install.sh` from a fresh clone for that.

Your tunnel configurations in `~/.config/easier-ssh-tunnel/` are kept.

## Usage

### Running the Application

**With System Tray (default):**
```bash
./easier_ssh_tunnel.py
```

The application will start minimized to the system tray. Look for the network icon in the top bar.

**Without System Tray (window only):**
```bash
./easier_ssh_tunnel.py --no-indicator
```

### Using the System Tray

1. **Click the icon** in the top bar to open the quick menu
2. You'll see all configured tunnels with status indicators:
   - 🟢 = running, the local port is open
   - 🟡 = connecting, ssh is running but the port is not open yet
   - 🟠 = external, the port is held by an ssh process outside the app
   - 🔴 = stopped, the tunnel was switched on but the connection went down
   - ⚪ = offline, the tunnel is switched off
3. **Click on a tunnel name** to toggle it on/off. Left and right click do the same: the tray reports a click without the mouse button.
4. **Open "Open terminal for"** and click a tunnel to run `ssh [user@]host` in the default terminal. The tunnel stays as it is.
5. **Click "Start all"** to start every tunnel; while any runs it reads **"Stop all"**
6. **Click "Manage Tunnels..."** to open the full configuration window
7. **Click "Quit"** to exit the application

### Managing Tunnels

1. Click **"Manage Tunnels..."** from the tray menu or run with `--no-indicator`
2. Use the toolbar buttons:
   - **New** - Create a new tunnel configuration
   - **Edit** - Modify an existing tunnel
   - **Duplicate** - Open Add prefilled with the selected tunnel, the next free local port and a neighbouring shade of its color
   - **Remove** - Delete a tunnel configuration, after an "are you sure" (Cancel is the default)
   - **Start all** / **Stop all** - Start every tunnel that is not open, or stop every tunnel started by the app
   - **Start** - Activate a tunnel
   - **Stop** - Deactivate a tunnel; on a stopped tunnel this clears it to offline
   - **Settings** - Import / export, ZeroOmega export and site tracking, see [Settings](#settings-1)
   - **Terminal** - Open `ssh [user@]host` in the default terminal (`x-terminal-emulator`). Greyed out until a tunnel is selected. When the tunnel is not open, a dialog offers **Start tunnel**, **Open SSH session** or **Both**; the ssh session alone does not open the tunnel's port.
   - **Mount** - Mount the selected host's files, from `/`, at `~/mnt/<tunnel name>` with `sshfs`, so a remote folder opens like a local one. When it is mounted, the button offers **Open in VS Code** (the ssh user's home), **Open folder** and **Unmount**. Needs `sshfs` (`sudo apt install sshfs`) and a login without a password prompt (key or agent). Mount asks for a remote user first: leave it empty to mount as your ssh user, or name another user (e.g. a colleague's account) to open the files as that user through `sudo -u` on the host, at `~/mnt/<tunnel name>-as-<user>`: the ssh login stays your own user, only the files are opened as the other user. Open folder and Open in VS Code then go straight to that user's home. On a mounted host, **Change user** opens the same files as another user and then closes the current mount (it stays when the new one fails): it asks for the user, then for your sudo password when sudo wants one, and says so in a dialog when sudo refuses (no rights for that user) or the mount fails. A wrong sudo password asks again ("Sorry, try again."), as sudo does in a terminal, until you cancel or the host stops accepting attempts. Your ssh user needs sudo rights there; when sudo wants a password, the app asks for it and sends it to sudo through the ssh connection, it is not stored. A mount that is still in use when you unmount it (a file manager looked into it) is detached and closes when the last program lets go.
3. The switch at the start of each row shows whether the tunnel's port is open and follows the connection: it turns off when ssh exits.
   Only the switch turns a tunnel on or off. Clicking the row that is already selected opens Edit.
4. **Quit** (tray menu, or closing the window with `--no-indicator`) stops every tunnel the app started. When tunnels are running, the app asks first.

### Tunnel Status

| Status | Meaning |
|---|---|
| Running | ssh runs and the local port is open |
| Connecting | ssh runs, the local port is not open yet |
| Stopped | the tunnel was switched on, but ssh exited; the Messages column shows why |
| External | the tunnel's port is held by an ssh process outside the app |
| Offline | the tunnel is switched off |

### Settings

The **Settings** button in the toolbar opens a window with three sections:

| Section | Contents |
|---|---|
| Import & export | Import SSH commands, Export SSH commands, Export to ZeroOmega |
| Site tracking for ZeroOmega auto switch | Track which sites each tunnel is used for (off by default), Save site history for editable wildcards (off by default), Manage site history, Clear site history |
| Browsers for direct sites | One switch per browser found on this computer |

Each row says what it stores; the texts change with the settings.

### Export to ZeroOmega

[ZeroOmega](https://github.com/zero-peak/ZeroOmega) is a proxy switching browser extension (the maintained successor of SwitchyOmega). The export writes a ZeroOmega backup file with a SOCKS5 profile (`127.0.0.1:<port>`, the tunnel's color) for every dynamic (`-D`) tunnel.

1. In ZeroOmega's options, open **Import/Export** and click **Make backup**.
2. In this app, choose **Settings → Export to ZeroOmega…** and pick that backup.
3. Check the preview: every profile and auto switch rule with its status (**New**, **Changed** with what changed, or **Unchanged**; tick **Show unchanged** to see everything in ZeroOmega's order), plus learned rules left out because an existing rule already catches those sites first (**Covered**: same profile, **Conflict**: your rule sends them to another profile).
4. Save the merged file, then in ZeroOmega use **Import/Export → Restore from file**.

The export merges into your backup: a profile that already points at a tunnel's port gets the tunnel's color and keeps its name, other tunnels get a new profile, and your auto switch rules and all other settings stay as they are. **Without backup** writes a file with only the tunnel profiles.

#### Auto switch rules from tracked sites (optional)

With **Track visited sites** on, the app learns auto switch rules per tunnel, and the export adds the rules your auto switch does not have yet. Existing rules are never changed and come first.

**This does not track your browsing, and no sites are stored.** When a tunnel opens a connection, ssh names the host (`LogLevel=DEBUG2` reports each host opened through a `-D` tunnel). The app turns that host into a rule for the tunnel right away, for example `*.dri.example.com`, and stores only the rule, in `~/.config/easier-ssh-tunnel/rules.json`. Hosts, pages, paths and times are never written down. **Clear site history** removes the learned rules. Tracking applies to tunnels started after it is turned on.

How rules are chosen, always from all data at once:
- Every site of a tunnel gets the broadest `*.domain` (up to its registrable domain) that catches no site opened without a tunnel and nothing another tunnel uses; rules covered by a broader one are dropped, so the list is as short as possible. `gitlab.dri.example.com` and `vault.dri.example.com` become `*.dri.example.com`, unless `wiki.dri.example.com` is opened directly or `gitlab.uat.dri.example.com` goes through another tunnel; then they become `*.gitlab.dri.example.com` and `*.vault.dri.example.com`.
- IP addresses get an exact rule.
- Rules of different tunnels never overlap. When a host moves to another tunnel, the latest tunnel wins it.
- At export, rules of a tunnel that differ in only some labels are merged into one ZeroOmega wildcard that keeps what they share: `*.poa-anpr-a.antwerpen.be` and `*.poa-anpr.antwerpen.be` become `*poa-anpr*.antwerpen.be`, three `…prod.inuits.eu` rules become `*prod.inuits.eu`. A merged wildcard is only used when it still catches no site opened without a tunnel and nothing of another tunnel (checked with ZeroOmega's matching).
- Sites without a tunnel get no rule: they use ZeroOmega's default profile.

Two ways of storing, with the same rules:

| Setting | Stored | Difference |
|---|---|---|
| Default | only the rules (`rules.json`) | When a broad rule has to narrow (a site under it is opened directly or by another tunnel), its sites are not known anymore: they go direct until the tunnel uses them again, and then get their narrower rule. Another tunnel never gets a rule covering that area meanwhile. |
| **Save site history for editable wildcards** | also the host names per tunnel (`hosts.json`) | Narrower rules are computed right away, and **Manage site history…** lets you delete single hosts. |

With the site history saved, **Manage site history… → Fill from browser history** fills it retroactively. Browsers do not record which proxy a page used, so the app reads ZeroOmega's own settings straight from the browser profile (its extension storage, read from a temporary copy; Chromium-based browsers) and runs every host from the enabled browsers' history through ZeroOmega's auto switch rules, first match wins. Hosts that end up on a profile using a tunnel's port are added to that tunnel's site history, and the rules are recomputed. Hosts that end up direct are not stored.

To know which sites you open without a tunnel, the app reads the local history of the browsers checked under **Browsers for direct sites** (Brave, Chrome, Chromium, Edge, Vivaldi, Opera, Firefox, LibreWolf, Zen, Waterfox, including Flatpak and Snap installs) every 30 minutes and at export, from a temporary copy, and keeps it in memory only. A learned rule that turns out to catch such a site is dropped, and the tunnel learns a narrower one the next time it is used. Turning tracking on enables every browser installed at that moment; a browser installed later starts switched off until you enable it.

### Tunnels Opened Outside the App

Every 5 seconds the app looks for local ports held by `ssh` processes it did not start. A tunnel in the list whose port is held this way shows as **External**. One on a port that no saved tunnel uses is added to the list and the tray menu. Once its ssh process has stopped, it stays listed as off, and its switch starts the same tunnel from the app. The next start of the app drops the ones that are off by then; open ones and ones the app runs stay until you log out or restart the PC (they are kept in `$XDG_RUNTIME_DIR`). Its ON switch is orange, like every tunnel held by an ssh process outside the app.

The user and SSH port are the ones the ssh process connects with: from its own arguments, else from your ssh config (`ssh -G`, which reads the config without connecting). Its message names the program that started it and that program's folder, e.g. `opened outside the app by python -m ipykernel_launcher in ~/notebooks (ssh pid 4242)`.

Until you acknowledge it, such a tunnel counts in the tray badge and its message starts with **New**. While one is selected, three buttons take the place of Edit, Duplicate and Remove:

| Button | Effect |
|---|---|
| **Acknowledge** (orange; **Ack** when space is short) | Takes it out of the tray badge while that ssh process runs; a new ssh process on the port counts again |
| **Edit look** (in Acknowledge's place once acknowledged) | Changes its name and color; the connection settings are shown but stay as the ssh process opened them |
| **Add** | Saves it as a permanent tunnel entry (also acknowledges it); a running tunnel keeps running |
| **Close & remove** (red) | Stops it (asks first when an ssh process outside the app holds it) and takes it out of the list |

### Tunnel Info

The round **i** at the end of each row (dark, lighter on the selected or hovered row) shows the tunnel's usage. Hovering it gives a summary as a tooltip (open for, routing now, traffic); clicking it opens a panel next to it with more: when its ssh process started and whether the app or something else started it, which programs have a connection open through it now, the bytes sent and received on its ssh connection since it opened and in the last 10 minutes (sampled every 30 seconds; shorter when the app has not watched it that long; encryption included; for a forward on a shared ControlMaster connection that is the whole connection), and its connection settings. The panel refreshes every 2 seconds.

In the tray menu, a new one has a submenu instead of the on/off click: **✓ Acknowledge** and **✕ Close & remove** (a saved tunnel held by an outside ssh only gets ✓). Once acknowledged, its row switches it on and off like any other.

Each one gets a random color (not too dark or light, away from the colors in use), which **Add** keeps.

**Settings > Colors > Generate colors** (on by default) switches this off: tunnels opened outside the app are then grey (`#817f8b`), and tunnels you create, import or add to the list green (`#4e9c4e`). With it on, new tunnels take the next palette color.

`kill -USR1 <pid of the app>` restarts the app with the installed version and switches the tunnels that were running back on. Stopping it asks first, then ends that ssh process, or for a forward on a shared ControlMaster connection runs `ssh -O cancel`.

### Adding a Tunnel

1. Click the **New** button in the toolbar
2. Fill in the tunnel configuration:
   - **Tunnel Name**: A descriptive name for this tunnel
   - **Color**: Click the color to open the picker, or type a hex value like `#7eb26d`. Colors you save go to Recent, and the middle shade of their row to Your colors (stored in `~/.config/easier-ssh-tunnel/colors.json`)
   - **Tunnel Type**: Choose Local, Remote, or Dynamic
   - **SSH Connection**: User, host, and port for the SSH server. Leave User and Port empty to take them from `~/.ssh/config`; a `Host` alias from that file works as host.
   - **Tunnel Details**: Port forwarding configuration
3. Click **OK** to save

### Tunnel Types Explained

#### Local Port Forwarding (-L)
Forward a local port to a remote destination through the SSH server.

Example: Access a database on a remote network
- Local Port: 3306
- Remote Host: database.internal.example.com
- Remote Port: 3306

After starting, connect to `localhost:3306` to access the remote database.

#### Remote Port Forwarding (-R)
Forward a remote port on the SSH server to a local destination.

Example: Share a local web server with others through the SSH server
- Local Port: 8080
- Remote Host: localhost
- Remote Port: 9090

After starting, others can access your local web server at `ssh-server:9090`.

#### Dynamic Port Forwarding (-D)
Create a SOCKS proxy for dynamic traffic routing.

Example: Route browser traffic through the SSH server
- SOCKS Port: 1080

Configure your browser to use `localhost:1080` as a SOCKS5 proxy.

## Configuration

Tunnel configurations are stored in:
```
~/.config/easier-ssh-tunnel/tunnels.json
```

You can manually edit this file if needed, but it's recommended to use the GUI.

## SSH Key Authentication

This application uses the system SSH client and your `~/.ssh/config`, so it supports all SSH authentication methods configured on your system:
- Password authentication (will prompt when starting tunnel)
- SSH key authentication (recommended)

For passwordless operation, set up SSH key authentication:

```bash
# Generate SSH key if you don't have one
ssh-keygen -t ed25519

# Copy your public key to the remote server
ssh-copy-id user@remote-server
```

Each tunnel opens its own SSH connection (`-o ControlMaster=no -o ControlPath=none`). With connection sharing enabled in `~/.ssh/config`, a forward would otherwise be added to an already open master connection and stay open after the tunnel is stopped. `ExitOnForwardFailure=yes` makes a tunnel exit when its port cannot be bound, so it does not show as running without a working forward.

## Autostart on Login

`sudo ./install.sh` asks whether to start the application at login and, when you answer yes, installs `~/.config/autostart/easier-ssh-tunnel.desktop` for the user who ran sudo. Tunnels are not started automatically.

To set it up by hand instead:

1. Open "Startup Applications" in Gnome
2. Click "Add"
3. Fill in:
   - **Name**: Easier SSH Tunnel Manager
   - **Command**: `/usr/local/bin/easier_ssh_tunnel.py` (or full path to the script)
   - **Comment**: Manage SSH tunnels from system tray
4. Click "Add"

The application will now start in the system tray on login.

## Troubleshooting

### Tunnel won't start
- Check that you can SSH to the server manually: `ssh user@host`
- Verify the ports are not already in use; the Messages column names the process that holds the port
- Check SSH server configuration allows port forwarding

### Permission denied
- Ensure you have SSH access to the remote server
- Set up SSH key authentication to avoid password prompts

### Tunnel shows as "Running" but doesn't work
- Check if the SSH process is actually running: `ps aux | grep ssh`
- Verify firewall settings on both local and remote systems
- Check SSH server logs for errors

### System tray icon doesn't appear
- On GNOME outside Ubuntu, install and enable the AppIndicator extension, see [Tray icon per desktop](#tray-icon-per-desktop)
- Check that the indicator library is installed: `gir1.2-ayatanaappindicator3-0.1` (Debian/Ubuntu), `libayatana-appindicator-gtk3` (Fedora), `libayatana-appindicator` (Arch), `typelib-1_0-AyatanaAppIndicator3-0_1` (openSUSE)
- Without a tray the app opens its window; the status bar says why

### Terminal button opens the wrong terminal
The app uses `$TERMINAL` when set, then `x-terminal-emulator` (Debian/Ubuntu) or `xdg-terminal-exec`, then the desktop's own terminal (Ptyxis, GNOME Console, GNOME Terminal, Konsole, Xfce Terminal, MATE Terminal, ...). Set `TERMINAL` in your session to pick another one.

## Contributing

Contributions are welcome! Please feel free to submit a Pull Request. For major changes, please open an issue first to discuss what you would like to change.

### How to Contribute

1. Fork the repository
2. Create your feature branch (`git checkout -b feature/AmazingFeature`)
3. Commit your changes (`git commit -m 'Add some AmazingFeature'`)
4. Push to the branch (`git push origin feature/AmazingFeature`)
5. Open a Pull Request

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

## Support

If you find this project useful, please consider:
- Giving it a star on GitHub
- Reporting bugs and suggesting features via [GitHub Issues](../../issues)
- Contributing code or documentation improvements


## Acknowledgments

- Built with [GTK3](https://www.gtk.org/) and [PyGObject](https://pygobject.readthedocs.io/)
- System tray integration powered by [AppIndicator3](https://lazka.github.io/pgi-docs/#AppIndicator3-0.1)
- Inspired by the need for a simple, user-friendly SSH tunnel manager on Linux
