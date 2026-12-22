# Windows setup (WSL2 + Docker Desktop)

1. PowerShell (admin): `wsl --install -d Ubuntu`, reboot, create the Linux user.
2. Install Docker Desktop for Windows; Settings > General: "Use the WSL 2 based engine"; Settings > Resources > WSL integration: enable Ubuntu. Allocate >= 6 GB RAM in `%UserProfile%\.wslconfig` if needed (`[wsl2]` `memory=8GB`), then `wsl --shutdown`.
3. In the Ubuntu shell (not PowerShell):
   ```bash
   sudo apt-get update && sudo apt-get install -y git curl make
   cd ~ && git clone https://github.com/Rohit94r/Campus-monitor.git
   cd Campus-monitor
   scripts/setup.sh --check-only
   scripts/setup.sh
   ```
   Keep the repo in `~/`, not `/mnt/c` (slow, permission issues).
4. Phone URLs: use the Windows Wi-Fi IPv4 from `ipconfig` (not the WSL IP). If the phone cannot connect, allow port 8080 in Windows Firewall or forward it: `netsh interface portproxy add v4tov4 listenport=8080 listenaddress=0.0.0.0 connectport=8080 connectaddress=<WSL-IP>` (admin PowerShell).
5. See `docs/setup-new-machine.md` for the 1-student test and troubleshooting.
