# Host Configuration Examples

A multi-radio node needs a few host files that ReticulumPi does not install: device naming
rules, the Wi-Fi hotspot, GPS, memory-pressure policy, and how automatic OS updates treat the
services. Working examples live in `config/host/`. Each one names its install path in its first
comment lines.

Every site-specific value is a `REPLACE_WITH_...` placeholder. Nothing here works until you
replace those with your own serial numbers, network name, and passphrase. Never commit the
filled-in files.

| Example | Install as | Needed when |
| --- | --- | --- |
| [`udev/99-reticulumpi-radios.rules.example`](../config/host/udev/99-reticulumpi-radios.rules.example) | `/etc/udev/rules.d/99-reticulumpi-radios.rules` | More than one USB serial device (RNode, Meshtastic, MeshCore, GPS) |
| [`udev/99-rtlsdr.rules.example`](../config/host/udev/99-rtlsdr.rules.example) | `/etc/udev/rules.d/99-rtlsdr.rules` | One or more RTL-SDR dongles |
| [`hotspot/hostapd.conf.example`](../config/host/hotspot/hostapd.conf.example) | `/etc/hostapd/hostapd.conf` (mode `0600`) | Wi-Fi hotspot |
| [`hotspot/dnsmasq.conf.example`](../config/host/hotspot/dnsmasq.conf.example) | `/etc/dnsmasq.conf` | Wi-Fi hotspot |
| [`hotspot/10-wlan0-ap.network.example`](../config/host/hotspot/10-wlan0-ap.network.example) | `/etc/systemd/network/10-wlan0-ap.network` | Wi-Fi hotspot on a host using systemd-networkd |
| [`systemd/dnsmasq-after-hostapd.conf.example`](../config/host/systemd/dnsmasq-after-hostapd.conf.example) | `/etc/systemd/system/dnsmasq.service.d/after-hostapd.conf` | Wi-Fi hotspot |
| [`gps/gpsd.default.example`](../config/host/gps/gpsd.default.example) | `/etc/default/gpsd` | GPS through gpsd |
| [`systemd/root-slice-oomd.conf.example`](../config/host/systemd/root-slice-oomd.conf.example) | `/etc/systemd/system/-.slice.d/99-oomd.conf` | Optional: systemd-oomd swap policy |
| [`systemd/system-slice-oomd.conf.example`](../config/host/systemd/system-slice-oomd.conf.example) | `/etc/systemd/system/system.slice.d/99-oomd.conf` | Optional: systemd-oomd memory-pressure policy |
| [`needrestart/reticulumpi.conf.example`](../config/host/needrestart/reticulumpi.conf.example) | `/etc/needrestart/conf.d/reticulumpi.conf` | Optional: keep automatic OS updates from restarting the services |

## Stable device names

`/dev/ttyACM*` and `/dev/ttyUSB*` numbers are assigned in the order devices appear, so two
radios can swap names across a reboot. ReticulumPi requires a stable path for every physical
radio (see the [connectivity guide](connectivity-guide.md)). The radio rules create the
`/dev/rnode`, `/dev/meshtastic`, `/dev/meshcore`, and `/dev/gps` names used in the example
configuration and the plugin documentation.

1. Plug in one device and read its identifiers:

   ```bash
   udevadm info --attribute-walk --name=/dev/ttyACM0 | grep -E 'idVendor|idProduct|serial'
   ```

2. Copy the example, replace the placeholders, and remove the rules for devices you do not have.
3. Reload and check the result:

   ```bash
   sudo udevadm control --reload-rules && sudo udevadm trigger
   ls -l /dev/rnode /dev/meshtastic /dev/meshcore /dev/gps
   ```

The RTL-SDR rules do the same for dongles and keep the Raspberry Pi 5's internal USB hubs from
suspending, which otherwise stalls a dongle during quiet periods. They grant access to the
`plugdev` group, so the service account must be a member. The DVB-T kernel driver must also be
blacklisted; the README's RTL-SDR section has the command.

## Wi-Fi hotspot

The three hotspot examples and the dnsmasq drop-in work together: systemd-networkd gives `wlan0`
a fixed address, hostapd runs the access point, and dnsmasq hands out addresses once hostapd has
brought the interface up. The address range appears in both `dnsmasq.conf.example` and
`10-wlan0-ap.network.example`; change them together.

`hostapd.conf` holds the network passphrase. Install it readable by root only.

## GPS

`gpsd.default.example` points gpsd at the stable `/dev/gps` name. Read the note about `USBAUTO`
in the file before using gpsd on a node that also has serial radios.

## Memory-pressure policy

The two systemd-oomd drop-ins are optional. They let systemd-oomd stop a service under sustained
memory pressure or when swap is nearly full, before the kernel's own out-of-memory killer acts.
The second one covers every unit in `system.slice`, including `reticulumpi.service`.

## Automatic OS updates

Ubuntu installs security updates on its own (`unattended-upgrades`), and `needrestart` then
restarts every service that has an upgraded library loaded. Debian and Raspberry Pi OS do the
same when both packages are installed. On a node this restarts `reticulumpi.service` and
`rnsd.service` at whatever time the daily upgrade runs, which drops the mesh links for the 30 to
60 seconds a restart takes. It happens only on days when an update touches a library the
services use.

The needrestart example is optional. It keeps those two services out of the automatic restart
and leaves every other service alone. The cost is that the services keep running the old
library, including any security fix it was replaced for, until you restart them. List what is
waiting and restart at a time that suits the node:

```bash
sudo needrestart -r l
sudo systemctl restart rnsd.service reticulumpi.service
```

Without the example, the automatic restart is an ordinary clean stop and start. Leave the
example out if a short unplanned outage matters less to you than running patched libraries
promptly.

## Files ReticulumPi writes itself

Do not hand-write these; the named component owns them.

| File | Written by |
| --- | --- |
| `/etc/chrony/conf.d/reticulumpi-gps.conf` | `ntp_server` plugin, through `scripts/chrony_helper.sh` |
| `/etc/dnsmasq.d/reticulumpi-captive-portal.conf` | `captive_portal` plugin, through `scripts/captive_portal_helper.sh` |
